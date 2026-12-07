"""Repo preparation and indexing. Plain code, no LLM."""

import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path

import psycopg2
from git import Repo
from psycopg2.extras import execute_values

from bugagent.config import settings
from bugagent.input.models import Issue
from bugagent.repo.chunker import LANGUAGES, chunk_file
from bugagent.repo.models import RepoWorkspace

logger = logging.getLogger(__name__)

SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build", ".github"}
SKIP_SUFFIXES = (".min.js",)  # minified bundles: one huge line, useless as a chunk

# Bump this whenever the chunker or the embedding logic changes,
# so chunks made the old way are never reused.
INDEX_VERSION = "1"


def file_hash(content: bytes) -> str:
    """Hash of a file's content plus the index settings.

    Two files share a hash only if their content AND the way we chunk and embed
    them are the same, so a reused chunk is identical to a freshly made one.
    """
    h = hashlib.sha256()
    h.update(f"{INDEX_VERSION}|{settings.embedding_model}|".encode())
    h.update(content)
    return h.hexdigest()


@dataclass
class IndexStats:
    repo_id: object
    chunks: int
    reused_files: int  # copied from an earlier commit, no embedding
    new_files: int  # chunked and embedded now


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

    Files unchanged since an already indexed commit of the same repo are copied
    (rows, chunks and embeddings) instead of being embedded again.
    """

    def __init__(self, model=None):
        self._model = model

    @property
    def model(self):
        # Load the embedding model only when a file actually needs embedding
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(settings.embedding_model)
        return self._model

    def find_files(self, repo: Path) -> list[Path]:
        """Paths (relative to the repo) of the code files we can chunk.

        Skips SKIP_DIRS, minified bundles and symlinks, so nothing outside the
        repo folder is ever read.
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

    def index(self, workspace: RepoWorkspace) -> IndexStats:
        """Index the workspace's commit as a new rag.repo row.

        Runs in one transaction: if any step fails, nothing is saved and the
        error is raised.
        """
        root = workspace.local_path
        contents = {rel: (root / rel).read_bytes() for rel in self.find_files(root)}
        hashes = {rel.as_posix(): file_hash(data) for rel, data in contents.items()}

        conn = psycopg2.connect(settings.database_url)
        try:
            with conn, conn.cursor() as cur:
                base = self._best_base(cur, workspace.repo_url, hashes)

                cur.execute(
                    "INSERT INTO rag.repo (git_url, status) VALUES (%s, 'INDEXING') "
                    "RETURNING repo_id",
                    (workspace.repo_url,),
                )
                repo_id = cur.fetchone()[0]

                chunks = reused = new = 0
                for rel, data in contents.items():
                    path = rel.as_posix()
                    old = base.get(path)
                    if old is not None and old[1] == hashes[path]:
                        chunks += self._copy_file(cur, repo_id, old[0])
                        reused += 1
                    else:
                        count = self._index_file(cur, repo_id, root, rel, data, hashes[path])
                        chunks += count
                        new += bool(count)

                cur.execute(
                    "UPDATE rag.repo SET status = 'DONE', indexed_commit = %s WHERE repo_id = %s",
                    (workspace.commit, repo_id),
                )
        finally:
            conn.close()

        logger.info("Indexed %s at %s: %d chunks, %d files reused, %d embedded",
                    workspace.repo_url, workspace.commit, chunks, reused, new)
        return IndexStats(repo_id=repo_id, chunks=chunks, reused_files=reused, new_files=new)

    @staticmethod
    def _best_base(cur, repo_url: str, hashes: dict[str, str]) -> dict[str, tuple]:
        """Files of the indexed commit that shares the most unchanged files with this one.

        Returns {file_path: (file_id, content_hash)}, or {} if nothing can be reused.
        """
        cur.execute(
            "SELECT f.repo_id, f.file_path, f.file_id, f.content_hash "
            "FROM rag.files f JOIN rag.repo r ON r.repo_id = f.repo_id "
            "WHERE r.git_url = %s AND r.status = 'DONE'",
            (repo_url,),
        )
        by_repo: dict[object, dict[str, tuple]] = {}
        for repo_id, path, file_id, content_hash in cur.fetchall():
            by_repo.setdefault(repo_id, {})[path] = (file_id, content_hash)

        best: dict[str, tuple] = {}
        best_hits = 0
        for files in by_repo.values():
            hits = sum(1 for path, (_, h) in files.items() if hashes.get(path) == h)
            if hits > best_hits:
                best, best_hits = files, hits
        return best

    @staticmethod
    def _copy_file(cur, repo_id, old_file_id) -> int:
        """Copy one unchanged file's row, chunks and embeddings. No re-embedding."""
        cur.execute(
            "INSERT INTO rag.files (repo_id, file_path, extension, content_hash) "
            "SELECT %s, file_path, extension, content_hash FROM rag.files WHERE file_id = %s "
            "RETURNING file_id",
            (repo_id, old_file_id),
        )
        new_file_id = cur.fetchone()[0]
        # The new chunks get new ids; match them to the old ones by chunk_index
        # to copy each embedding across.
        cur.execute(
            """
            WITH new_chunks AS (
                INSERT INTO rag.chunks (file_id, chunk_text, chunk_index, start_line,
                                        end_line, symbol_name, symbol_type)
                SELECT %(new)s, chunk_text, chunk_index, start_line,
                       end_line, symbol_name, symbol_type
                FROM rag.chunks WHERE file_id = %(old)s
                RETURNING chunk_id, chunk_index
            )
            INSERT INTO rag.embedding (chunk_id, embedding)
            SELECT n.chunk_id, e.embedding
            FROM new_chunks n
            JOIN rag.chunks oc ON oc.file_id = %(old)s AND oc.chunk_index = n.chunk_index
            JOIN rag.embedding e ON e.chunk_id = oc.chunk_id
            """,
            {"new": new_file_id, "old": old_file_id},
        )
        return cur.rowcount

    def _index_file(self, cur, repo_id, root: Path, rel: Path, data: bytes, content_hash: str) -> int:
        """Chunk, embed and save one file. Returns the number of chunks saved."""
        chunks = chunk_file(root, rel)
        if not chunks:
            return 0
        cur.execute(
            "INSERT INTO rag.files (repo_id, file_path, extension, content_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING file_id",
            (repo_id, rel.as_posix(), rel.suffix.lstrip("."), content_hash),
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
        return len(chunks)


class IndexCache:
    """Skips a commit that is already indexed; otherwise indexes it,
    reusing every file that did not change since an earlier indexed commit."""

    def __init__(self, indexer: Indexer | None = None):
        self.indexer = indexer or Indexer()

    def ensure_indexed(self, workspace: RepoWorkspace) -> IndexStats | None:
        """Returns None if the commit was already indexed, else the new index's stats."""
        conn = psycopg2.connect(settings.database_url)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM rag.repo "
                    "WHERE git_url = %s AND indexed_commit = %s AND status = 'DONE' LIMIT 1",
                    (workspace.repo_url, workspace.commit),
                )
                if cur.fetchone():
                    return None
        finally:
            conn.close()
        return self.indexer.index(workspace)
