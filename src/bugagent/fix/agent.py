"""Fix agent: writes a failing test for the issue, then a fix, inside the setup image.

Graph: START -> agent -(tool call)-> tools -> agent ... -(done/limit)-> finalize -> END.

Our code enforces the flow, the LLM cannot skip a step:
  reproduce: one new test file -> submit_test -> we run it on the untouched code and it
             must FAIL (not error). The agent's chosen old tests are run too, to record
             which ones already fail (baseline).
  fix:       edit source files only -> submit_fix -> we run the new test (must PASS) and
             the old tests (no new failures). If attempt 1 fails, the container is reset
             to clean code, the test is put back, and the agent gets one more attempt.
"""

import difflib
import json
import posixpath
import re
import shlex
from pathlib import PurePosixPath
from typing import Annotated, TypedDict

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from bugagent.agent.prompts import issue_message
from bugagent.config import settings
from bugagent.fix.models import (
    EditFileInput,
    FixResult,
    GiveUpInput,
    ListDirInput,
    ReadFileInput,
    RunTestsInput,
    SearchInput,
    SubmitFixInput,
    SubmitTestInput,
    WriteTestInput,
)
from bugagent.fix.prompts import FIX_SYSTEM_PROMPT
from bugagent.input.models import Issue
from bugagent.report.models import InvestigationReport
from bugagent.sandbox.fix_container import FixContainer
from bugagent.sandbox.models import RunResult
from bugagent.setup.agent import fmt, price_usd
from bugagent.setup.models import SetupResult

MAX_STEPS = 40
MAX_COST_USD = 1.50
MAX_ATTEMPTS = 2
MAX_SOURCE_FILES = 3
READ_MAX_LINES = 300
TEST_TIMEOUT_S = 300
PYTEST = "python -m pytest -q -p no:cacheprovider -rfE"

PROTECTED_NAMES = {
    "conftest.py", "setup.py", "setup.cfg", "pyproject.toml", "tox.ini", "pytest.ini",
    "Makefile", "MANIFEST.in", ".travis.yml", "Pipfile", "Pipfile.lock", "noxfile.py",
}
TEST_DIRS = {"tests", "test", "testing"}
FAILED_RE = re.compile(r"^(?:FAIL|FAILED|ERROR)\s+(\S+)", re.MULTILINE)

TOOL_SPECS = [
    ("read_file", "Read lines of a file, with line numbers.", ReadFileInput),
    ("search_code", "grep the repo for text or a regex. Returns file:line:text, max 50 hits.", SearchInput),
    ("list_dir", "List a folder.", ListDirInput),
    ("write_test", "Phase 1 only: create or rewrite your ONE new test file.", WriteTestInput),
    ("edit_file", "Phase 2 only: replace exact text in a source file (found exactly once).", EditFileInput),
    ("run_tests", "Run pytest with these arguments. No internet.", RunTestsInput),
    ("submit_test", "End phase 1: we check your test fails on the current code.", SubmitTestInput),
    ("submit_fix", "End phase 2 attempt: we check your test passes and nothing else broke.", SubmitFixInput),
    ("give_up", "Stop: you cannot reproduce or cannot fix the bug. Say why.", GiveUpInput),
]


class FixState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


def _tail(r: RunResult, n: int = 2000) -> str:
    return (r.stdout + "\n" + r.stderr).strip()[-n:]


def _clean_path(path: str) -> str:
    p = posixpath.normpath(path.strip())
    if p.startswith("/") or p == ".." or p.startswith("../") or ".git" in PurePosixPath(p).parts:
        raise ValueError(f"Path not allowed: {path}")
    return p


def _is_protected(path: str) -> bool:
    p = PurePosixPath(path)
    return (
        p.name in PROTECTED_NAMES
        or p.name.startswith("requirements")
        or p.name.startswith("test_")
        or p.name.endswith("_test.py")
        or any(part in TEST_DIRS or part == ".github" for part in p.parts[:-1])
    )


