"""Scoring functions. Plain Python so they can be unit-tested and reused by LangSmith."""

from bugagent.eval.models import EvalCase
from bugagent.report.models import InvestigationReport


def top_k_file_hit(report: InvestigationReport, case: EvalCase, k: int) -> bool:
    guesses = [s.file_path for s in report.suspect_files[:k]]
    return any(g in case.fixed_files for g in guesses)


def function_hit(report: InvestigationReport, case: EvalCase) -> bool:
    if not case.fixed_functions:
        return False
    names = {s.function_name for s in report.suspect_files if s.function_name}
    return bool(names & set(case.fixed_functions))
