import re

import typer
from langchain_core.messages import HumanMessage

from bugagent.agent.graph import build_graph
from bugagent.agent.prompts import issue_message
from bugagent.config import settings
from bugagent.input import GitHubIssueSource, IssueRef
from bugagent.repo.services import Indexer, RepoManager
from bugagent.tools.code_tools import CodeTools
from bugagent.tools.search import find_repo_id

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


@app.command()
def investigate(issue: str):
    owner, repo, number = parse_issue(issue)

    # 1. Fetch the issue and the commit it was reported against
    ref = IssueRef.from_url(f"https://github.com/{owner}/{repo}/issues/{number}")
    gh_issue = GitHubIssueSource(settings.github_token).fetch(ref)
    typer.echo(f"Issue: {gh_issue.title}")

    # 2. Clone the repo and check out that commit
    ws = RepoManager(settings.bugagent_repos_dir).prepare(gh_issue)
    typer.echo(f"Commit: {ws.commit}")

    # 3. Index only if this repo + commit is not indexed yet
    if find_repo_id(ws.repo_url, ws.commit) is None:
        typer.echo("Indexing...")
        total = Indexer().index(ws)
        typer.echo(f"Indexed {total} chunks")

    # 4. Run the agent
    graph = build_graph(CodeTools(ws))
    final = graph.invoke(initial_state(gh_issue), config={"recursion_limit": 50})

    typer.echo(final["report"].model_dump_json(indent=2))
    stats = final["report"].stats
    typer.echo(f"Steps: {stats.steps}  Cost: ${stats.cost_usd:.3f}")


if __name__ == "__main__":
    app()