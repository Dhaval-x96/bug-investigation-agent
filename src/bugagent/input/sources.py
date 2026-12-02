"""Where issues come from. The agent only sees `Issue`, never the source."""

from abc import ABC, abstractmethod

from bugagent.input.models import Issue, IssueRef


class IssueSource(ABC):
    @abstractmethod
    def fetch(self, ref: IssueRef) -> Issue: ...


class GitHubIssueSource(IssueSource):
    """Real issues via PyGithub. Commit = default branch head."""

    def __init__(self, token: str):
        self.token = token

    def fetch(self, ref: IssueRef) -> Issue:
        # TODO: PyGithub get_repo -> get_issue; on 404 raise IssueNotFound;
        # on rate limit wait and retry up to 3 times.
        raise NotImplementedError


class EvalIssueSource(IssueSource):
    """Issues from the eval dataset. Commit = the one just before the real fix."""

    def __init__(self, cases: dict[str, "object"]):
        self.cases = cases  # issue_url -> EvalCase

    def fetch(self, ref: IssueRef) -> Issue:
        raise NotImplementedError
