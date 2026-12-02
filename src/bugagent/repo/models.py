from pathlib import Path

from pydantic import BaseModel


class RepoWorkspace(BaseModel):
    repo_url: str
    commit: str
    local_path: Path
