# Eval results

Date: 2026-12-10

**Setup:** 50 closed GitHub issues (15 requests, 15 flask, 10 pydantic, 10 pytest) with known fix commits. Each repo is checked out at the commit before the issue was opened. An answer counts as right if the fix changed that file. The baseline is the same hybrid search with no LLM (top 20 chunks, tests and vendored code removed).

| Repo | Agent: right file first | Search: right file first | Agent cost per issue |
|---|---|---|---|
| requests | 13/15 | 8/15 | $0.08 |
| flask | 15/15 | 4/15 | $0.08 |
| pydantic | 10/10 | 1/10 | $0.30 |
| pytest | 8/10 | 4/10 | $0.29 |
| **Total** | **46/50** | **17/50** | $0.17 |

- Right file in the top 3: agent 49/50, search 35/50. Right function as well: agent 47/50.
- On the same issues, only the agent was right in 30 and only search in 1 (paired test, p < 0.00001).
- Search was weakest on pydantic. In 3 of 10 issues its first file was old `pydantic/v1/` or `pydantic-core` code.
- Agent misses: the right file was second in #3659, #6643 and #14700. It was not in the answer in #14635.
- Steps per issue: about 4 on requests and flask, about 8 on pydantic and pytest.
- Total cost: $8.35. The agent estimates cost from token counts.

## Earlier run and the prompt change

The first full run (2026-12-07) gave 45/50 right file first, 49/50 in the top 3 and 44/50 right function.

Three of its top-1 misses (#13369, #14700, #14635) were checked against their fix commits. In each, the agent ranked the file where the error shows above the file the fix changed. One rule was added to the system prompt: follow the bad value back to where it is first made, and rank that code first.

Pydantic and pytest (20 issues) with the old and the new prompt:

| | Old prompt | New prompt, run 1 | New prompt, run 2 | New prompt, 2026-12-10 |
|---|---|---|---|---|
| Right file first | 17/20 | 19/20 | 19/20 | 18/20 |
| Right file in top 3 | 19/20 | 19/20 | 20/20 | 19/20 |
| Right function | 16/20 | 17/20 | 18/20 | 19/20 |
| Cost | $4.51 | $5.07 | $5.21 | $5.88 |

- #13369 was right in all three runs with the new prompt.
- #14700 was right in two of them and second in the latest one.
- #14635 stayed wrong in every run.
- No issue that was right with the old prompt went wrong at top-1.

## Known issues

- **One run:** answers change from run to run (see #14700 above).
- **Old issues:** the requests and flask issues are old, so the model may remember their fixes.
- **Small samples:** 10 issues per new repo, and the pydantic and pytest expected answers have not all been checked by hand.
- **Token budget:** 4 issues (1 pydantic, 3 pytest) stopped at the 200,000 token budget. They still produced a report.
- **Pytest baseline:** pytest keeps its tests in `testing/`, which the baseline does not remove. In 2 of 10 issues its first file was a test file. Removing them would not change its top-1 score.
