from pathlib import Path

import numpy as np
import pytest

from bugagent.repo import services
from bugagent.repo.models import RepoWorkspace
from bugagent.repo.services import Indexer

PY_SOURCE = "import os\n\nLIMIT = 3\n\n\ndef f():\n    return LIMIT\n"
TS_SOURCE = "export function g() { return 1; }\n"


class FakeModel:
    """Stands in for SentenceTransformer: one 384-wide vector per text."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def encode(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        self.texts.extend(texts)
        return np.full((len(texts), 384), 0.5, dtype=np.float32)


class FailingModel:
    def encode(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        raise RuntimeError("embedding failed")


class FakeCursor:
    def __init__(self, db: "FakeDb") -> None:
        self.db = db
        self._last: tuple | None = None
        self.rowcount = 0

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, sql: str, params) -> None:
        self.db.executed.append((sql, params))
        if "RETURNING repo_id" in sql:
            self._last = ("repo-1",)
        elif "RETURNING file_id" in sql:
            self._last = (f"file-{params[1]}",)
        elif "WITH new_chunks" in sql:
            # Pretend every copied file had two chunks with embeddings
            self.rowcount = 2

    def fetchone(self) -> tuple | None:
        return self._last

    def fetchall(self) -> list[tuple]:
        # Files of earlier indexed commits: (repo_id, file_path, file_id, content_hash)
        return self.db.previous


class FakeDb:
    """Records what the indexer sends; plays the role of connection + execute_values."""

    def __init__(self) -> None:
        self.executed: list[tuple[str, object]] = []
        self.bulk: list[tuple[str, list[tuple]]] = []
        self.previous: list[tuple] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def __enter__(self) -> "FakeDb":
        return self

    def __exit__(self, exc_type: object, *rest: object) -> None:
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def close(self) -> None:
        self.closed = True

    def execute_values(self, cur, sql, rows, template=None, fetch=False):
        offset = sum(len(r) for s, r in self.bulk if "rag.chunks" in s)
        self.bulk.append((sql, rows))
        if fetch:
            return [(f"chunk-{offset + i}",) for i in range(len(rows))]
        return None


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> FakeDb:
    fake = FakeDb()
    monkeypatch.setattr(services.psycopg2, "connect", lambda dsn: fake)
    monkeypatch.setattr(services, "execute_values", fake.execute_values)
    return fake


def _workspace(repo: Path) -> RepoWorkspace:
    return RepoWorkspace(repo_url="https://github.com/o/r", commit="abc123", local_path=repo)


def _write(repo: Path, name: str, text: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_find_files_keeps_supported_code_inside_the_repo(tmp_path: Path):
    outside = tmp_path / "outside.py"
    outside.write_text(PY_SOURCE)
    repo = tmp_path / "repo"
    _write(repo, "src/b.ts", TS_SOURCE)
    _write(repo, "a.py", PY_SOURCE)
    _write(repo, "README.md", "# hi\n")
    _write(repo, "static/app.min.js", "var a=1;\n")
    _write(repo, "node_modules/x/index.js", "var a=1;\n")
    _write(repo, ".git/hooks/pre.py", PY_SOURCE)
    (repo / "link.py").symlink_to(outside)

    found = Indexer(model=FakeModel()).find_files(repo)

    assert found == [Path("a.py"), Path("src/b.ts")]


def test_index_saves_repo_files_chunks_and_embeddings(tmp_path: Path, db: FakeDb):
    _write(tmp_path, "a.py", PY_SOURCE)
    _write(tmp_path, "src/b.ts", TS_SOURCE)
    _write(tmp_path, "empty.py", "# only a comment\n")
    model = FakeModel()

    stats = Indexer(model=model).index(_workspace(tmp_path))

    assert stats.chunks == 3  # a.py: module + f, b.ts: g
    assert (stats.reused_files, stats.new_files) == (0, 2)

    lookup_sql, lookup_params = db.executed[0]
    assert "FROM rag.files" in lookup_sql
    assert lookup_params == ("https://github.com/o/r",)

    repo_sql, repo_params = db.executed[1]
    assert "INSERT INTO rag.repo" in repo_sql and "'INDEXING'" in repo_sql
    assert repo_params == ("https://github.com/o/r",)

    file_params = [p for s, p in db.executed if "INSERT INTO rag.files" in s]
    assert file_params == [
        ("repo-1", "a.py", "py", services.file_hash(PY_SOURCE.encode())),
        ("repo-1", "src/b.ts", "ts", services.file_hash(TS_SOURCE.encode())),
    ]

    chunk_rows = [row for s, rows in db.bulk if "rag.chunks" in s for row in rows]
    assert [(r[0], r[2], r[3], r[4], r[5], r[6]) for r in chunk_rows] == [
        ("file-a.py", 0, 1, 3, "a", "module"),
        ("file-a.py", 1, 6, 7, "f", "function"),
        ("file-src/b.ts", 0, 1, 1, "g", "function"),
    ]
    assert model.texts == [r[1] for r in chunk_rows]

    embedding_rows = [row for s, rows in db.bulk if "rag.embedding" in s for row in rows]
    assert [r[0] for r in embedding_rows] == ["chunk-0", "chunk-1", "chunk-2"]
    assert all(isinstance(r[1], list) and len(r[1]) == 384 for r in embedding_rows)

    done_sql, done_params = db.executed[-1]
    assert "status = 'DONE'" in done_sql and "indexed_commit" in done_sql
    assert done_params == ("abc123", "repo-1")
    assert db.committed and db.closed and not db.rolled_back


def test_index_copies_unchanged_files_and_embeds_only_changed_ones(tmp_path: Path, db: FakeDb):
    _write(tmp_path, "a.py", PY_SOURCE)
    _write(tmp_path, "src/b.ts", TS_SOURCE)
    # An earlier commit of the same repo: a.py is the same, b.ts was different then
    db.previous = [
        ("repo-0", "a.py", "old-a", services.file_hash(PY_SOURCE.encode())),
        ("repo-0", "src/b.ts", "old-b", "hash-of-an-older-b.ts"),
    ]
    model = FakeModel()

    stats = Indexer(model=model).index(_workspace(tmp_path))

    assert (stats.reused_files, stats.new_files) == (1, 1)
    assert stats.chunks == 3  # a.py: 2 copied chunks, b.ts: g

    copies = [p for s, p in db.executed if "WITH new_chunks" in s]
    assert copies == [{"new": "file-old-a", "old": "old-a"}]

    chunked = {r[0] for s, rows in db.bulk if "rag.chunks" in s for r in rows}
    assert chunked == {"file-src/b.ts"}
    assert len(model.texts) == 1  # only b.ts was embedded
    assert db.committed and db.closed


def test_index_rolls_back_and_closes_when_embedding_fails(tmp_path: Path, db: FakeDb):
    _write(tmp_path, "a.py", PY_SOURCE)

    with pytest.raises(RuntimeError, match="embedding failed"):
        Indexer(model=FailingModel()).index(_workspace(tmp_path))

    assert db.rolled_back and db.closed and not db.committed
