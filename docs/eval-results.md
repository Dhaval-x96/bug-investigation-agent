# Eval results

Date: 2026-12-07

**Setup:** 40 closed GitHub issues (15 requests, 15 flask, 10 pydantic) with known fix commits. Each repo is checked out at the commit before the issue was opened. An answer counts as right if the fix changed that file. The baseline is the same hybrid search with no LLM (top 20 chunks, tests and vendored code removed).

| Repo | Agent: right file first | Search: right file first | Agent cost per issue |
|---|---|---|---|
| requests | 13/15 | 8/15 | $0.06 |
| flask | 15/15 | 4/15 | $0.06 |
| pydantic | 9/10 | 1/10 | $0.17 |
| **Total** | **37/40** | **13/40** | |

- Right file in the top 3: agent 39/40, search 29/40. Right function as well: agent 37/40.
- On the same issues, only the agent was right in 25 and only search in 1 (paired test, p < 0.00001).
- Pydantic (445 files) is where search fell apart. It ranked old `pydantic/v1/` or `pydantic-core` files first, while the fixes were in `_internal/`.

**Misses:** #13369 is the one real miss: the agent named the JSON schema code, but the fix was in `_internal/_fields.py`. In #6643 and #3659 the right file was second. In #1051 and #3452 the file was right but the function was wrong.

**Caveats:** the requests and flask issues are old, so the model may remember their fixes. Ten pydantic issues is a small sample (9/10 means a likely range of 60–98%), and their expected answers have not all been checked yet.
