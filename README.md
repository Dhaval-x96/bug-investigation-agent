# Bug Investigation Agent

Give it a GitHub issue. It investigates the repo like a developer — searches
code, reads files, follows callers, checks git history — and reports the likely
file, the cause, the evidence and a suggested fix.

> Status: project skeleton. Results table will be filled in only after the eval runs.

## Quick start

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp .env.example .env        # add your keys
psql "$DATABASE_URL" -f db/migrations/001_agent_schema.sql

bugagent investigate https://github.com/owner/repo/issues/123
```

## Design

- [High level design](docs/hld.md)
- [Low level design](docs/lld.md)
- [Flow](docs/flow.md)

## Results

| Method | Top-1 file hit | Top-3 file hit | Function hit | Avg steps | Avg cost |
|---|---|---|---|---|---|
| Baseline (plain search) | – | – | – | – | – |
| Agent (Sonnet) | – | – | – | – | – |
