"""Tool implementations. All read-only, all scoped to one RepoWorkspace."""

from bugagent.config import settings
from bugagent.guardrails.paths import PathNotAllowed, safe_repo_path
from bugagent.guardrails.secrets import strip_secrets
from bugagent.repo.models import RepoWorkspace
from bugagent.tools.models import (
    CodeSearchInput,
    CodeSearchOutput,
    FindCallersInput,
    FindCallersOutput,
    GitLogInput,
    GitLogOutput,
    ReadFileInput,
    ReadFileOutput,
)


class CodeTools:
    def __init__(self, workspace: RepoWorkspace):
        self.ws = workspace

    def code_search(self, inp: CodeSearchInput) -> CodeSearchOutput:
        """Hybrid search (existing RAG) for this repo + commit."""
        # rows = hybrid_search(repo_url, commit, inp.query, inp.top_k)
        return CodeSearchOutput(error="not implemented")

    def read_file(self, inp: ReadFileInput) -> ReadFileOutput:
        try:
            path = safe_repo_path(self.ws.local_path, inp.file_path)
        except PathNotAllowed as e:
            return ReadFileOutput(error=str(e))
        if not path.is_file():
            return ReadFileOutput(error=f"File not found: {inp.file_path}")

        lines = path.read_text(errors="replace").splitlines()
        start = inp.start_line
        end = min(inp.end_line or len(lines), len(lines))
        max_end = start + settings.read_file_max_lines - 1
        truncated = end > max_end
        end = min(end, max_end)

        numbered = "\n".join(f"{i:>5} | {lines[i - 1]}" for i in range(start, end + 1))
        return ReadFileOutput(
            file_path=inp.file_path,
            start_line=start,
            end_line=end,
            content=strip_secrets(numbered),
            truncated=truncated,
        )

    def find_callers(self, inp: FindCallersInput) -> FindCallersOutput:
        """tree-sitter: call expressions whose callee name == inp.function_name."""
        return FindCallersOutput(error="not implemented")

    def git_log(self, inp: GitLogInput) -> GitLogOutput:
        """Commits touching the file, only up to self.ws.commit (never the fix)."""
        return GitLogOutput(error="not implemented")
