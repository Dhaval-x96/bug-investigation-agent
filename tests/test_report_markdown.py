from pathlib import Path

from bugagent.guardrails.fix_changes import filter_fix_changes
from bugagent.input.models import Issue
from bugagent.report.markdown import render_markdown, save_report
from bugagent.report.models import Evidence, FixChange, InvestigationReport, SuspectFile

COMMIT = "7341690e842a23cf18ded0abd9229765fa88c4e2"
SOURCE = (
    "def get_netrc_auth(url):\n"
    "    ri = urlparse(url)\n"
    "    host = ri.netloc.split(':')[0]\n"
    "    return lookup(host)\n"
)


def _issue() -> Issue:
    return Issue(
        url="https://github.com/psf/requests/issues/6964",
        repo_url="https://github.com/psf/requests.git",
        commit=COMMIT,
        title="Netrc credential leak",
    )


def _report(**extra) -> InvestigationReport:
    return InvestigationReport(
        summary="requests can send a saved password to the wrong website.",
        how_it_happens=["You call requests.get().", "get_netrc_auth picks the wrong host."],
        suspect_files=[SuspectFile(file_path="src/requests/utils.py", start_line=238,
                                   end_line=248, function_name="get_netrc_auth")],
        root_cause="The host is taken from the raw netloc.",
        evidence=[Evidence(file_path="src/requests/utils.py", start_line=2, end_line=3,
                           code="    host = ri.netloc.split(':')[0]", why="Userinfo is kept.")],
        suggested_fix="Use ri.hostname.",
        confidence="high",
        **extra,
    )


def test_markdown_has_every_section_and_links_to_the_commit():
    change = FixChange(
        file_path="src/requests/utils.py",
        before="    host = ri.netloc.split(':')[0]",
        after="    host = ri.hostname",
    )
    md = render_markdown(_issue(), _report(fix_changes=[change]))

    assert md.startswith("# Investigation report: psf/requests#6964")
    for heading in ("## In plain words", "## How it happens", "## Root cause (technical)",
                    "## Suspects", "## Evidence", "## Suggested fix"):
        assert heading in md
    assert "1. You call requests.get()." in md
    assert f"/blob/{COMMIT}/src/requests/utils.py#L238-L248" in md
    assert "-    host = ri.netloc.split(':')[0]" in md
    assert "+    host = ri.hostname" in md
    assert "*Not tested. Review before applying.*" in md


def test_markdown_skips_empty_sections():
    md = render_markdown(_issue(), InvestigationReport(status="failed"))

    assert "The investigation failed" in md
    assert "## In plain words" not in md
    assert "## Suggested fix" not in md


def test_code_with_backticks_cannot_break_the_block():
    report = _report()
    report.evidence[0].code = "x = '```'"
    md = render_markdown(_issue(), report)

    assert "````python\nx = '```'\n````" in md


def test_save_report_writes_one_file_per_issue(tmp_path: Path):
    path = save_report(_issue(), _report(), out_dir=tmp_path)

    assert path == tmp_path / "psf__requests__6964.md"
    assert path.read_text().startswith("# Investigation report")


def test_fix_change_shows_where_it_goes_once_the_guardrail_found_it():
    change = FixChange(file_path="src/requests/utils.py", before="a", after="b",
                       start_line=240, end_line=245)
    md = render_markdown(_issue(), _report(fix_changes=[change]))

    assert f"/blob/{COMMIT}/src/requests/utils.py#L240-L245)" in md
    assert "lines 240–245**" in md


def test_llm_schema_does_not_ask_for_fix_line_numbers():
    props = FixChange.model_json_schema()["properties"]

    assert set(props) == {"file_path", "before", "after"}


def test_fix_change_kept_only_when_before_is_really_in_a_read_file(tmp_path: Path):
    (tmp_path / "src/requests").mkdir(parents=True)
    (tmp_path / "src/requests/utils.py").write_text(SOURCE)
    (tmp_path / "other.py").write_text(SOURCE)
    read = {"src/requests/utils.py": {1, 2, 3, 4}}

    real = FixChange(file_path="src/requests/utils.py",
                     before="    host = ri.netloc.split(':')[0]  \n", after="    host = ri.hostname")
    invented = FixChange(file_path="src/requests/utils.py",
                         before="    host = parse_host(url)", after="    host = ri.hostname")
    wrong_indent = FixChange(file_path="src/requests/utils.py",
                             before="host = ri.netloc.split(':')[0]", after="x")
    not_read = FixChange(file_path="other.py",
                         before="    host = ri.netloc.split(':')[0]", after="x")
    outside = FixChange(file_path="../secret.py", before="anything", after="x")

    kept = filter_fix_changes([real, invented, wrong_indent, not_read, outside], read, tmp_path)

    assert kept == [real]
    assert (real.start_line, real.end_line) == (3, 3)


def test_fix_change_line_numbers_count_blank_lines_at_the_top(tmp_path: Path):
    (tmp_path / "m.py").write_text("\n\n" + SOURCE)
    change = FixChange(file_path="m.py",
                       before="    ri = urlparse(url)\n    host = ri.netloc.split(':')[0]",
                       after="    host = urlparse(url).hostname")

    kept = filter_fix_changes([change], {"m.py"}, tmp_path)

    assert (kept[0].start_line, kept[0].end_line) == (4, 5)