# Eval results

Date: 2026-12-07

**Setup:** 50 closed GitHub issues (15 requests, 15 flask, 10 pydantic, 10 pytest) with known fix commits. Each repo is checked out at the commit before the issue was opened. An answer counts as right if the fix changed that file. The baseline is the same hybrid search with no LLM (top 20 chunks, tests and vendored code removed).

| Repo | Agent: right file first | Search: right file first | Agent cost per issue |
|---|---|---|---|
| requests | 13/15 | 8/15 | $0.06 |
| flask | 15/15 | 4/15 | $0.06 |
| pydantic | 9/10 | 1/10 | $0.17 |
| pytest | 8/10 | not run | $0.28 |
| **Total** | **45/50** | **13/40** | |

- Right file in the top 3: agent 49/50. Right function as well: agent 44/50.
- On the 40 issues with a search result, only the agent was right in 25 and only search in 1 (paired test, p < 0.00001).
- Pydantic (445 files) is where search fell apart. It ranked old `pydantic/v1/` or `pydantic-core` files first, while the fixes were in `_internal/`.

## Prompt change

Three top-1 misses (#13369, #14700, #14635) were checked against their fix commits. In each, the agent ranked the file where the error shows above the file the fix changed. One rule was added to the system prompt: follow the bad value back to where it is first made, and rank that code first. Pydantic and pytest (20 issues) were then run twice with the new prompt:

| | Old prompt (1 run) | New prompt, run 1 | New prompt, run 2 |
|---|---|---|---|
| Right file first | 17/20 | 19/20 | 19/20 |
| Right file in top 3 | 19/20 | 19/20 | 20/20 |
| Right function | 16/20 | 17/20 | 18/20 |
| Cost | $4.51 | $5.07 | $5.21 |

- #13369 and #14700 were fixed in both runs. #14635 stayed wrong in every run.
- No issue that was right before went wrong at top-1.
- Cost went up by about 15%, roughly 3 cents per issue.

## Known issues

- **Function names:** the agent sometimes writes several names in one field (`a / b / c`) or a class name instead of the method. The scorer then counts a right answer as wrong (#14683, #14700).
- **Old issues:** the requests and flask issues are old, so the model may remember their fixes.
- **Small samples:** 10 issues per new repo, and the pydantic and pytest expected answers have not all been checked by hand.
