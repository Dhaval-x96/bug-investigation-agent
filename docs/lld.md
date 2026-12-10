# Low Level Design

Modules run in this order: **input → repo → tools → agent → report → eval**.
The Docker sandbox is a later phase, not MVP.

Code lives in `src/bugagent/<module>/`. Eval scripts live in `evals/`.

## 1. Input module (`input/`)

| Class | Kind | Holds / does |
|---|---|---|
| `IssueRef` | data model | `owner`, `repo`, `number`. `from_url(url)` parses `github.com/owner/repo/issues/123`. |
| `Issue` | data model | `url`, `repo_url`, `commit`, `title`, `body`, `labels`. |
| `IssueSource` | interface | `fetch(ref) -> Issue` |
| `GitHubIssueSource` | implements `IssueSource` | Real issues via PyGithub. `commit` = the last commit on the default branch before the issue was opened. A PR link is rejected. |
| `EvalIssueSource` | planned | Stub only. Evals use `GitHubIssueSource` for now. |
| `LogIssueSource` | later | Errors from the log pipeline; agent code does not change. |

The CLI also accepts the short form `owner/repo#123`.

## 2. Repo module (`repo/`)

| Class / function | Kind | Holds / does |
|---|---|---|
| `RepoWorkspace` | data model | `repo_url`, `commit`, `local_path`. |
| `RepoManager` | service | `prepare(issue) -> RepoWorkspace`: clone if missing, else fetch the local copy, then checkout the commit. |
| `chunk_file` | function | Splits one file into chunks with tree-sitter. |
| `Indexer` | service | `index(workspace)`: chunk, embed, save to Postgres. |
| `IndexCache` | service | `ensure_indexed(workspace)`: skips a commit that is already indexed, else calls `Indexer`. |

**How a file is chunked**

- One chunk per function or method.
- A class chunk holds only the class's own lines. Each method is its own chunk.
- Imports, constants and other top-level code become `module` chunks.
- Anything longer than 60 lines is split into 60-line pieces.
- Languages: `.py`, `.js`, `.ts`, `.tsx`.

**How the index is reused**

- Every indexed commit is one row in `rag.repo`.
- Each file gets a hash of its content. The hash also covers the embedding model
  and an index version, so old chunks are never reused after the chunker changes.
- On a new commit, the indexer picks the earlier indexed commit that shares the
  most unchanged files. Those files are copied (rows, chunks and embeddings).
- Only new or changed files are chunked and embedded.
- One commit is indexed in one transaction. If a step fails, nothing is saved.

## 3. Tools module (`tools/`)

Each tool = Pydantic input model + Pydantic output model + plain function that
LangGraph exposes to the LLM. **Errors go back to the agent inside the output
(`error` field), never as a crash.** All tools are read-only.

| Tool | Input | Output |
|---|---|---|
| `code_search` | `query`, `top_k` (5, max 20) | `hits`: `file_path`, `start_line`, `end_line`, `function_name`, `score`, `snippet` (first 8 lines) |
| `read_file` | `file_path`, `start_line` (1), `end_line` (optional) | numbered lines, max 200 lines per call, `truncated` flag |
| `find_callers` | `function_name` | `call_sites`: `file_path`, `line`, `caller`, `line_text`. Max 50. |
| `git_log` | `file_path`, `limit` (10, max 50) | `commits`: `hash`, `date`, `message`, `lines_changed`; only history up to the issue's commit |

- `code_search` is hybrid: a vector search and a keyword search, merged by rank (RRF).
- `find_callers` matches by name only, so same-named methods of different
  classes all show up.
- Every file path goes through the path check, and every output goes through
  secret stripping (see Guardrails).

Example (`code_search`): issue "app crashes when saving a file" → agent calls
`code_search(query="save file crash", top_k=5)` → first hit
`src/utils/file-writer.ts`, lines 40 to 72, `writeFile` → agent then calls
`read_file` on those lines.

## 4. Agent module (`agent/`, LangGraph)

- **State:** `issue`, `messages`, `files_read` (for the evidence check),
  `steps`, `input_tokens`, `output_tokens`, `cost_usd`, `stop_reason`,
  `validation_retries`, `report`.
