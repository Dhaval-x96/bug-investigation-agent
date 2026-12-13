from pathlib import Path

import pytest
from git import Repo

from bugagent.guardrails.secrets import REDACTED
from bugagent.repo.models import RepoWorkspace
from bugagent.tools.code_tools import MAX_CALL_SITES, CodeTools
from bugagent.tools.models import FindCallersInput

PY_SOURCE = '''import utils


def foo():
    return 1


foo()


def run():
    foobar()
    return utils.foo()


class K:
    def go(self):
        return self.foo(1)
'''

TS_SOURCE = """function run() {
  return foo();
}

class K {
  go() { return this.api.foo(2); }
}
"""


def _tools(repo_dir: Path, files: dict[str, str]) -> CodeTools:
    """A git repo with the given files tracked (staged), wrapped in CodeTools."""
    repo = Repo.init(repo_dir)
    for name, text in files.items():
        path = repo_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    repo.index.add(list(files))
    return CodeTools(RepoWorkspace(repo_url="u", commit="c", local_path=repo_dir))


def _find(tools: CodeTools, name: str):
    return tools.find_callers(FindCallersInput(function_name=name))


def test_python_calls_plain_attribute_and_method(tmp_path: Path):
    out = _find(_tools(tmp_path, {"a.py": PY_SOURCE}), "foo")

    assert out.error is None
    assert [(s.file_path, s.line, s.caller, s.line_text) for s in out.call_sites] == [
        ("a.py", 8, None, "foo()"),
        ("a.py", 13, "run", "return utils.foo()"),
        ("a.py", 18, "go", "return self.foo(1)"),
    ]


def test_typescript_calls_plain_and_member(tmp_path: Path):
    out = _find(_tools(tmp_path, {"src/b.ts": TS_SOURCE}), "foo")

    assert [(s.file_path, s.line, s.caller) for s in out.call_sites] == [
        ("src/b.ts", 2, "run"),
        ("src/b.ts", 6, "go"),
    ]


def test_no_callers_gives_empty_list(tmp_path: Path):
    out = _find(_tools(tmp_path, {"a.py": PY_SOURCE}), "does_not_exist")

    assert out.error is None and out.call_sites == []


def test_only_tracked_code_files_are_scanned(tmp_path: Path):
    tools = _tools(tmp_path, {"a.py": "foo()\n", "notes.md": "foo()\n"})
    (tmp_path / "untracked.py").write_text("foo()\n")

    out = _find(tools, "foo")

    assert [s.file_path for s in out.call_sites] == ["a.py"]


def test_symlink_out_of_the_repo_is_not_read(tmp_path: Path):
    outside = tmp_path / "outside.py"
    outside.write_text("foo()\n")
    repo_dir = tmp_path / "repo"
    tools = _tools(repo_dir, {"a.py": "foo()\n"})
    (repo_dir / "link.py").symlink_to(outside)
    Repo(repo_dir).index.add(["link.py"])

    out = _find(tools, "foo")

    assert [s.file_path for s in out.call_sites] == ["a.py"]


def test_results_are_capped(tmp_path: Path):
    out = _find(_tools(tmp_path, {"a.py": "foo()\n" * (MAX_CALL_SITES + 10)}), "foo")

    assert len(out.call_sites) == MAX_CALL_SITES
    assert out.call_sites[-1].line == MAX_CALL_SITES


def test_secrets_are_stripped_from_line_text(tmp_path: Path):
    out = _find(_tools(tmp_path, {"a.py": 'foo(api_key="abcd1234efgh5678")\n'}), "foo")

    assert "abcd1234efgh5678" not in out.call_sites[0].line_text
    assert REDACTED in out.call_sites[0].line_text


def test_not_a_git_repo_returns_error_instead_of_raising(tmp_path: Path):
    tools = CodeTools(RepoWorkspace(repo_url="u", commit="c", local_path=tmp_path))

    out = _find(tools, "foo")

    assert out.call_sites == []
    assert out.error is not None and out.error.startswith("Could not list files")
