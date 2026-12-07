import json
import sys
from pathlib import Path

from bugagent.cli import parse_issue
from bugagent.config import settings
from bugagent.input import GitHubIssueSource, IssueRef
from bugagent.repo.services import RepoManager
from bugagent.tools.code_tools import CodeTools
from bugagent.tools.models import CodeSearchInput


def norm(path: str) -> str:
    # requests moved its code to src/ later, so compare paths without it
    return path.removeprefix("src/")


def is_noise(path: str) -> bool:
    # Test files and vendored libraries (old requests ships urllib3 under requests/packages/)
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") or name.startswith("test_") or "/packages/" in path


def main(dataset: str = "evals/issues.jsonl") -> None:
    lines = Path(dataset).read_text().splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    source = GitHubIssueSource(settings.github_token)
    repos = RepoManager(settings.bugagent_repos_dir)
    top1 = top3 = 0

    for row in rows:
        _, _, number = parse_issue(row["issue_url"])
        issue = source.fetch(IssueRef.from_url(row["issue_url"]))
        ws = repos.prepare(issue)

        # Search only, no Claude: the issue text is the query
        query = f"{issue.title}\n{issue.body or ''}"
        out = CodeTools(ws).code_search(CodeSearchInput(query=query, top_k=20))
        if out.error:
            print(f"#{number}: FAILED {out.error}")
            continue

        expected = {norm(p) for p in row["fixed_files"]}
        # Hits are chunks: skip tests and vendored code, keep each file once, in rank order
        found = list(dict.fromkeys(
            norm(h.file_path) for h in out.hits if not is_noise(norm(h.file_path))
        ))
        hit1 = bool(found) and found[0] in expected
        hit3 = any(p in expected for p in found[:3])
        top1 += hit1
        top3 += hit3
        print(f"#{number}: top1={hit1} top3={hit3} found={found[:3]} expected={sorted(expected)}")

    n = len(rows)
    print(f"Strong baseline Top-1: {top1}/{n}  Top-3: {top3}/{n}")


if __name__ == "__main__":
    main(*sys.argv[1:])