class FixSession:
    """Everything the tools change: the container, the phase, the edits."""

    def __init__(self, fc: FixContainer, report: InvestigationReport):
        self.fc = fc
        self.phase = "reproduce"
        self.attempt = 1
        self.test_path: str | None = None
        self.test_code: str | None = None
        self.regression_args = ""
        self.baseline_failed: set[str] = set()
        self.before_output = ""
        self.after_output = ""
        self.originals: dict[str, str] = {}  # source file -> content before this attempt's edits
        self.patch = ""
        self.new_contents: dict[str, str] = {}
        self.files_changed: list[str] = []
        self.regressions: list[str] = []
        self.done = False
        self.status = "failed"
        self.notes = ""
        self.suspects = {s.file_path for s in report.suspect_files}

    # ----- read-only tools -----

    def read_file(self, a: ReadFileInput) -> str:
        content = self.fc.read(_clean_path(a.path))
        if content is None:
            return json.dumps({"error": f"Cannot read {a.path}"})
        lines = content.splitlines()
        end = min(a.end_line or len(lines), a.start_line + READ_MAX_LINES - 1, len(lines))
        body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(a.start_line, end + 1))
        return json.dumps({"path": a.path, "start_line": a.start_line, "end_line": end,
                           "total_lines": len(lines), "content": body})

    def search_code(self, a: SearchInput) -> str:
        cmd = f"grep -rnIE -e {shlex.quote(a.pattern)} -- {shlex.quote(_clean_path(a.path))} | head -50"
        return fmt(self.fc.exec(cmd, timeout=60))

    def list_dir(self, a: ListDirInput) -> str:
        return fmt(self.fc.exec(f"ls -la -- {shlex.quote(_clean_path(a.path))}", timeout=30))

    def run_tests(self, a: RunTestsInput) -> str:
        return fmt(self.fc.exec(f"{PYTEST} {a.args}", timeout=TEST_TIMEOUT_S))

    # ----- phase 1 -----

    def write_test(self, a: WriteTestInput) -> str:
        if self.phase != "reproduce":
            return json.dumps({"error": "Your test is locked after submit_test. Fix the source code instead."})
        path = _clean_path(a.path)
        name = PurePosixPath(path).name
        if not (name.startswith("test_") and name.endswith(".py")):
            return json.dumps({"error": "Test file name must start with test_ and end with .py"})
        if self.test_path and path != self.test_path:
            return json.dumps({"error": f"Only one test file. Rewrite {self.test_path} instead."})
        if not self.test_path and self.fc.exists(path):
            return json.dumps({"error": f"{path} already exists. Use a new file name."})
        r = self.fc.write(path, a.code)
        if r.exit_code != 0:
            return fmt(r)
        self.test_path, self.test_code = path, a.code
        return json.dumps({"ok": True, "path": path})

    def submit_test(self, a: SubmitTestInput) -> str:
        if self.phase != "reproduce":
            return json.dumps({"error": "Test already accepted."})
        if not self.test_path:
            return json.dumps({"error": "Write a test with write_test first."})

        r = self.fc.exec(f"{PYTEST} {shlex.quote(self.test_path)}", timeout=TEST_TIMEOUT_S)
        if r.exit_code == 0:
            return json.dumps({"accepted": False, "reason": "Your test PASSES on the current code, so it does "
                               "not show the bug. Make it check the behavior the issue describes.",
                               "output": _tail(r)})
        if r.exit_code != 1:  # 2 = collection error, 4 = usage error, 5 = no tests
            return json.dumps({"accepted": False, "reason": "Your test does not run cleanly (collection or "
                               "import error, or no tests found). It must run and fail on an assertion.",
                               "output": _tail(r)})

        rb = self.fc.exec(f"{PYTEST} {a.regression_tests}", timeout=TEST_TIMEOUT_S)
        if rb.exit_code not in (0, 1):
            return json.dumps({"accepted": False, "reason": "regression_tests do not run cleanly. "
                               "Pick existing test files that collect.", "output": _tail(rb)})

        self.regression_args = a.regression_tests
        self.baseline_failed = set(FAILED_RE.findall(rb.stdout))
        self.before_output = _tail(r)
        self.phase = "fix"
        return json.dumps({"accepted": True,
                           "your_test_on_current_code": _tail(r, 1200),
                           "regression_tests_already_failing": sorted(self.baseline_failed),
                           "next": "Phase 2: fix the source code, then call submit_fix."})

    # ----- phase 2 -----

    def edit_file(self, a: EditFileInput) -> str:
        if self.phase != "fix":
            return json.dumps({"error": "Phase 1 first: write a failing test and call submit_test."})
        path = _clean_path(a.path)
        if path == self.test_path or _is_protected(path):
            return json.dumps({"error": f"{path} is a test, config or CI file. Only source files can be edited."})
        content = self.fc.read(path)
        if content is None:
            return json.dumps({"error": f"Cannot read {path}"})
        count = content.count(a.old)
        if count != 1:
            return json.dumps({"error": f"`old` was found {count} times in {path}; it must match exactly once. "
                               "Copy it exactly, with a little more context."})
        if path not in self.originals:
            if len(self.originals) >= MAX_SOURCE_FILES:
                return json.dumps({"error": f"At most {MAX_SOURCE_FILES} source files per attempt."})
            self.originals[path] = content
        r = self.fc.write(path, content.replace(a.old, a.new, 1))
        return fmt(r) if r.exit_code != 0 else json.dumps({"ok": True, "path": path})

    def _diff(self) -> str:
        out = []
        for path, before in self.originals.items():
            after = self.fc.read(path) or ""
            out += difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"a/{path}", tofile=f"b/{path}")
        return "".join(out)

    def submit_fix(self, a: SubmitFixInput) -> str:
        if self.phase != "fix":
            return json.dumps({"error": "Phase 1 first: write a failing test and call submit_test."})
        if not self.originals:
            return json.dumps({"error": "You have not changed any source file yet."})

        r = self.fc.exec(f"{PYTEST} {shlex.quote(self.test_path)}", timeout=TEST_TIMEOUT_S)
        rr = self.fc.exec(f"{PYTEST} {self.regression_args}", timeout=TEST_TIMEOUT_S)
        new_failures = sorted(set(FAILED_RE.findall(rr.stdout)) - self.baseline_failed)
        broken_run = rr.exit_code not in (0, 1)

        self.patch = self._diff()
        self.new_contents = {p: self.fc.read(p) or "" for p in self.originals}
        self.files_changed = sorted(self.originals)
        self.notes = a.notes
        self.after_output = _tail(r)

        if r.exit_code == 0 and not new_failures and not broken_run:
            self.done, self.status, self.regressions = True, "fixed", []
            return json.dumps({"accepted": True})

        problem = []
        if r.exit_code != 0:
            problem.append("your test still fails")
        if new_failures:
            problem.append(f"these tests passed before and fail now: {new_failures}")
        if broken_run:
            problem.append("the regression tests no longer run (collection error)")
        self.regressions = new_failures

        if self.attempt >= MAX_ATTEMPTS:
            self.done, self.status = True, "not_fixed"
            return json.dumps({"accepted": False, "reason": "; ".join(problem), "final": True})

        # attempt 2 starts from clean code, with the test put back
        failed_patch = self.patch
        self.attempt += 1
        self.fc.reset()
        self.fc.write(self.test_path, self.test_code)
        self.originals = {}
        return json.dumps({
            "accepted": False,
            "reason": "; ".join(problem),
            "your_test_output": _tail(r, 1500),
            "regression_output": _tail(rr, 1500),
            "rejected_patch": failed_patch[-3000:],
            "next": "The code is reset to clean; your test is still there. This is your LAST attempt. "
                    "Read the failure and try a different fix, not the same change.",
        })

    def give_up(self, a: GiveUpInput) -> str:
        self.done = True
        self.status = "not_reproduced" if self.phase == "reproduce" else "not_fixed"
        self.notes = a.reason
        return json.dumps({"ok": True})


