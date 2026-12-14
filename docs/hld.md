# High Level Design

## Goal

Given a GitHub issue, the agent investigates the repo like a developer and
reports the likely file, cause, evidence and a suggested fix.

- **MVP input:** GitHub issues only.
- **Later:** errors from a log pipeline (Kafka → filter → group) feed the same agent.

## What is built

| Part | Status |
|---|---|
| Fetch issue, checkout repo, index, agent loop | Built |
| Report as JSON and as a Markdown file | Built |
| Eval scripts, baseline and a 50-issue dataset | Built |
| Save each report to the `agent.investigation` table | Planned. The table exists, nothing writes to it yet. |
| Timeout per tool call | Planned. The setting exists, it is not enforced yet. |
| LangSmith datasets and `evaluate()` | Planned. Evals are plain scripts for now. |
| Docker sandbox, patches, PRs, log input | Later phase |

## Architecture

```mermaid
flowchart LR
  subgraph IN[1. Input]
    A[GitHub issue<br/>title + body]
  end
  subgraph PREP[2. Prepare - plain code]
    B[Checkout repo at the last commit<br/>before the issue was opened]
    C[Cached index<br/>hybrid search<br/>unchanged files are reused]
  end
  subgraph AG[3. Agent loop - LLM decides]
    D[Agent<br/>hypothesis -> test -> update]
    T1[code_search]
    T2[read_file]
    T3[find_callers]
    T4[git_log]
    L[Limits: 15 steps,<br/>token + cost budget]
  end
  subgraph OUT[4. Output]
    R[Report: JSON + Markdown<br/>file, cause, evidence,<br/>suggested fix, confidence]
    TR[Trace of every step]
  end
  subgraph EV[5. Eval]
    E[Compare with real fix commit<br/>file hit, function hit]
    BL[Baseline:<br/>search only, no LLM]
  end
  A --> B --> C --> D
  D <--> T1
  D <--> T2
  D <--> T3
  D <--> T4
  L -.-> D
  D --> R
  D --> TR
  R --> E
  BL --> E
  subgraph SB[Later: Docker sandbox, no network, timeout]
    P[Patch diff] --> TS[Run fail-to-pass tests]
  end
  R -.-> P
```

Paste the block into https://mermaid.live if your viewer does not render Mermaid.

## Is it a workflow or an agent?

Both, on purpose. The outer shape is a **workflow**: fetch issue, prepare repo,
investigate, report always run in that order. Only the **investigation** is an
agent: inside it the LLM decides which tool to call next, forms a hypothesis,
tests it, and decides when it is done.

## Senior design decisions

1. **Workflow vs agent:** fixed steps (clone, index) are plain code. The LLM only
   does the investigation, to keep cost and errors low.
2. **Look at the code as it was:** the repo is checked out at the last commit
   before the issue was opened. The agent sees what the reporter saw, and never
   sees the fix.
3. **Budgets:** limits on steps, tokens and cost per issue. Eval reports cost
   next to accuracy.
4. **Baseline first:** the same search without an LLM is measured on the same
   issues, so the agent must prove it adds value.
5. **Index cache:** each commit is indexed once. A new commit reuses every file
   that did not change, so only changed files are embedded again.
6. **Check the model's output:** evidence and suggested code edits are kept only
   if they match code the agent really read.
7. **Loose coupling:** LLM provider, tools and input source sit behind
   interfaces, so log input or another model plugs in later.
8. **Sandbox:** unknown repo code runs only inside Docker, without network and
   with a timeout (later phase).

## Tech stack

| Area | Choice | Why |
|---|---|---|
| Language | Python 3.12 | LangGraph, tree-sitter and the embedding model all have Python libraries |
| Interface | CLI (Typer) | Works on any public repo. No API server yet. |
| Agent framework | LangGraph | Agent loop as a graph |
| Tracing | LangSmith, turned on in `.env` | Works with LangGraph out of the box |
| LLM | Claude Sonnet, set by `BUGAGENT_MODEL` | Investigation needs reasoning |
| Code parsing | tree-sitter (Python, JavaScript, TypeScript) | Chunks per function, and `find_callers` |
| Database / search | Postgres + pgvector | Vector + keyword search in one place |
| Embeddings | all-MiniLM-L6-v2 | Free and local |
| GitHub | PyGithub, GitPython | Issues and repo checkout |
| Eval | Plain scripts in `evals/` + JSONL datasets | Simple to run and read |
| Sandbox (later) | Docker: no network, CPU/memory limits, timeout | Safe test runs |

Not needed now: Redis, Celery, UI. Add only when there is a real need.

**Open point for the sandbox phase:** tests that call external APIs. Most are
mocked; services like a DB run via Docker Compose; real external APIs are
skipped or allowed for one address only.

## Eval

- **Dataset:** 50 closed issues, each fixed by a merged PR: 15 requests,
  15 flask, 10 pydantic, 10 pytest. File: `evals/issues.jsonl`.
- **Expected answer:** the files and functions the real fix changed.
- **No peeking:** the repo is checked out at the last commit before the issue
  was opened, and `git_log` only shows history up to that commit.
- **Metrics:** top-1 file hit, top-3 file hit, function hit, cost.
- **Baseline:** issue title + body go straight into the same search, with no LLM.
  Top 20 chunks, test files and vendored code removed.
- **Results:** [eval-results.md](eval-results.md).
- **Later:** patch + fail-to-pass tests pass rate.

## Guardrails

1. **Read-only tools:** the agent cannot change, delete or run files, and posts
   nothing to GitHub.
2. **Stay inside the repo:** tools only read files inside the repo folder.
   `../` paths, symlinks that point outside, the `.git` folder and secret files
   (`.env`, keys) are blocked.
3. **Issue text is untrusted:** instructions inside issues or code are treated as
   data, never as commands (prompt injection). The issue sits inside `<issue>` tags.
4. **Secrets stripped:** API keys and tokens are removed from tool output before
   it goes to the LLM.
5. **Limits:** 15 steps, a token budget and a cost budget. A timeout per tool
   call is planned.
6. **No fake evidence:** every evidence snippet in the report must match lines
   the agent actually read, else it is dropped. Suggested code edits get the
   same check.
7. **Nothing goes out without approval:** GitHub comments or PRs only after human
   approval, in a later phase.

## Out of scope for MVP

- Log / Kafka pipeline input.
- Patch generation and Docker test runs.
- Auto PR (phase 2, human review required).
- UI.
- Languages other than Python, JavaScript and TypeScript.
