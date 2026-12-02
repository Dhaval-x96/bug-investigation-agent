from pydantic import BaseModel


class EvalCase(BaseModel):
    issue_url: str
    repo_url: str
    commit_before_fix: str
    fix_commit: str
    fixed_files: list[str]
    fixed_functions: list[str] = []