# ---------- first message ----------

def fix_context(issue: Issue, report: InvestigationReport, setup: SetupResult) -> str:
    r = report
    lines = ["<report>", f"Summary: {r.summary}", f"Root cause: {r.root_cause}", "Suspect files, best first:"]
    for s in r.suspect_files:
        lines.append(f"- {s.file_path} lines {s.start_line}-{s.end_line} {s.function_name or ''}".rstrip())
    if r.suggested_fix:
        lines.append(f"Suggested fix: {r.suggested_fix}")
    for c in r.fix_changes:
        lines += [f"Proposed edit in {c.file_path}:", "<before>", c.before, "</before>", "<after>", c.after, "</after>"]
    lines += [f"Report confidence: {r.confidence}", "</report>"]
    env = ("<environment>\nTests run with: python -m pytest. No internet.\n"
           f"Setup notes: {setup.notes or 'none'}\n</environment>")
    return "\n\n".join([issue_message(issue.title, issue.body or ""), "\n".join(lines), env])


# ---------- graph ----------

def build_fix_graph(session: FixSession):
    tools = [{"name": n, "description": d, "input_schema": m.model_json_schema()} for n, d, m in TOOL_SPECS]
    models = {n: m for n, _, m in TOOL_SPECS}
    llm = ChatAnthropic(model=settings.bugagent_model, max_tokens=8192,
                        api_key=settings.anthropic_api_key).bind_tools(tools)

    def limit_hit(state: FixState) -> bool:
        return state["steps"] >= MAX_STEPS or state["cost_usd"] >= MAX_COST_USD

    def agent_node(state: FixState) -> dict:
        response = llm.invoke([SystemMessage(content=FIX_SYSTEM_PROMPT)] + state["messages"])
        usage = response.usage_metadata or {}
        i, o = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        return {"messages": [response], "steps": state["steps"] + 1,
                "input_tokens": state["input_tokens"] + i, "output_tokens": state["output_tokens"] + o,
                "cost_usd": state["cost_usd"] + price_usd(i, o)}

    def tools_node(state: FixState) -> dict:
        results = []
        for call in state["messages"][-1].tool_calls:
            name, args = call["name"], call["args"]
            try:
                if name not in models:
                    raise ValueError(f"Unknown tool: {name}")
                content = getattr(session, name)(models[name](**args))
            except Exception as e:  # bad arguments or paths from the model
                content = json.dumps({"error": f"{name} failed: {e}"})
            print(f"[fix {state['steps']:>2} {session.phase}#{session.attempt}] {name} "
                  f"{json.dumps(args)[:100]} -> {content[:80]}")
            results.append(ToolMessage(content=content, tool_call_id=call["id"]))
        return {"messages": results}

    def route_after_agent(state: FixState) -> str:
        if session.done or limit_hit(state):
            return "finalize"
        return "tools" if getattr(state["messages"][-1], "tool_calls", None) else "finalize"

    def route_after_tools(state: FixState) -> str:
        return "finalize" if session.done or limit_hit(state) else "agent"

    g = StateGraph(FixState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_node("finalize", lambda state: {})
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "finalize": "finalize"})
    g.add_conditional_edges("tools", route_after_tools, {"agent": "agent", "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile()


# ---------- entry point ----------

def run_fix(issue: Issue, report: InvestigationReport, setup: SetupResult) -> FixResult:
    if setup.status != "ready" or not setup.image:
        return FixResult(status="failed", notes="No ready test environment from setup.")

    fc = FixContainer(setup.image)
    start = fc.start()
    if start.exit_code != 0:
        return FixResult(status="failed", notes="Could not start the container: " + _tail(start))
    session = FixSession(fc, report)
    try:
        state = build_fix_graph(session).invoke(
            {"messages": [HumanMessage(content=fix_context(issue, report, setup))],
             "steps": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
            {"recursion_limit": 4 * MAX_STEPS},
        )
    finally:
        fc.close()

    if session.done:
        stop = "finished"
    elif state["steps"] >= MAX_STEPS:
        stop = "max_steps"
    elif state["cost_usd"] >= MAX_COST_USD:
        stop = "max_cost"
    else:
        stop = "no_tool_call"

    return FixResult(
        status=session.status if session.done else "failed",
        test_path=session.test_path,
        test_code=session.test_code,
        patch=session.patch,
        new_contents=session.new_contents,
        regression_tests=session.regression_args,
        files_changed=session.files_changed,
        outside_report=[f for f in session.files_changed if f not in session.suspects],
        attempts=session.attempt if session.phase == "fix" else 0,
        before_fix_output=session.before_output,
        after_fix_output=session.after_output,
        regressions=session.regressions,
        notes=session.notes,
        steps=state["steps"],
        cost_usd=state["cost_usd"],
        stop_reason=stop,
    )
