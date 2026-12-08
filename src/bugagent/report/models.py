"""The agent's final output."""

from typing import Literal

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema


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
        ),
    )


class Evidence(BaseModel):
    file_path: str
    start_line: int
    end_line: int
    code: str
    why: str = Field(description="What this code shows about the bug")


class FixChange(BaseModel):
    file_path: str = Field(description="Repo-relative path of a file you read with read_file")
    before: str = Field(
        description=(
            "The exact lines to replace, copied character for character from the file, "
            "including indentation. Only the lines that change plus one or two lines around them."
        )
    )
    after: str = Field(description="The new lines that replace `before`, with the same indentation")
    # Filled in by filter_fix_changes from where `before` was found; hidden from the LLM's schema
    start_line: SkipJsonSchema[int | None] = None
    end_line: SkipJsonSchema[int | None] = None


class RunStats(BaseModel):
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    stop_reason: Literal["done", "max_steps", "max_tokens", "max_cost", "error"] = "done"


class InvestigationReport(BaseModel):
    status: Literal["ok", "failed"] = "ok"
    summary: str = Field(
        default="",
        description=(
            "The bug in plain words for someone who has not seen this code: what goes wrong, "
            "when it happens and what the user sees. 2 to 4 short sentences, no jargon. "
            "Use only facts that are already in root_cause and evidence."
        ),
    )
    how_it_happens: list[str] = Field(
        default=[],
        description=(
            "Steps from the user's action to the failure, in order, one short sentence each. "
            "Name the function at each step. At most 6 steps. "
            "Only steps backed by code you read."
        ),
    )
    suspect_files: list[SuspectFile] = Field(default=[], description="Best first")
    root_cause: str = Field(default="", description="Technical cause in 2-3 lines")
    evidence: list[Evidence] = []
    suggested_fix: str = ""
    fix_changes: list[FixChange] = Field(
        default=[],
        description=(
            "Concrete code edits for the suggested fix, only in files you read. "
            "Leave empty if you are not sure what the code change should be."
        ),
    )
    confidence: Literal["high", "medium", "low"] = "low"
    stats: RunStats = RunStats()