import pytest

from bugagent.guardrails.paths import PathNotAllowed, safe_repo_path
from bugagent.guardrails.secrets import REDACTED, strip_secrets


def test_path_inside_repo_is_allowed(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1")
    assert safe_repo_path(tmp_path, "src/a.py") == (tmp_path / "src" / "a.py").resolve()


@pytest.mark.parametrize("bad", ["../outside.py", "/etc/passwd", ".env", ".env.local", "certs/server.key", ".git/config"])
def test_blocked_paths(tmp_path, bad):
    with pytest.raises(PathNotAllowed):
        safe_repo_path(tmp_path, bad)


def test_symlink_out_of_repo_is_blocked(tmp_path):
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("secret")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "link.txt").symlink_to(outside)
    with pytest.raises(PathNotAllowed):
        safe_repo_path(repo, "link.txt")


def test_strip_secrets():
    code = 'API_KEY = "abcd1234efgh5678"\ntoken = ghp_' + "a" * 36 + "\nname = 'bob'"
    out = strip_secrets(code)
    assert "abcd1234efgh5678" not in out
    assert "ghp_" not in out
    assert out.count(REDACTED) == 2
    assert "name = 'bob'" in out
