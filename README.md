# Bug Investigation Agent

Give it a GitHub issue. It looks through the repo like a developer would and
reports the likely file and function, the cause, the evidence and a suggested fix.

It only reads. It never changes code and never posts to GitHub.

## Results

Tested on 50 real bugs from 4 open-source projects. Each bug is already fixed,
so we know which file the maintainers changed.

| | Agent | Search only (no LLM) |
|---|---|---|
| Right file as the first answer | **46 of 50 (92%)** | 17 of 50 (34%) |
| Right file in the top 3 answers | **49 of 50 (98%)** | 35 of 50 (70%) |
| Right function as well | 47 of 50 (94%) | not measured |
| Cost per bug | about $0.17 | $0 |

Right file as the first answer, by project:

| Project | Bugs | Agent | Search only |
|---|---|---|---|
| requests | 15 | 13 | 8 |
| flask | 15 | 15 | 4 |
| pydantic | 10 | 10 | 1 |
| pytest | 10 | 8 | 4 |

- **Search only** is the same code search the agent uses, with no LLM.
- **Limits:** one run, on 2026-12-10. The requests and flask bugs are old, so
  the model may remember their fixes. pydantic and pytest have only 10 bugs each.

Details: [docs/eval-results.md](docs/eval-results.md)

## Example

[psf/requests#6964](https://github.com/psf/requests/issues/6964): saved
`.netrc` passwords could be sent to the wrong site.

- **Agent's answer:** `get_netrc_auth` in `src/requests/utils.py` takes the
  host from `netloc.split(":")[0]`. Fix: use `ri.hostname`.
- **Check:** the maintainers fixed it the same way, and the requests test suite
  passes with the suggested fix.
- **Run:** 3 steps, about $0.05.

## How it works

1. Fetch the issue from GitHub.
2. Check out the repo at the last commit before the issue was opened.
3. Index the code for search (cached).
4. The agent (Claude Sonnet, at most 15 steps) investigates with four read-only
   tools: `code_search`, `read_file`, `find_callers`, `git_log`.
5. It writes a report. Evidence that does not match code the agent really read
   is dropped.

Design docs: [high level](docs/hld.md), [low level](docs/lld.md), [flow](docs/flow.md)

## Quick start

Needs Python 3.12 and Postgres with pgvector.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp .env.example .env        # add your keys
psql "$DATABASE_URL" -f db/migrations/001_agent_schema.sql

bugagent investigate https://github.com/owner/repo/issues/123
```

The migration creates every table. Their layout is in
[docs/lld.md](docs/lld.md#database-tables).

## Run the eval

```bash
python evals/run_eval.py evals/issues.jsonl    # agent, about $8 for all 50 bugs
python evals/baseline.py evals/issues.jsonl    # search only, free
```

Run the agent first. It builds the search index that the baseline also uses.
