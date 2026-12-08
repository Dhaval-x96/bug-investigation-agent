"""The agent's final output."""

from typing import Literal

from pydantic import BaseModel, Field


class SuspectFile(BaseModel):
    file_path: str
    start_line: int | None = None
    end_line: int | None = None
    function_name: str | None = Field(
        default=None,
        description=(
            "One function or method name only, e.g. 'request_url'. "
            "No class name, no parentheses, no list of names. "
            "If the bug is in a method, give the method name, not the class. "
            "If several functions are suspects, list each as its own suspect."
        )
    )

    
class Evidence(BaseModel):
    file_path: str
    start_line: int
    end_line: int
    code: str
    why: str = Field(description="What this code shows about the bug")


class RunStats(BaseModel):
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    stop_reason: Literal["done", "max_steps", "max_tokens", "max_cost", "error"] = "done"


class InvestigationReport(BaseModel):
    status: Literal["ok", "failed"] = "ok"
    suspect_files: list[SuspectFile] = Field(default=[], description="Best first")
    root_cause: str = Field(default="", description="2-3 lines")
    evidence: list[Evidence] = []
    suggested_fix: str = ""
    confidence: Literal["high", "medium", "low"] = "low"
    stats: RunStats = RunStats()
