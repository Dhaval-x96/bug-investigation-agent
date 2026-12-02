-- Changes on top of the RAG project's schema (rag.*), plus the new agent schema.

ALTER TABLE rag.repo   ADD COLUMN IF NOT EXISTS indexed_commit TEXT;
ALTER TABLE rag.files  ADD COLUMN IF NOT EXISTS content_hash  TEXT;
ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS symbol_name   TEXT;
ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS symbol_type   TEXT;  -- function | class | method | module

CREATE SCHEMA IF NOT EXISTS agent;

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