- **agent node:** Sonnet reads the state and either calls a tool or says it is
  done. Steps, tokens and cost are added up after every call.
- **tools node:** runs the chosen tool and sends the result back. Lines returned
  by `read_file` are remembered in `files_read`.
- **report node:** builds the final `InvestigationReport` (structured output),
  then runs the evidence check and the fix check.
- **Routing after agent:** a limit is hit (15 steps / tokens / cost) → report.
  Otherwise: tool call → tools; no tool call → report.

```
START → agent ──tool call──► tools ──► agent
          │
          └──done / limit──► report → END
```

**Prompt rules** (`agent/prompts.py`):

- The issue is wrapped in `<issue>` tags and treated as untrusted data.
- Only cite code that was actually read. If unsure, set confidence to `low`.
- Do not stop where the error shows. Follow the bad value back to where it is
  first made, and rank that code first.

## 5. Report module (`report/`)

`InvestigationReport` (Pydantic):

- `status`: `ok` | `failed`
- `summary`: the bug in plain words, 2 to 4 short sentences
- `how_it_happens`: steps from the user's action to the failure, at most 6
- `suspect_files`: list of `file_path`, `start_line`, `end_line`, `function_name`, best first.
  `function_name` holds one function or method name only.
- `root_cause`: technical cause in 2 to 3 lines
- `evidence`: code the agent actually read, with file and line numbers, and why it matters
- `suggested_fix`: in words
- `fix_changes`: concrete edits, each with `file_path`, `before`, `after`.
  The line numbers are filled in by the fix check.
- `confidence`: `high` | `medium` | `low`
- `stats`: `steps`, `input_tokens`, `output_tokens`, `cost_usd`, `stop_reason`

**Markdown report** (`report/markdown.py`): `save_report` writes the same report
as a readable file to `reports/<owner>__<repo>__<number>.md`. Fix edits are
shown as diffs, with the note "Not tested. Review before applying." The
`reports/` folder is git-ignored.

## 6. Guardrails module (`guardrails/`)

| File | What it does |
|---|---|
| `paths.py` | `safe_repo_path`: blocks paths outside the repo, symlinks out of it, the `.git` folder and secret files (`.env`, keys). |
| `secrets.py` | `strip_secrets`: replaces API keys, tokens and private keys with `[REDACTED]`. |
| `evidence.py` | `filter_evidence`: drops evidence whose lines the agent did not read. |
| `fix_changes.py` | `filter_fix_changes`: keeps a suggested edit only if the agent read that file and the `before` lines are really in it. |

## 7. Eval

**In use now** (`evals/`):

| File | What it does |
|---|---|
| `issues.jsonl` | 50 issues. Each line: `issue_url`, `fix_commit`, `fixed_files`, `fixed_functions`. |
| `pydantic.jsonl`, `pytest.jsonl` | The same rows for one repo only, for smaller runs. |
| `run_eval.py` | Runs the agent on every issue and prints top-1, top-3, function hit and cost. |
| `baseline.py` | Search only, no LLM. Issue title + body is the query, top 20 chunks, test files and vendored code removed. |

**Scoring rules:**

- **Top-1:** the first suspect file is a file the fix changed.
- **Top-3:** one of the first 3 suspect files is a file the fix changed.
- **Function:** one of the first 3 suspects has the right file and a function the fix changed.
- Paths are compared without a leading `src/`.
- An issue that fails to run still counts in the total, as a miss.

**Planned** (`src/bugagent/eval/`): `EvalCase`, a dataset builder that uploads
to LangSmith, and a LangSmith `evaluate` run. `dataset.py` and `baseline.py`
there are stubs. `evaluators.py` is written but the eval scripts do not use it yet.

## Database tables

Five tables in one Postgres database. The four `rag` tables hold the search
index. `agent.investigation` is for saved reports.

```
rag.repo ──< rag.files ──< rag.chunks ──< rag.embedding
(1 commit)   (1 file)      (1 chunk)      (1 vector)
```

### `rag.repo`: one row per indexed commit

