# Low Level Design

Modules run in this order: **input → repo → tools → agent → report → eval**.
The Docker sandbox is a later phase, not MVP. The baseline runs inside eval.

Code lives in `src/bugagent/<module>/`.

## 1. Input module (`input/`)

| Class | Kind | Holds / does |
|---|---|---|
| `IssueRef` | data model | `owner`, `repo`, `number`. `from_url(url)` parses `github.com/owner/repo/issues/123`. |
| `Issue` | data model | `repo_url`, `commit`, `title`, `body`, `labels`, `url`. |
| `IssueSource` | interface | `fetch(ref) -> Issue` |
| `GitHubIssueSource` | implements `IssueSource` | Real issues via PyGithub; commit = default branch head. |
| `EvalIssueSource` | implements `IssueSource` | Issues from the eval dataset; commit = the one just before the fix. |
| `LogIssueSource` | later | Errors from the log pipeline; agent code does not change. |

## 2. Repo module (`repo/`)

| Class | Kind | Holds / does |
|---|---|---|
| `RepoWorkspace` | data model | `repo_url`, `commit`, `local_path`. |
| `RepoManager` | service | `prepare(issue) -> RepoWorkspace`: clone if missing, else fetch + checkout the commit. |
| `Indexer` | service | `index(workspace)`: tree-sitter, one chunk per function or class (long ones split to fit ~256 tokens for MiniLM), embeddings, save to Postgres. |
| `IndexCache` | service | Remembers `indexed_commit` per repo. On a new commit, re-index only files from `git diff old..new`. |

## 3. Tools module (`tools/`)

Each tool = Pydantic input model + Pydantic output model + plain function that
LangGraph exposes to the LLM. **Errors go back to the agent inside the output
(`error` field), never as a crash.** All tools are read-only.

| Tool | Input | Output |
|---|---|---|
| `code_search` | `query`, `top_k` (5) | `hits`: `file_path`, `start_line`, `end_line`, `function_name`, `score`, short `snippet` |
| `read_file` | `file_path`, `start_line`, `end_line` | numbered lines, max 200 lines per call |
| `find_callers` | `function_name` | call sites: `file_path`, `line`, `caller`, `line_text` (tree-sitter) |
| `git_log` | `file_path`, `limit` (10) | commits: `hash`, `date`, `message`, `lines_changed`; only history up to the target commit |

Example (`code_search`): issue "app crashes when saving a file" → agent calls
`code_search(query="save file crash", top_k=5)` → first hit
`src/utils/file-writer.ts`, lines 40–72, `writeFile` → agent then calls
`read_file` on those lines.

## 4. Agent module (`agent/`, LangGraph)

- **State:** `issue`, `messages`, `files_read` (for the evidence check),
  `steps`, `input_tokens`, `output_tokens`, `cost_usd`, `stop_reason`,
  `validation_retries`.
- **agent node:** Sonnet reads the state and either calls a tool or says it is done.
- **tools node:** runs the chosen tool, writes the result to state, goes back to agent.
- **report node:** builds the final `InvestigationReport` (structured output).
- **Routing after agent:** tool call → tools; done, or 15 steps / token / cost
  limit hit → report.

```
START → agent ──tool call──► tools ──► agent
          │
          └──done / limit──► report → END
```

## 5. Report module (`report/`)

`InvestigationReport` (Pydantic):

- `suspect_files`: list of `file_path`, `start_line`, `end_line`, `function_name`, best first
- `root_cause`: 2–3 lines
- `evidence`: code the agent actually read, with file and line numbers
- `suggested_fix`: in words
- `confidence`: `high` | `medium` | `low`
- `stats`: `steps`, `input_tokens`, `output_tokens`, `cost_usd`, `stop_reason`
- `status`: `ok` | `failed`

## 6. Eval module (`eval/`)

- **`EvalCase`:** issue link, commit before the fix, files and functions changed
  by the real fix.
- **Dataset builder:** finds closed issues with a linked fix PR, builds
  `EvalCase`s, uploads them to a LangSmith dataset.
- **Evaluators:** top-1 file hit, top-3 file hit, function hit.
- **Baseline:** hybrid search on issue title + body, top file = answer.
- **Run:** LangSmith `evaluate` runs agent and baseline on every case and
  compares score, steps and cost.

## Database tables

Most tables come from the RAG project. Changes:

| Table | Change |
|---|---|
| `rag.repo` | new column `indexed_commit` |
| `rag.files` | new column `content_hash` |
| `rag.chunks` | new columns `symbol_name`, `symbol_type` |
| `rag.embedding` | no change |
| `agent.investigation` | new: issue link, repo, commit, status, report (JSONB), steps, tokens, cost |

Step traces and eval results live in LangSmith, so no tables for them.
SQL: `db/migrations/001_agent_schema.sql`.

## Failure handling

1. **Input:** bad link or missing issue → `IssueNotFound`, stop. GitHub rate
   limit → wait and retry up to 3 times.
2. **Repo:** clone or indexing fails → status `failed`; eval counts it
   separately, not as a wrong answer.
3. **Tools:** error returned inside the tool output so the agent can try another path.
4. **Agent node:** tool call fails Pydantic validation → show the error, retry
   once, then go to report.
5. **Limits:** 15 steps, token or cost limit → report with what was found,
   confidence `low`, stop reason in stats.
6. **Report node:** final JSON invalid → retry once, then status `failed`.

Every failure also shows in the LangSmith trace.
