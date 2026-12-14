-- Full schema: the search index (rag.*) and saved investigations (agent.*).
-- Safe to run again: every statement is IF NOT EXISTS.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS rag;

-- One row per indexed commit of a repo.
CREATE TABLE IF NOT EXISTS rag.repo (
    repo_id         UUID        NOT NULL DEFAULT gen_random_uuid(),
    git_url         TEXT        NOT NULL,
    status          TEXT        NOT NULL,  -- INDEXING | DONE
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    indexed_commit  TEXT,
    CONSTRAINT pk_repo PRIMARY KEY (repo_id)
);

-- One row per code file in an indexed commit.
CREATE TABLE IF NOT EXISTS rag.files (
    file_id       UUID        NOT NULL DEFAULT gen_random_uuid(),
    repo_id       UUID        NOT NULL,
    file_path     TEXT        NOT NULL,
    extension     TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_test       BOOLEAN     NOT NULL DEFAULT false,  -- not used by this project
    content_hash  TEXT,
    CONSTRAINT pk_files PRIMARY KEY (file_id),
    CONSTRAINT fk_files_repo FOREIGN KEY (repo_id) REFERENCES rag.repo (repo_id)
);

-- One row per chunk of a file. text_search is filled by the database.
CREATE TABLE IF NOT EXISTS rag.chunks (
    chunk_id     UUID    NOT NULL DEFAULT gen_random_uuid(),
    file_id      UUID    NOT NULL,
    chunk_text   TEXT    NOT NULL,
    chunk_index  INT     NOT NULL,
    start_line   INT,
    end_line     INT,
    text_search  TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', chunk_text)) STORED,
    symbol_name  TEXT,
    symbol_type  TEXT,  -- function | class | method | module
    CONSTRAINT pk_chunks PRIMARY KEY (chunk_id),
    CONSTRAINT fk_chunks_files FOREIGN KEY (file_id) REFERENCES rag.files (file_id)
);

CREATE INDEX IF NOT EXISTS idx_chunks_text_search ON rag.chunks USING gin (text_search);

-- One vector per chunk (all-MiniLM-L6-v2, 384 numbers).
CREATE TABLE IF NOT EXISTS rag.embedding (
    embedding_id  UUID        NOT NULL DEFAULT gen_random_uuid(),
    chunk_id      UUID        NOT NULL,
    embedding     vector(384) NOT NULL,
    CONSTRAINT pk_embedding PRIMARY KEY (embedding_id),
    CONSTRAINT fk_embedding_chunks FOREIGN KEY (chunk_id) REFERENCES rag.chunks (chunk_id)
);

-- For databases whose rag tables were created before these columns existed.
ALTER TABLE rag.repo   ADD COLUMN IF NOT EXISTS indexed_commit TEXT;
ALTER TABLE rag.files  ADD COLUMN IF NOT EXISTS content_hash  TEXT;
ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS symbol_name   TEXT;
ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS symbol_type   TEXT;

CREATE SCHEMA IF NOT EXISTS agent;

-- One row per investigation.
CREATE TABLE IF NOT EXISTS agent.investigation (
    id             BIGSERIAL PRIMARY KEY,
    issue_url      TEXT        NOT NULL,
    repo_url       TEXT        NOT NULL,
    commit_sha     TEXT        NOT NULL,
    status         TEXT        NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
    report         JSONB,
    steps          INT         NOT NULL DEFAULT 0,
    input_tokens   INT         NOT NULL DEFAULT 0,
    output_tokens  INT         NOT NULL DEFAULT 0,
    cost_usd       NUMERIC(10, 4) NOT NULL DEFAULT 0,
    error          TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS investigation_issue_idx ON agent.investigation (issue_url);
