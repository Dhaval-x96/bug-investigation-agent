"""Repo preparation and indexing. Plain code, no LLM."""

import hashlib
import logging
import os
from pathlib import Path
from git import Repo

import psycopg2
from psycopg2.extras import execute_values
from sentence_transformers import SentenceTransformer

from bugagent.config import settings
from bugagent.input.models import Issue
from bugagent.repo.chunker import LANGUAGES, chunk_file
from bugagent.repo.models import RepoWorkspace


logger = logging.getLogger(__name__)

SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build", ".github"}
SKIP_SUFFIXES = (".min.js",)  # minified bundles: one huge line, useless as a chunk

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

    def __init__(self, model: SentenceTransformer | None = None):
        self.model = model or SentenceTransformer(settings.embedding_model)

    def find_files(self, repo: Path) -> list[Path]:
        """Paths (relative to the repo) of the code files we can chunk.

        Skips SKIP_DIRS, minified bundles and symlinks, so nothing outside
        the repo folder is ever read.
        """
        found: list[Path] = []
        for root, dirs, files in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                path = Path(root) / name
                if path.suffix not in LANGUAGES or name.endswith(SKIP_SUFFIXES):
                    continue
                if path.is_symlink():
                    continue
                found.append(path.relative_to(repo))
        return sorted(found)

    def index(self, workspace: RepoWorkspace) -> int:
        """Chunk, embed and save every code file of the workspace.

        Returns the number of chunks saved. Runs in one transaction: if any
        step fails, nothing is saved and the error is raised.
        """
        conn = psycopg2.connect(settings.database_url)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO rag.repo (git_url, status) VALUES (%s, 'INDEXING') "
                    "RETURNING repo_id",
                    (workspace.repo_url,),
                )
                repo_id = cur.fetchone()[0]

                total = 0
                for rel in self.find_files(workspace.local_path):
                    chunks = chunk_file(workspace.local_path, rel)
                    if not chunks:
                        continue

                    content = (workspace.local_path / rel).read_bytes()
                    cur.execute(
                        "INSERT INTO rag.files (repo_id, file_path, extension, content_hash) "
                        "VALUES (%s, %s, %s, %s) RETURNING file_id",
                        (repo_id, rel.as_posix(), rel.suffix.lstrip("."),
                         hashlib.sha256(content).hexdigest()),
                    )
                    file_id = cur.fetchone()[0]

                    rows = execute_values(
                        cur,
                        "INSERT INTO rag.chunks (file_id, chunk_text, chunk_index, start_line, "
                        "end_line, symbol_name, symbol_type) VALUES %s RETURNING chunk_id",
                        [(file_id, c.text, i, c.start_line, c.end_line, c.symbol_name, c.symbol_type)
                         for i, c in enumerate(chunks)],
                        fetch=True,
                    )
                    vectors = self.model.encode([c.text for c in chunks], batch_size=64)
                    execute_values(
                        cur,
                        "INSERT INTO rag.embedding (chunk_id, embedding) VALUES %s",
                        [(r[0], v.tolist()) for r, v in zip(rows, vectors)],
                        template="(%s, %s::vector)",
                    )
                    total += len(chunks)

                cur.execute(
                    "UPDATE rag.repo SET status = 'DONE', indexed_commit = %s WHERE repo_id = %s",
                    (workspace.commit, repo_id),
                )
            logger.info("Indexed %s at %s: %d chunks", workspace.repo_url, workspace.commit, total)
            return total
        finally:
            conn.close()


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
