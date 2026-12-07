import json
import sys
from pathlib import Path

from bugagent.cli import parse_issue, run_investigation


def norm(path: str) -> str:
    # requests moved its code to src/ later, so compare paths without it
    return path.removeprefix("src/")


def short(name: str | None) -> str:
    # "HTTPAdapter.request_url" -> "request_url"
    return (name or "").split(".")[-1]


def main(dataset: str = "evals/issues.jsonl") -> None:
    lines = Path(dataset).read_text().splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    top1 = top3 = func3 = 0
    total_cost = 0.0

    for row in rows:
        owner, repo, number = parse_issue(row["issue_url"])
        try:
            report = run_investigation(owner, repo, number)["report"]
        except Exception as e:
            # One failed issue should not stop the whole eval
            print(f"#{number}: FAILED {e}")
            continue
        if report is None:
            print(f"#{number}: FAILED no report")
            continue

        # File level: keep each file once, in the agent's order
        expected = {norm(p) for p in row["fixed_files"]}
        found = list(dict.fromkeys(norm(s.file_path) for s in report.suspect_files))
        hit1 = bool(found) and found[0] in expected
        hit3 = any(p in expected for p in found[:3])

        # Function level: a first-3 suspect with the right file AND the right function
        expected_funcs = {short(f) for f in row.get("fixed_functions", [])}
        found_funcs = [(norm(s.file_path), short(s.function_name)) for s in report.suspect_files[:3]]
        fhit = any(p in expected and f in expected_funcs for p, f in found_funcs if f)

        top1 += hit1
        top3 += hit3
        func3 += fhit
        total_cost += report.stats.cost_usd
        print(f"#{number}: top1={hit1} top3={hit3} func={fhit} "
              f"files={found[:3]} funcs={found_funcs} expected={sorted(expected_funcs)}")

    n = len(rows)
    print(f"Top-1: {top1}/{n}  Top-3: {top3}/{n}  Function: {func3}/{n}  Cost: ${total_cost:.2f}")


if __name__ == "__main__":
    main(*sys.argv[1:])