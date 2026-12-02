import pytest

from bugagent.eval.evaluators import function_hit, top_k_file_hit
from bugagent.eval.models import EvalCase
from bugagent.input.models import IssueNotFound, IssueRef
from bugagent.report.models import InvestigationReport, SuspectFile


def test_issue_ref_from_url():
    ref = IssueRef.from_url("https://github.com/owner/my-repo/issues/123")
    assert (ref.owner, ref.repo, ref.number) == ("owner", "my-repo", 123)


def test_issue_ref_bad_url():
    with pytest.raises(IssueNotFound):
        IssueRef.from_url("https://github.com/owner/repo/pull/5")


def test_evaluators():
    case = EvalCase(
        issue_url="u", repo_url="r", commit_before_fix="a", fix_commit="b",
        fixed_files=["src/save.ts"], fixed_functions=["writeFile"],
    )
    report = InvestigationReport(suspect_files=[
        SuspectFile(file_path="src/other.ts"),
        SuspectFile(file_path="src/save.ts", function_name="writeFile"),
    ])
    assert not top_k_file_hit(report, case, 1)
    assert top_k_file_hit(report, case, 3)
    assert function_hit(report, case)