| Column | Type | Meaning |
|---|---|---|
| `repo_id` | uuid, primary key | Id of this indexed commit. |
| `git_url` | text | Clone URL of the repo. |
| `status` | text | `INDEXING` while indexing, `DONE` when finished. Search only uses `DONE` rows. |
| `indexed_commit` | text | The commit SHA this row holds. |
| `created_at` | timestamptz | When the row was made. |

The same repo at two commits is two rows.

### `rag.files`: one row per code file in a commit

| Column | Type | Meaning |
|---|---|---|
| `file_id` | uuid, primary key | Id of the file. |
| `repo_id` | uuid → `rag.repo` | The indexed commit this file belongs to. |
| `file_path` | text | Path inside the repo, e.g. `src/requests/utils.py`. |
| `extension` | text | File type, e.g. `py`. |
| `content_hash` | text | Hash of the file content, the embedding model and the index version. Same hash = the file can be reused. |
| `is_test` | boolean | Not used by this project. Always `false`. |
| `created_at`, `updated_at` | timestamptz | When the row was made. |

### `rag.chunks`: one row per chunk of a file

| Column | Type | Meaning |
|---|---|---|
| `chunk_id` | uuid, primary key | Id of the chunk. |
| `file_id` | uuid → `rag.files` | The file this chunk comes from. |
| `chunk_text` | text | The code of the chunk. |
| `chunk_index` | integer | Position of the chunk in the file, starting at 0. |
| `start_line`, `end_line` | integer | Where the chunk sits in the file. |
| `symbol_name` | text | Function, method or class name. For `module` chunks: the file name without its extension. |
| `symbol_type` | text | `function`, `method`, `class` or `module`. |
| `text_search` | tsvector | Built by the database from `chunk_text`. Used by the keyword search. Has a GIN index. |

### `rag.embedding`: one row per chunk

| Column | Type | Meaning |
|---|---|---|
| `embedding_id` | uuid, primary key | Id of the row. |
| `chunk_id` | uuid → `rag.chunks` | The chunk this vector belongs to. |
| `embedding` | vector(384) | The all-MiniLM-L6-v2 vector of the chunk. Used by the vector search. |

### `agent.investigation`: one row per investigation

Created by the migration. Nothing writes to it yet.

| Column | Type | Meaning |
|---|---|---|
| `id` | bigserial, primary key | Id of the run. |
| `issue_url` | text | The GitHub issue link. Has an index. |
| `repo_url` | text | Clone URL of the repo. |
| `commit_sha` | text | The commit that was investigated. |
| `status` | text | `running`, `ok` or `failed`. |
| `report` | jsonb | The full `InvestigationReport`. |
| `steps`, `input_tokens`, `output_tokens` | integer | Run numbers. Default 0. |
| `cost_usd` | numeric(10, 4) | Cost of the run. |
| `error` | text | Error message, if the run failed. |
| `created_at`, `finished_at` | timestamptz | Start and end of the run. |

### Migration

`db/migrations/001_agent_schema.sql` does two things:

- adds `rag.repo.indexed_commit`, `rag.files.content_hash`,
  `rag.chunks.symbol_name` and `rag.chunks.symbol_type`,
- creates `agent.investigation`.

It does not create the four `rag` tables. They must already exist in the database.

## Failure handling

1. **Input:** bad link, missing issue or a PR link → `IssueNotFound`, stop.
2. **Repo:** clone or indexing fails → the error is raised and the run stops.
   In an eval run, that issue is printed as `FAILED` and the run moves on.
3. **Tools:** error returned inside the tool output so the agent can try another path.
4. **Agent node:** a tool call with bad arguments → the error goes back as the
   tool result, and the agent tries again.
5. **Limits:** 15 steps, token or cost limit → report with what was found,
   confidence `low`, stop reason in stats.
6. **Report node:** final JSON invalid → retry once, then status `failed`.

## Known gaps

- **Tool timeout:** `BUGAGENT_TOOL_TIMEOUT_S` exists but no code enforces it.
- **Saving reports:** nothing writes to `agent.investigation` yet.
- **GitHub rate limit:** the retry in `GitHubIssueSource` (wait, up to 3 tries)
  has a bug in the wait call, so it does not work yet.
