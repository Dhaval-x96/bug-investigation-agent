"""Baseline: hybrid search on the issue text, top file = the answer. The agent must beat this."""

from bugagent.input.models import Issue
from bugagent.report.models import InvestigationReport


def baseline_investigate(issue: Issue) -> InvestigationReport:
    raise NotImplementedError
