# Flow of one investigation

```
bugagent investigate https://github.com/owner/repo/issues/123
```

The short form `owner/repo#123` works too.

1. **Parse the link.** `IssueRef.from_url` gets owner, repo and issue number.
2. **Fetch the issue.** `GitHubIssueSource.fetch` returns title, body, labels and
   the commit to look at: the last commit before the issue was opened. So the
   agent sees the code as the reporter saw it, and never sees the fix.
3. **Prepare the repo.** `RepoManager.prepare` clones the repo, or fetches the
   local copy, and checks out that commit.
4. **Index (cached).** `IndexCache.ensure_indexed` checks if this commit is
   already indexed. If yes, nothing to do. If no, `Indexer` indexes it: files
   that did not change since an earlier indexed commit are copied, and only new
   or changed files are chunked (tree-sitter) and embedded.
5. **Start the agent.** It gets the issue (marked as untrusted text) and the four
   tools.
6. **Loop.** The LLM picks a tool, the tool runs, the result goes back:
   - `code_search` to find candidate code,
   - `read_file` to read it properly,
   - `find_callers` to follow how execution reaches it,
   - `git_log` to see recent changes that may have caused the bug.

   After each step it states a hypothesis ("the null check is missing in
   `writeFile`") and picks the next tool to confirm or reject it. If the error
   shows in one place, it follows the bad value back to where it is first made.
7. **Stop.** The agent says it is done, or it hits 15 steps / the token budget /
   the cost budget.
8. **Report.** The report node writes an `InvestigationReport`. Two checks run
   on it:
   - evidence that does not match lines the agent read is dropped,
   - a suggested code edit is dropped if its `before` lines are not really in the file.
9. **Save + show.** The report is printed as JSON in the terminal and saved as
   Markdown to `reports/<owner>__<repo>__<number>.md`. The trace is in LangSmith
   when tracing is turned on in `.env`. Saving to the `agent.investigation`
   table is planned.

## Eval flow

1. **Dataset.** `evals/issues.jsonl` holds closed issues that were fixed by a
   merged PR. Each line has the issue link, the fix commit, and the files and
   functions the fix changed.
2. **Agent run.** `python evals/run_eval.py <dataset>` runs the same
   investigation as the CLI on every issue. The agent gets only the issue text.
3. **Baseline run.** `python evals/baseline.py <dataset>` runs search only, with
   no LLM, on the same issues.
4. **Score.** Both scripts compare the answer with the files the real fix
   changed and print top-1 and top-3 file hit. The agent run also prints
   function hit and cost.
5. **Write up.** Numbers go into [eval-results.md](eval-results.md) and the README.

Planned: a dataset builder and a LangSmith `evaluate` run, so scores show up
next to the traces.

## Later phases

- **Patch + tests:** agent writes a diff; Docker container (no network,
  CPU/memory limits, timeout) applies it and runs the fail-to-pass tests.
- **Draft PR:** only after human approval, from a branch on the user's fork.
- **Log input:** Kafka → filter → Drain3 grouping → `LogIssueSource` → same agent.
- **GitHub Action:** runs on new issues in your own repos, posts the report as a
  comment after approval.
