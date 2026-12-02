"""Input data models."""

import re

from pydantic import BaseModel

_ISSUE_URL = re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+)/issues/(\d+)/?$")


class IssueNotFound(Exception):
    """Bad link, or the issue does not exist."""


class IssueRef(BaseModel):
    owner: str
    repo: str
    number: int

    @classmethod
    def from_url(cls, url: str) -> "IssueRef":
        m = _ISSUE_URL.match(url.strip())
        if not m:
            raise IssueNotFound(f"Not a GitHub issue link: {url}")
        return cls(owner=m.group(1), repo=m.group(2), number=int(m.group(3)))

    @property
    def repo_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}.git"


class Issue(BaseModel):
    url: str
    repo_url: str
    commit: str
    title: str
    body: str = ""
    labels: list[str] = []
