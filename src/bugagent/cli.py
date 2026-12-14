from os import path
import re

import typer
from langchain_core.messages import HumanMessage

from bugagent.agent.graph import build_graph
from bugagent.agent.prompts import issue_message
from bugagent.config import settings
from bugagent.input import GitHubIssueSource, IssueRef
from bugagent.repo.services import IndexCache, Indexer, RepoManager
from bugagent.tools.code_tools import CodeTools
from bugagent.tools.search import find_repo_id
from bugagent.report.markdown import save_report

app = typer.Typer()

# Accepts "owner/repo#123" or "https://github.com/owner/repo/issues/123"
ISSUE_RE = re.compile(r"(?:https://github\.com/)?([\w.-]+)/([\w.-]+)(?:#|/issues/)(\d+)")


def parse_issue(ref: str) -> tuple[str, str, int]:
    match = ISSUE_RE.fullmatch(ref.strip())
    if not match:
        raise typer.BadParameter("Use owner/repo#123 or a GitHub issue URL")
    owner, repo, number = match.groups()
    return owner, repo, int(number)


def initial_state(issue) -> dict:
    # Same starting state as the scratch script
    return {
        "issue": issue,
        "messages": [HumanMessage(content=issue_message(issue.title, issue.body or ""))],
        "files_read": {},
        "steps": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "stop_reason": None,
        "validation_retries": 0,
        "report": None,
    }


@app.callback()
def main():
    # Keeps "investigate" as a sub-command name
    pass


def run_investigation(owner: str, repo: str, number: int) -> dict:
    # Fetch -> prepare repo -> index if needed -> run agent; returns the final state
    ref = IssueRef.from_url(f"https://github.com/{owner}/{repo}/issues/{number}")
    gh_issue = GitHubIssueSource(settings.github_token).fetch(ref)
    typer.echo(f"Issue: {gh_issue.title}")

    ws = RepoManager(settings.bugagent_repos_dir).prepare(gh_issue)
    typer.echo(f"Commit: {ws.commit}")

    stats = IndexCache().ensure_indexed(ws)
    if stats:
        typer.echo(f"Indexed {stats.chunks} chunks "
                   f"({stats.reused_files} files reused, {stats.new_files} embedded)")

    graph = build_graph(CodeTools(ws))
    return graph.invoke(initial_state(gh_issue), config={"recursion_limit": 50})


@app.command()
def investigate(issue: str):
    owner, repo, number = parse_issue(issue)
    final = run_investigation(owner, repo, number)
    typer.echo(final["report"].model_dump_json(indent=2))
    stats = final["report"].stats
    path = save_report(final["issue"], final["report"])
    typer.echo(f"Report saved: {path}")
    typer.echo(f"Steps: {stats.steps}  Cost: ${stats.cost_usd:.3f}")
    

if __name__ == "__main__":
    app()