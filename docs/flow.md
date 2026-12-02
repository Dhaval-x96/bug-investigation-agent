# Flow of one investigation

```
bugagent investigate https://github.com/owner/repo/issues/123
```

1. **Parse the link.** `IssueRef.from_url` gets owner, repo and issue number.
2. **Fetch the issue.** `GitHubIssueSource.fetch` returns title, body, labels and
   the commit to look at (default branch head). In eval, `EvalIssueSource`
   returns the commit just before the real fix instead.
3. **Prepare the repo.** `RepoManager.prepare` clones the repo, or reuses the
   local copy and checks out the commit.
4. **Index (cached).** `IndexCache` checks which commit was indexed last. First
   time: `Indexer` runs the full RAG pipeline (read files → tree-sitter chunks per
   function → embeddings → Postgres). Later: only files changed in `git diff`.
5. **Start the agent.** It gets the issue (marked as untrusted text) and the four
   tools.
6. **Loop.** The LLM picks a tool, the tool runs, the result goes back:
   - `code_search` to find candidate code,
   - `read_file` to read it properly,
   - `find_callers` to follow how execution reaches it,
   - `git_log` to see recent changes that may have caused the bug.
   After each step it states a hypothesis ("the null check is missing in
   `writeFile`") and picks the next tool to confirm or reject it.
7. **Stop.** The agent says it is done, or it hits 15 steps / the token budget /
   the cost budget.
8. **Report.** The report node writes an `InvestigationReport`. The evidence
   check drops any snippet that does not match code the agent read.
9. **Save + show.** Report saved to `agent.investigation`, printed in the
   terminal, written to `reports/<owner>-<repo>-<number>.md`. Full trace in LangSmith.

## Eval flow

1. Dataset builder collects closed issues with a linked fix PR → `EvalCase`s →
   LangSmith dataset.
2. For each case: checkout the commit before the fix, run the agent with only
   the issue text, and run the baseline (top file from plain hybrid search).
3. Evaluators compare `suspect_files` with files/functions changed by the real fix.
4. LangSmith shows agent vs baseline: top-1 / top-3 file hit, function hit,
   steps and cost per issue. Failed clones/indexing are counted separately.

## Later phases

- **Patch + tests:** agent writes a diff; Docker container (no network,
  CPU/memory limits, timeout) applies it and runs the fail-to-pass tests.
- **Draft PR:** only after human approval, from a branch on the user's fork.
- **Log input:** Kafka → filter → Drain3 grouping → `LogIssueSource` → same agent.
- **GitHub Action:** runs on new issues in your own repos, posts the report as a
  comment after approval.
