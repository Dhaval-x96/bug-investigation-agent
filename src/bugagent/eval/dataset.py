"""Dataset builder: closed issues with a linked fix PR -> EvalCase -> LangSmith dataset."""

from bugagent.eval.models import EvalCase


def build_cases(owner: str, repo: str, limit: int = 50) -> list[EvalCase]:
    raise NotImplementedError


def upload_to_langsmith(cases: list[EvalCase], dataset_name: str) -> None:
    raise NotImplementedError
