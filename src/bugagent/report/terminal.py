"""Terminal view of one pipeline run: investigate -> setup -> reproduce -> fix -> verify."""

import re

from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from bugagent.fix.models import FixResult
from bugagent.fix.verify import VerifyResult
from bugagent.input.models import Issue
from bugagent.report.models import InvestigationReport
from bugagent.setup.models import SetupResult

PYTEST_SUMMARY = re.compile(r"\b\d+ (passed|failed|errors?|skipped)\b")


def _pytest_summary(output: str) -> str:
    """Last pytest result line, e.g. '1 failed in 0.02s'."""
    for line in reversed(output.splitlines()):
        line = line.strip().strip("=").strip()
        if PYTEST_SUMMARY.search(line):
            return line
    return "-"


def _mark(ok: bool | None) -> str:
    return "➖" if ok is None else ("✅" if ok else "❌")


def _money(usd: float, earlier: bool = False) -> str:
    return f"[dim]${usd:.3f} (earlier)[/]" if earlier else f"${usd:.3f}"


def show_pipeline(
    console: Console,
    issue: Issue,
    report: InvestigationReport,
    setup: SetupResult,
    fix: FixResult | None,
    verify: VerifyResult | None,
    *,
    report_cached: bool = False,
    setup_cached: bool = False,
) -> None:
    console.print()
    console.rule(f"[bold]{issue.url}")
    console.print(f"[bold]{issue.title}[/]   [dim]commit {issue.commit[:10]}[/]")
    console.print()

    # ---------- 1. one line per stage ----------
    t = Table(title="Pipeline", title_style="bold", header_style="bold")
    t.add_column("Stage")
    t.add_column("", justify="center")
    t.add_column("Result")
    t.add_column("Steps", justify="right")
    t.add_column("Cost", justify="right")

    rs = report.stats
    t.add_row("1. Investigate", _mark(report.status == "ok"),
              f"confidence {report.confidence}" + (" [dim](saved report)[/]" if report_cached else ""),
              str(rs.steps), _money(rs.cost_usd, report_cached))
    t.add_row("2. Setup", _mark(setup.status == "ready"),
              f"{setup.status}  [dim]{setup.image or ''}[/]" + (" [dim](cache)[/]" if setup_cached else ""),
              str(setup.steps), _money(setup.cost_usd, setup_cached))

    this_run = (0 if report_cached else rs.cost_usd) + (0 if setup_cached else setup.cost_usd)
    total = rs.cost_usd + setup.cost_usd

    if fix is not None:
        reproduced = None if fix.status == "failed" and not fix.before_fix_output else bool(fix.before_fix_output)
        t.add_row("3. Reproduce", _mark(reproduced),
                  f"old code: {_pytest_summary(fix.before_fix_output)}" if fix.before_fix_output
                  else "no failing test", "", "")
        t.add_row("4. Fix", _mark(fix.status == "fixed"),
                  f"{fix.status}, attempt {fix.attempts}/2"
                  + (f", new code: {_pytest_summary(fix.after_fix_output)}" if fix.after_fix_output else ""),
                  str(fix.steps), _money(fix.cost_usd))
        this_run += fix.cost_usd
        total += fix.cost_usd
    if verify is not None:
        t.add_row("5. Verify", _mark(verify.status == "verified"),
                  verify.status + (f": {verify.reason}" if verify.reason else ""), "", "$0 (no LLM)")

    t.add_section()
    t.add_row("[bold]Total", "", "", "", f"[bold]${this_run:.3f}[/] this run\n[dim]${total:.3f} all stages[/]")
    console.print(t)

    # ---------- 2. details ----------
    d = Table.grid(padding=(0, 2))
    d.add_column(style="bold", no_wrap=True)
    d.add_column()
    suspects = ", ".join(
        f"{s.file_path}" + (f" ({s.function_name})" if s.function_name else "") for s in report.suspect_files[:3]
    )
    d.add_row("Report suspects", suspects or "-")
    d.add_row("Root cause", report.root_cause or "-")
    if setup.notes:
        d.add_row("Setup notes", setup.notes)
    if fix is not None:
        d.add_row("Files changed", ", ".join(fix.files_changed) or "-")
        d.add_row("Outside report",
                  f"[red]{', '.join(fix.outside_report)}[/] (lower confidence)" if fix.outside_report else "none ✅")
        d.add_row("Old tests run", fix.regression_tests or "-")
        d.add_row("Regressions", f"[red]{', '.join(fix.regressions)}[/]" if fix.regressions else "none ✅")
        if fix.notes:
            d.add_row("Fix notes", fix.notes)
    console.print(Panel(d, title="Details", title_align="left"))

    # ---------- 3. the new test and the patch ----------
    if fix is not None and fix.test_code:
        console.print(Panel(Syntax(fix.test_code, "python", line_numbers=True, word_wrap=True),
                            title=f"New test: {fix.test_path}", title_align="left"))
    if fix is not None and fix.patch:
        console.print(Panel(Syntax(fix.patch, "diff", word_wrap=True), title="Patch", title_align="left"))

    # ---------- 4. why it failed, if it did ----------
    if setup.status != "ready":
        console.print(Panel(f"{setup.error or setup.notes or setup.stop_reason}",
                            title="[red]Setup failed", border_style="red", title_align="left"))
    elif fix is not None and fix.status != "fixed":
        console.print(Panel(f"{fix.notes or fix.stop_reason}\n\n{fix.after_fix_output[-1500:]}",
                            title=f"[red]Fix: {fix.status}", border_style="red", title_align="left"))
    elif verify is not None and verify.status != "verified":
        console.print(Panel(f"{verify.reason}\n\n{verify.output[-1500:]}",
                            title="[red]Verify failed", border_style="red", title_align="left"))

    # ---------- 5. verdict ----------
    if verify is not None and verify.status == "verified":
        verdict, style = "VERIFIED ✅   bug reproduced, fixed, nothing else broke", "bold green"
    elif setup.status != "ready":
        verdict, style = "SETUP FAILED ❌", "bold red"
    elif fix is not None and fix.status == "not_reproduced":
        verdict, style = "NOT REPRODUCED ❌", "bold yellow"
    else:
        verdict, style = "NOT FIXED ❌", "bold red"
    console.print(Panel(Text(verdict, style=style, justify="center"), border_style=style.split()[-1]))
