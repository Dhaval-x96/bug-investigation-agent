# Bug Investigation Agent

Give it a GitHub issue. It investigates the repo like a developer — searches
code, reads files, follows callers, checks git history — and reports the likely
file, the cause, the evidence and a suggested fix.

> Status: MVP. First eval results are in the [Results](#results) section.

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

Eval run on 2026-12-07. Full numbers and caveats: [docs/eval-results.md](docs/eval-results.md).

| Method | Top-1 file hit | Top-3 file hit | Function hit | Avg steps | Avg cost |
|---|---|---|---|---|---|
| Baseline (plain search) | 13/40 (33%) | 29/40 (73%) | not measured | no LLM | $0 |
| Agent (Sonnet) | 45/50 (90%) | 49/50 (98%) | 44/50 (88%) | not recorded | $0.06 to $0.28 per issue |

- **Dataset:** 50 closed GitHub issues with known fix commits (15 requests, 15 flask, 10 pydantic, 10 pytest).
- **Baseline:** run on 40 issues only. It was not run on pytest.
- **Cost:** $0.06 per issue on requests and flask, $0.17 on pydantic, $0.28 on pytest.
- **Limits:** the requests and flask issues are old, so the model may remember their fixes. The newer repos have only 10 issues each.
