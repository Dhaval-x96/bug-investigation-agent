"""Setup agent: makes a repo's tests runnable inside Docker.

Graph: START -> agent -(tool call)-> tools -> agent ... -(finish/limit)-> finalize -> END.

The LLM only drives the setup container. Our code decides if it really worked:
it checks readiness again, checks that no repo file was changed, builds a Dockerfile
from the successful commands, rebuilds it and collects the tests with no internet.
"""

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Annotated, TypedDict

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from bugagent.config import settings
from bugagent.sandbox.models import RunResult
from bugagent.sandbox.services import Sandbox
from bugagent.sandbox.setup_container import SetupContainer
from bugagent.setup.models import (
    DEFAULT_TEST_COMMAND,
    CheckReadyInput,
    CommandInput,
    FinishInput,
    SetupResult,
    StartInput,
)
from bugagent.setup.prompts import SETUP_SYSTEM_PROMPT

MAX_STEPS = 30
MAX_COST_USD = 1.00
OUTPUT_LIMIT = 4000  # chars of tool output sent back to the LLM

# USD per million tokens (Claude Sonnet 5.5), same as the investigation agent
INPUT_PRICE_PER_MTOK = 2.0
OUTPUT_PRICE_PER_MTOK = 10.0

# files that tell how a repo is installed and tested
KEY_FILES = [
    "setup.py", "setup.cfg", "pyproject.toml", "tox.ini", ".travis.yml", "Pipfile",
    "requirements.txt", "requirements-dev.txt", "requirements-test.txt",
    "test-requirements.txt", "dev-requirements.txt", ".python-version",
]
FILE_LIMIT = 4000  # chars per key file in the first message

TOOL_SPECS = [
    ("start_container", "Start fresh from a Docker base image. Clears all earlier installs.", StartInput),
    ("inspect", "Run a command that only looks (ls, cat, pip list). Not recorded.", CommandInput),
    ("install", "Run a command that changes the environment. Kept if it works, rolled back if it fails.", CommandInput),
    ("check_ready", "Collect the tests without running them. Passing means the setup is done.", CheckReadyInput),
    ("finish", "Call once at the end: status 'ready' or 'gave_up'.", FinishInput),
]


class SetupState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    finish: dict | None
    result: SetupResult | None


def price_usd(input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * INPUT_PRICE_PER_MTOK + output_tokens * OUTPUT_PRICE_PER_MTOK) / 1_000_000


# ---------- first message: what the agent knows before it starts ----------

def _key_files(workdir: Path) -> list[Path]:
    files = [workdir / f for f in KEY_FILES if (workdir / f).is_file()]
    workflows = workdir / ".github" / "workflows"
    if workflows.is_dir():
        files += sorted(workflows.glob("*.y*ml"))
    return files


def _commit_date(workdir: Path) -> str:
    r = subprocess.run(["git", "-C", str(workdir), "log", "-1", "--format=%cI"],
                       capture_output=True, text=True)
    return r.stdout.strip() or "unknown"


def repo_context(workdir: Path) -> str:
    top = sorted(p.name + ("/" if p.is_dir() else "") for p in workdir.iterdir() if p.name != ".git")
    parts = [f"Commit date: {_commit_date(workdir)}", "Top-level files:\n" + "\n".join(top)]
    for p in _key_files(workdir):
        text = p.read_text(errors="ignore")[:FILE_LIMIT]
        parts.append(f'<file path="{p.relative_to(workdir)}">\n{text}\n</file>')
    return "<repo>\n" + "\n\n".join(parts) + "\n</repo>"


# ---------- cache: one setup per repo + dependency files ----------

def _cache_path(workdir: Path) -> Path:
    h = hashlib.sha256()
    for p in _key_files(workdir):
        h.update(str(p.relative_to(workdir)).encode())
        h.update(p.read_bytes())
    return settings.bugagent_repos_dir / "_envs" / f"{workdir.name}-{h.hexdigest()[:12]}.json"


def _image_exists(image: str) -> bool:
    return subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0


# ---------- tool output ----------

def fmt(r: RunResult, **extra) -> str:
    out = "\n".join(x for x in (r.stdout.strip(), r.stderr.strip()) if x)
    if len(out) > OUTPUT_LIMIT:  # keep the start and the end, errors are usually at the end
        out = out[:800] + "\n...[cut]...\n" + out[-(OUTPUT_LIMIT - 800):]
    return json.dumps({"exit_code": r.exit_code, "timed_out": r.timed_out, **extra, "output": out})


def _stop_reason(state: SetupState) -> str:
    if state["finish"]:
        return "finished"
    if state["steps"] >= MAX_STEPS:
        return "max_steps"
    if state["cost_usd"] >= MAX_COST_USD:
        return "max_cost"
    return "running"


# ---------- graph ----------

