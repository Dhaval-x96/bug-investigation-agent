"""Repo preparation and indexing. Plain code, no LLM."""

from pathlib import Path
from git import Repo

from bugagent.input.models import Issue
from bugagent.repo.models import RepoWorkspace


class RepoManager:
    def __init__(self, repos_dir: Path):
        self.repos_dir = repos_dir

    def prepare(self, issue: Issue) -> RepoWorkspace:
        name = issue.repo_url.rstrip("/").removesuffix(".git").split("/")[-2:]
        local_path = self.repos_dir / "__".join(name)
        if local_path.exists():
            repo = Repo(local_path)
            repo.remotes.origin.fetch()
        else:
            repo = Repo.clone_from(issue.repo_url, local_path)
        repo.git.checkout(issue.commit)
        return RepoWorkspace(repo_url=issue.repo_url, commit=issue.commit, local_path=local_path)


class Indexer:
    """RAG indexer with AST chunking: one chunk per function/class via tree-sitter.

    Long functions are split so each chunk fits ~256 tokens (all-MiniLM limit).
    Stores symbol_name / symbol_type on rag.chunks.
    """

    def index(self, workspace: RepoWorkspace, only_files: list[str] | None = None) -> None:
        raise NotImplementedError


class IndexCache:
    """Remembers rag.repo.indexed_commit; re-indexes only files from git diff."""

    def __init__(self, indexer: Indexer):
        self.indexer = indexer

    def ensure_indexed(self, workspace: RepoWorkspace) -> None:
        # last = indexed_commit for repo
        # if last is None: full index
        # elif last != workspace.commit: index(only_files=git diff --name-only last..commit)
        # update indexed_commit
        raise NotImplementedError
