"""Pydantic input/output models for every tool.

Tools never raise to the agent: failures go in the `error` field.
"""

from pydantic import BaseModel, Field


class ToolOutput(BaseModel):
    error: str | None = None


# code_search
class CodeSearchInput(BaseModel):
    query: str = Field(description="What to look for, e.g. 'save file crash'")
    top_k: int = Field(default=5, ge=1, le=20)


class SearchHit(BaseModel):
    file_path: str
    start_line: int
    end_line: int
    function_name: str | None = None
    score: float
    snippet: str  # first few lines only; use read_file for the rest


class CodeSearchOutput(ToolOutput):
    hits: list[SearchHit] = []


# read_file
class ReadFileInput(BaseModel):
    file_path: str
    start_line: int = Field(default=1, ge=1)
    end_line: int | None = None


class ReadFileOutput(ToolOutput):
    file_path: str = ""
    start_line: int = 0
    end_line: int = 0
    content: str = ""  # "  41 | line text" format
    truncated: bool = False


# find_callers
class FindCallersInput(BaseModel):
    function_name: str


class CallSite(BaseModel):
    file_path: str
    line: int
    caller: str | None = None
    line_text: str


class FindCallersOutput(ToolOutput):
    call_sites: list[CallSite] = []


# git_log
class GitLogInput(BaseModel):
    file_path: str
    limit: int = Field(default=10, ge=1, le=50)


class CommitInfo(BaseModel):
    hash: str
    date: str
    message: str
    lines_changed: int


class GitLogOutput(ToolOutput):
    commits: list[CommitInfo] = []
