"""Inputs of the fix agent's tools, and its final result."""

from typing import Literal

from pydantic import BaseModel, Field


class ReadFileInput(BaseModel):
    path: str = Field(description="Repo-relative path, e.g. src/requests/utils.py")
    start_line: int = Field(default=1, ge=1)
    end_line: int | None = Field(default=None, description="Inclusive. At most 300 lines per call.")


class SearchInput(BaseModel):
    pattern: str = Field(description="Text or regex to find (grep -E)")
    path: str = Field(default=".", description="Folder or file to search in")


class ListDirInput(BaseModel):
    path: str = Field(default=".")


class WriteTestInput(BaseModel):
    path: str = Field(description="New test file, e.g. tests/test_bugagent_netrc.py. File name must start with test_.")
    code: str = Field(description="Full content of the test file")


class EditFileInput(BaseModel):
    path: str = Field(description="Repo-relative path of a source file")
    old: str = Field(description="Exact text to replace, copied from the file, found exactly once")
    new: str = Field(description="Replacement text, same indentation")


class RunTestsInput(BaseModel):
    args: str = Field(description="pytest arguments, e.g. 'tests/test_utils.py -k netrc'")


class SubmitTestInput(BaseModel):
    regression_tests: str = Field(
        description="pytest arguments for the existing tests around the bug, e.g. 'tests/test_utils.py'. "
                    "They are run before and after the fix to catch anything the fix breaks."
    )


class SubmitFixInput(BaseModel):
    notes: str = Field(default="", description="What you changed and why. Say why if you changed a file outside the report.")


class GiveUpInput(BaseModel):
    reason: str


class FixResult(BaseModel):
    status: Literal["fixed", "not_fixed", "not_reproduced", "failed"]
    test_path: str | None = None
    test_code: str | None = None
    patch: str = ""  # source changes only, unified diff
    new_contents: dict[str, str] = {}  # changed source file -> full new content, for verify
    regression_tests: str = ""  # pytest args the agent chose for old tests
    files_changed: list[str] = []
    outside_report: list[str] = []  # changed files the report did not name: lower confidence
    attempts: int = 0
    before_fix_output: str = ""  # the new test failing on the old code
    after_fix_output: str = ""
    regressions: list[str] = []
    notes: str = ""
    steps: int = 0
    cost_usd: float = 0.0
    stop_reason: str = ""
