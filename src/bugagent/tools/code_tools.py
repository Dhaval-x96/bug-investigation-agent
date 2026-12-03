"""Tool implementations. All read-only, all scoped to one RepoWorkspace."""

from git import Repo

from bugagent.config import settings
from bugagent.guardrails.paths import PathNotAllowed, safe_repo_path
from bugagent.guardrails.secrets import strip_secrets
from bugagent.repo.models import RepoWorkspace
from bugagent.tools.models import (
    CodeSearchInput,
    CodeSearchOutput,
    CommitInfo,
    FindCallersInput,
    FindCallersOutput,
    GitLogInput,
    GitLogOutput,
    ReadFileInput,
    ReadFileOutput,
    SearchHit,
)

from bugagent.tools.search import find_repo_id, hybrid_search

SNIPPET_LINES = 8

class CodeTools:
    def __init__(self, workspace: RepoWorkspace):
        self.ws = workspace

    def code_search(self, inp: CodeSearchInput) -> CodeSearchOutput:
        """Hybrid search (vector + keyword, merged with RRF) for this repo + commit."""
        try:
            repo_id = find_repo_id(self.ws.repo_url, self.ws.commit)
            if repo_id is None:
                return CodeSearchOutput(error="Repo is not indexed at this commit. Run the indexer first.")
            # fetch the full candidate list, then keep only top_k
            rows = hybrid_search(repo_id, inp.query)[: inp.top_k]
        except Exception as e:
            return CodeSearchOutput(error=f"Search failed: {e}")

        hits = []
        for _chunk_id, path, symbol, start, end, text, score in rows:
            snippet = "\n".join(text.splitlines()[:SNIPPET_LINES])
            hits.append(
                SearchHit(
                    file_path=path,
                    start_line=start,
                    end_line=end, 
                     function_name=symbol,
                    score=score,
                    snippet=strip_secrets(snippet),)
                    )
        return CodeSearchOutput(hits=hits)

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
        try:
            path = safe_repo_path(self.ws.local_path, inp.file_path)
        except PathNotAllowed as e:
            return GitLogOutput(error=str(e))
        if not path.exists():
            return GitLogOutput(error=f"File not found: {inp.file_path}")
        try:
            repo = Repo(self.ws.local_path)
            # start from the issue's commit and walk back, so later fixes never show up
            commits = repo.iter_commits(rev=self.ws.commit, paths=inp.file_path, max_count=inp.limit)
            result = []
            for c in commits:
                stats = c.stats.files.get(inp.file_path, {})
                result.append(
                    CommitInfo(
                        hash=c.hexsha[:10],
                        date=c.committed_datetime.strftime("%Y-%m-%d"),
                        message=strip_secrets(c.summary),
                        lines_changed=stats.get("lines", 0),
                    )
                )
        except Exception as e:
            return GitLogOutput(error=f"git log failed: {e}")

        return GitLogOutput(commits=result)