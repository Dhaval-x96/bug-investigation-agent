"""Guardrail 6: drop evidence the agent did not actually read."""

from bugagent.report.models import Evidence

# files_read: file_path -> set of line numbers the agent saw via read_file / code_search


def filter_evidence(evidence: list[Evidence], files_read: dict[str, set[int]]) -> list[Evidence]:
    kept = []
    for ev in evidence:
        seen = files_read.get(ev.file_path, set())
        if all(n in seen for n in range(ev.start_line, ev.end_line + 1)):
            kept.append(ev)
    return kept
