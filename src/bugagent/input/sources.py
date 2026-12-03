"""Where issues come from. The agent only sees `Issue`, never the source."""

from abc import ABC, abstractmethod
from time import time
from github import Auth, Github, GithubException, RateLimitExceededException

from bugagent.input.models import Issue, IssueNotFound, IssueRef


class IssueSource(ABC):
    @abstractmethod
    def fetch(self, ref: IssueRef) -> Issue: ...


class GitHubIssueSource(IssueSource):
    """Real issues via PyGithub. Commit = default branch head."""

    def __init__(self, token: str):
        self.gh = Github(auth=Auth.Token(token)) if token else Github()

    def fetch(self, ref: IssueRef) -> Issue:
        for attempt in range(3):
            try:
                repo = self.gh.get_repo(f"{ref.owner}/{ref.repo}")
                issue = repo.get_issue(ref.number)
                if issue.pull_request is not None:
                    raise IssueNotFound(f"#{ref.number} is a PR, not an issue")
                head = repo.get_commits(sha = repo.default_branch, until=issue.created_at)[0].sha
                return Issue(
                    url=issue.html_url,
                    repo_url=ref.repo_url,
                    commit=head,
                    title=issue.title,
                    body=issue.body or "",
                    labels=[label.name for label in issue.labels])
            except RateLimitExceededException:
                    time.sleep(2**attempt * 10)
            except GithubException as e:
                if e.status == 404:
                    raise IssueNotFound(f"Issue not found: {ref}") from e
                raise
        raise IssueNotFound("GitHub rate limit, try again later")


class EvalIssueSource(IssueSource):
    """Issues from the eval dataset. Commit = the one just before the real fix."""

    def __init__(self, cases: dict[str, "object"]):
        self.cases = cases  # issue_url -> EvalCase

    def fetch(self, ref: IssueRef) -> Issue:
        raise NotImplementedError
