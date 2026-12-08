# Graph: START -> agent -(tool call)-> tools -> agent ... -(done/limit)-> report -> END.

import json

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage, AIMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph

from bugagent.agent.prompts import REPORT_PROMPT, SYSTEM_PROMPT
from bugagent.agent.state import AgentState
from bugagent.config import settings
from bugagent.guardrails.evidence import filter_evidence
from bugagent.report.models import InvestigationReport, RunStats
from bugagent.tools.code_tools import CodeTools
from bugagent.tools.models import (
    CodeSearchInput,
    FindCallersInput,
    GitLogInput,
    ReadFileInput,
)
from bugagent.guardrails.fix_changes import filter_fix_changes

# USD per million tokens (Claude Sonnet 5.5)
INPUT_PRICE_PER_MTOK = 2.0
OUTPUT_PRICE_PER_MTOK = 10.0
REPORT_ATTEMPTS = 2  # first try + one retry


def price_usd(input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * INPUT_PRICE_PER_MTOK
            + output_tokens * OUTPUT_PRICE_PER_MTOK) / 1_000_000


# Wrap the 4 CodeTools methods so Claude can call them. Each returns JSON text.
def make_tools(code_tools: CodeTools) -> list[StructuredTool]:
    def code_search(**kwargs) -> str:
        return code_tools.code_search(CodeSearchInput(**kwargs)).model_dump_json()

    def read_file(**kwargs) -> str:
        return code_tools.read_file(ReadFileInput(**kwargs)).model_dump_json()

    def find_callers(**kwargs) -> str:
        return code_tools.find_callers(FindCallersInput(**kwargs)).model_dump_json()

    def git_log(**kwargs) -> str:
        return code_tools.git_log(GitLogInput(**kwargs)).model_dump_json()

    return [
        StructuredTool.from_function(
            code_search,
            name="code_search",
            args_schema=CodeSearchInput,
            description="Search the repo by meaning and keywords. Use short queries, "
                        "like an error message or a function name. Returns file, lines and a snippet.",
        ),
        StructuredTool.from_function(
            read_file,
            name="read_file",
            args_schema=ReadFileInput,
            description="Read lines of a file, with line numbers. Read code before judging it.",
        ),
        StructuredTool.from_function(
            find_callers,
            name="find_callers",
            args_schema=FindCallersInput,
            description="Find every place a function is called: file, line and the calling function.",
        ),
        StructuredTool.from_function(
            git_log,
            name="git_log",
            args_schema=GitLogInput,
            description="Recent commits that touched a file, only up to the issue's commit.",
        ),
    ]


# Which limit was hit, or "done" if none.
def stop_reason_for(state: AgentState) -> str:
    if state["steps"] >= settings.bugagent_max_steps:
        return "max_steps"
    if state["input_tokens"] + state["output_tokens"] >= settings.bugagent_max_tokens:
        return "max_tokens"
    if state["cost_usd"] >= settings.bugagent_max_cost_usd:
        return "max_cost"
    return "done"


def route_after_agent(state: AgentState) -> str:
    if stop_reason_for(state) != "done":
        return "report"
    last = state["messages"][-1]
    return "tools" if getattr(last, "tool_calls", None) else "report"


# Nodes are built inside, so they can use code_tools (constructor-injection style).
def build_graph(code_tools: CodeTools):
    tools = make_tools(code_tools)
    tools_by_name = {t.name: t for t in tools}
    base_llm = ChatAnthropic(model=settings.bugagent_model, max_tokens=4096,
                             api_key=settings.anthropic_api_key)
    llm = base_llm.bind_tools(tools)
    report_llm = base_llm.with_structured_output(InvestigationReport, include_raw=True, method= "json_schema")

    # Claude reads the conversation and calls a tool or finishes.
    # Tracks steps, tokens and cost from the response usage.
    def agent_node(state: AgentState) -> dict:
        response = llm.invoke([SystemMessage(content=SYSTEM_PROMPT)] + state["messages"])
        usage = response.usage_metadata or {}
        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)
        return {
            "messages": [response],
            "steps": state["steps"] + 1,
            "input_tokens": state["input_tokens"] + input_tokens,
            "output_tokens": state["output_tokens"] + output_tokens,
            "cost_usd": state["cost_usd"] + price_usd(input_tokens, output_tokens),
        }

    # Run each tool Claude asked for. Errors go back as text, so the agent can
    # retry or try another path. Lines returned by read_file go into files_read.
    def tools_node(state: AgentState) -> dict:
        files_read = {path: set(lines) for path, lines in state["files_read"].items()}
        results = []
        for call in state["messages"][-1].tool_calls:
            tool = tools_by_name.get(call["name"])
            if tool is None:
                content = json.dumps({"error": f"Unknown tool: {call['name']}"})
            else:
                try:
                    content = tool.invoke(call["args"])
                except Exception as e:  # bad arguments from the model, or an unexpected failure
                    content = json.dumps({"error": f"{call['name']} failed: {e}"})

            if call["name"] == "read_file":
                data = json.loads(content)
                if not data.get("error"):
                    lines = range(data["start_line"], data["end_line"] + 1)
                    files_read.setdefault(data["file_path"], set()).update(lines)

            results.append(ToolMessage(content=content, tool_call_id=call["id"]))
        return {"messages": results, "files_read": files_read}

    # Turn the investigation into an InvestigationReport.
    # Keeps only evidence the agent read. Limit hit -> confidence low.
    # Invalid output -> retry once, then status failed.
    def report_node(state: AgentState) -> dict:
        stop_reason = stop_reason_for(state)

        history = state["messages"]
        if getattr(history[-1], "tool_calls", None):
            history = history[:-1]  # the API rejects a tool call that has no result
        history = drop_thinking(history)
        prompt = ([SystemMessage(content=SYSTEM_PROMPT)] + history
                  + [HumanMessage(content=REPORT_PROMPT)])

        input_tokens = state["input_tokens"]
        output_tokens = state["output_tokens"]
        cost = state["cost_usd"]
        report = None
        retries = 0
        for _ in range(REPORT_ATTEMPTS):
            result = report_llm.invoke(prompt)
            usage = result["raw"].usage_metadata or {}
            call_in = usage.get("input_tokens", 0)
            call_out = usage.get("output_tokens", 0)
            input_tokens += call_in
            output_tokens += call_out
            cost += price_usd(call_in, call_out)
            report = result["parsed"]
            if report is not None:
                break
            retries += 1

        if report is None:
            report = InvestigationReport(status="failed",
                                         root_cause="Model did not return a valid report.")
            stop_reason = "error"
        else:
            report.status = "ok"
            report.evidence = filter_evidence(report.evidence, state["files_read"])
            report.fix_changes = filter_fix_changes(
                report.fix_changes, state["files_read"], code_tools.ws.local_path
            )
            if stop_reason != "done":
                report.confidence = "low"

        report.stats = RunStats(
            steps=state["steps"],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            stop_reason=stop_reason,
        )
        return {"report": report, "stop_reason": stop_reason, "validation_retries": retries}

    g = StateGraph(AgentState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_node("report", report_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "report": "report"})
    g.add_edge("tools", "agent")
    g.add_edge("report", END)
    return g.compile()

def drop_thinking(messages: list) -> list:
        cleaned = []
        for m in messages:
            if isinstance(m, AIMessage) and isinstance(m.content, list):
                blocks = [b for b in m.content
                        if not (isinstance(b, dict)
                                and b.get("type") in ("thinking", "redacted_thinking"))]
                m = m.model_copy(update={"content": blocks})
            cleaned.append(m)
        return cleaned
