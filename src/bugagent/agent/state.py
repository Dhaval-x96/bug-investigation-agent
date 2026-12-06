"""The agent's notebook. Every node reads it and writes to it."""

from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from bugagent.input.models import Issue
from bugagent.report.models import InvestigationReport


class AgentState(TypedDict):
    issue: Issue
    messages: Annotated[list[AnyMessage], add_messages]
    files_read: dict[str, set[int]]  # for the evidence check
    steps: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    stop_reason: str | None
    validation_retries: int
    report: InvestigationReport | None