def build_setup_graph(sc: SetupContainer, sandbox: Sandbox, workdir: Path):
    tools = [{"name": n, "description": d, "input_schema": m.model_json_schema()} for n, d, m in TOOL_SPECS]
    llm = ChatAnthropic(model=settings.bugagent_model, max_tokens=4096,
                        api_key=settings.anthropic_api_key).bind_tools(tools)

    def agent_node(state: SetupState) -> dict:
        response = llm.invoke([SystemMessage(content=SETUP_SYSTEM_PROMPT)] + state["messages"])
        usage = response.usage_metadata or {}
        i, o = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        return {
            "messages": [response],
            "steps": state["steps"] + 1,
            "input_tokens": state["input_tokens"] + i,
            "output_tokens": state["output_tokens"] + o,
            "cost_usd": state["cost_usd"] + price_usd(i, o),
        }

    # Run each tool the LLM asked for on the container. Errors go back as text.
    def tools_node(state: SetupState) -> dict:
        finish = state["finish"]
        results = []
        for call in state["messages"][-1].tool_calls:
            name, args = call["name"], call["args"]
            try:
                if name == "start_container":
                    content = fmt(sc.start(StartInput(**args).base_image))
                elif name == "finish":
                    finish = FinishInput(**args).model_dump()
                    content = json.dumps({"ok": True})
                elif sc.base_image is None:
                    content = json.dumps({"error": "Call start_container first."})
                elif name == "inspect":
                    content = fmt(sc.inspect(CommandInput(**args).command))
                elif name == "install":
                    r = sc.install(CommandInput(**args).command)
                    content = fmt(r, rolled_back=(r.exit_code != 0 or r.timed_out))
                elif name == "check_ready":
                    content = fmt(sc.check_ready(CheckReadyInput(**args).test_command))
                else:
                    content = json.dumps({"error": f"Unknown tool: {name}"})
            except Exception as e:  # bad arguments from the model, or an unexpected failure
                content = json.dumps({"error": f"{name} failed: {e}"})

            # live log, so a person can follow along
            short = json.dumps(args)[:120]
            code = json.loads(content).get("exit_code", "-")
            print(f"[setup {state['steps']:>2}] {name} {short} -> exit {code}")

            results.append(ToolMessage(content=content, tool_call_id=call["id"]))
        return {"messages": results, "finish": finish}

    # Plain code, no LLM: decide if the setup really worked.
    def finalize_node(state: SetupState) -> dict:
        stop = _stop_reason(state)
        if stop == "running":
            stop = "no_tool_call"  # the model answered in text instead of calling a tool
        base = {"steps": state["steps"], "cost_usd": state["cost_usd"], "stop_reason": stop}
        fin = state["finish"]

        if not fin or fin["status"] != "ready":
            notes = fin["notes"] if fin else ""
            return {"result": SetupResult(status="gave_up", notes=notes, **base)}

        def failed(error: str) -> dict:
            return {"result": SetupResult(status="failed", notes=fin["notes"], error=error, **base)}

        test_command = fin["test_command"] or DEFAULT_TEST_COMMAND

        # 1. don't trust "ready": check it ourselves
        r = sc.check_ready(test_command)
        if r.exit_code != 0:
            return failed("check_ready does not pass:\n" + r.stderr[-1500:])

        # 2. the agent may only change the environment, never the repo
        changed = sc.changed_repo_files()
        if changed:
            return failed("Repo files were changed: " + ", ".join(changed[:20]))

        # 3. rebuild from the recorded commands, then collect with NO internet
        dockerfile = sc.to_dockerfile()
        tag = re.sub(r"[^a-z0-9_.-]", "-", f"{workdir.name.lower()}-{sc.id}")
        image, b = sandbox.build_image(workdir, dockerfile, tag)
        if b.exit_code != 0:
            return failed("Rebuild from the Dockerfile failed:\n" + b.stderr[-1500:])
        r = sandbox.run(image, workdir, test_command, timeout=300)
        if r.exit_code != 0:
            return failed("Tests do not collect without internet:\n" + (r.stdout + r.stderr)[-1500:])

        return {"result": SetupResult(status="ready", image=image, dockerfile=dockerfile,
                                      test_command=test_command, notes=fin["notes"], **base)}

    def route_after_agent(state: SetupState) -> str:
        if _stop_reason(state) != "running":
            return "finalize"
        return "tools" if getattr(state["messages"][-1], "tool_calls", None) else "finalize"

    def route_after_tools(state: SetupState) -> str:
        return "finalize" if _stop_reason(state) != "running" else "agent"

    g = StateGraph(SetupState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "finalize": "finalize"})
    g.add_conditional_edges("tools", route_after_tools, {"agent": "agent", "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile()


# ---------- entry point ----------

def run_setup(workdir: Path, use_cache: bool = True) -> SetupResult:
    """Return a ready test environment for the repo, from cache or by running the agent."""
    workdir = workdir.resolve()
    cache_file = _cache_path(workdir)
    if use_cache and cache_file.exists():
        cached = SetupResult.model_validate_json(cache_file.read_text())
        if cached.image and _image_exists(cached.image):
            print(f"[setup] cache hit: {cached.image}")
            return cached

    sc = SetupContainer(workdir)
    try:
        graph = build_setup_graph(sc, Sandbox(), workdir)
        state = graph.invoke(
            {
                "messages": [HumanMessage(content=repo_context(workdir))],
                "steps": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
                "finish": None, "result": None,
            },
            {"recursion_limit": 4 * MAX_STEPS},
        )
        result = state["result"]
    finally:
        sc.close()

    if result.status == "ready":
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(result.model_dump_json(indent=2))
    return result
