# High Level Design

## Goal

Given a GitHub issue, the agent investigates the repo like a developer and
reports the likely file, cause, evidence and a suggested fix.

- **MVP input:** GitHub issues only.
- **Later:** errors from a log pipeline (Kafka → filter → group) feed the same agent.

## Architecture

```mermaid
flowchart LR
  subgraph IN[1. Input]
    A[GitHub issue<br/>title + body]
  end
  subgraph PREP[2. Prepare - plain code]
    B[Checkout repo<br/>at target commit]
    C[Cached index<br/>hybrid RAG<br/>re-index changed files only]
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
    R[JSON report<br/>file, cause, evidence,<br/>confidence]
    TR[Trace of every step]
  end
  subgraph EV[5. Eval]
    E[Compare with real fix commit<br/>file hit, function hit]
    BL[Baseline:<br/>plain search top file]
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
investigate, report, eval always run in that order. Only the **investigation**
is an agent: inside it the LLM decides which tool to call next, forms a
hypothesis, tests it, and decides when it is done.

## Senior design decisions

1. **Workflow vs agent:** fixed steps (clone, index) are plain code. The LLM only
   does the investigation, to keep cost and errors low.
2. **Sandbox:** unknown repo code runs only inside Docker, without network and
   with a timeout (later phase).
3. **Budgets:** limits on steps, tokens and cost per issue. Eval reports these
   next to accuracy.
4. **Baseline first:** measure plain search (top file from issue words / stack
   trace) so the agent must prove it adds value.
5. **Index cache:** index once, re-index only changed files when the commit changes.
6. **Loose coupling:** LLM provider, tools and input source sit behind
   interfaces, so log input or another model plugs in later.
7. **Design doc in README:** every decision and its reason is written down.

## Tech stack

| Area | Choice | Why |
|---|---|---|
| Language / API | Python, FastAPI | Same as the RAG project |
| Agent framework | LangGraph | Agent loop as a graph, common in job posts |
| Tracing + evals | LangSmith | Works with LangGraph out of the box; dataset + `evaluate()` with custom scoring |
| LLM | Claude Sonnet | Investigation needs reasoning; compare with Haiku later in evals |
| Code parsing | tree-sitter | find_callers + AST chunking (one function per chunk, long ones split) |
| Database / search | Postgres + pgvector, existing hybrid search | Vector + keyword in one place; no Chroma |
| Embeddings | all-MiniLM-L6-v2 for now | Free, local, baseline numbers exist; try OpenAI or code models later via eval |
| GitHub | PyGithub, GitPython | Issues, fix commits, repo checkout |
| Eval data | Own closed issues + SWE-bench Lite (Hugging Face) | Known correct answer per issue |
| Baseline | Plain hybrid search top file | Agent must beat it |
| Interface | CLI first (Typer); GitHub Action later for own repos | CLI works on any public repo |
| Sandbox (later) | Docker: no network, CPU/memory limits, timeout, container deleted after | Safe test runs |

Not needed now: Redis, Celery, UI. Add only when there is a real need.

**Open point:** tests that call external APIs. Most are mocked; services like a
DB run via Docker Compose; real external APIs are skipped in MVP or allowed for
one address only.

## Eval plan

- Dataset: 30–50 closed issues with a linked fix PR (own repo, e.g. nanocoder),
  or SWE-bench style data.
- Checkout the commit just before the fix, give the agent only the issue text.
- Metrics: top-1 file hit, top-3 file hit, function hit, steps, cost per issue,
  all compared with the baseline.
- Later: patch + fail-to-pass tests pass rate.

## Guardrails

1. **Read-only tools:** the agent cannot change, delete or run files, and posts
   nothing to GitHub.
2. **Stay inside the repo:** `read_file` only reads files inside the repo folder;
   `../` paths and secret files like `.env` are blocked.
3. **Issue text is untrusted:** instructions inside issues or code are treated as
   data, never as commands (prompt injection).
4. **Secrets stripped:** API keys and tokens are removed from code before it goes
   to the LLM.
5. **Limits:** 15 steps, token and cost budget, timeout per tool call.
6. **No fake evidence:** every evidence snippet in the report must match code the
   agent actually read, else it is dropped.
7. **Nothing goes out without approval:** GitHub comments or PRs only after human
   approval, in a later phase.

## Out of scope for MVP

- Log / Kafka pipeline input.
- Patch generation and Docker test runs.
- Auto PR (phase 2, human review required).
- UI.
- Multi-language support beyond the chosen repo.
