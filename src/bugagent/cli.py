"""CLI: `bugagent investigate <issue-url>`."""

import typer

app = typer.Typer(help="Investigate a GitHub issue and report the likely cause.")


@app.command()
def investigate(issue_url: str) -> None:
    """Fetch the issue, prepare the repo, run the agent, print the report."""
    # Flow (docs/flow.md):
    # 1. IssueRef.from_url -> GitHubIssueSource.fetch
    # 2. RepoManager.prepare -> IndexCache.ensure_indexed
    # 3. agent.graph.run_investigation -> InvestigationReport
    # 4. save to agent.investigation, print, write reports/<owner>-<repo>-<n>.md
    raise NotImplementedError


@app.command()
def version() -> None:
    from bugagent import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    app()
