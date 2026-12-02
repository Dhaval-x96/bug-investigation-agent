"""Graph: START -> agent -(tool call)-> tools -> agent ... -(done/limit)-> report -> END."""

from langgraph.graph import END, START, StateGraph

from bugagent.agent.state import AgentState
from bugagent.config import settings


def agent_node(state: AgentState) -> dict:
    """Sonnet (bound to the 4 tools) reads state and calls a tool or finishes.
    Update steps / tokens / cost from the response usage."""
    raise NotImplementedError


def tools_node(state: AgentState) -> dict:
    """Run the chosen tool. Validation errors and tool errors go back as a
    ToolMessage so the agent can retry once or try another path.
    Record lines read into files_read."""
    raise NotImplementedError


def report_node(state: AgentState) -> dict:
    """Structured output -> InvestigationReport. Apply filter_evidence.
    If limits were hit: confidence=low, stop_reason set. Invalid JSON -> retry once, then failed."""
    raise NotImplementedError


def route_after_agent(state: AgentState) -> str:
    if state["steps"] >= settings.bugagent_max_steps:
        return "report"
    if state["input_tokens"] + state["output_tokens"] >= settings.bugagent_max_tokens:
        return "report"
    if state["cost_usd"] >= settings.bugagent_max_cost_usd:
        return "report"
    last = state["messages"][-1]
    return "tools" if getattr(last, "tool_calls", None) else "report"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_node("report", report_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "report": "report"})
    g.add_edge("tools", "agent")
    g.add_edge("report", END)
    return g.compile()
