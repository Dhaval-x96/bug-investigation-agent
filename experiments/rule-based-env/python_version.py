# src/bugagent/sandbox/python_version.py
import re
from pathlib import Path

DEFAULT = "3.12"
MIN_SUPPORTED = (3, 8)  # oldest Python uv handles well
FILES = ("pyproject.toml", "setup.cfg", "setup.py")


def _fmt(v: tuple[int, int]) -> str:
    v = max(v, MIN_SUPPORTED)
    return f"{v[0]}.{v[1]}"


def detect_python(workdir: Path) -> str:
    """Pick a Python version for the repo from its own files."""
    # 1. .python-version
    pv = workdir / ".python-version"
    if pv.exists():
        m = re.match(r"(\d+)\.(\d+)", pv.read_text().strip())
        if m:
            return _fmt((int(m[1]), int(m[2])))

    texts = [(workdir / f).read_text(errors="ignore") for f in FILES if (workdir / f).exists()]

    # 2. classifiers: newest Python 3 version the repo was tested on
    found = {
        (int(a), int(b))
        for t in texts
        for a, b in re.findall(r"Programming Language :: Python :: (\d+)\.(\d+)", t)
    }
    py3 = [v for v in found if v[0] == 3]
    if py3:
        return _fmt(max(py3))

    # 3. upper bound in requires-python / python_requires, e.g. "<3.12" -> 3.11
    for t in texts:
        m = re.search(r"(?:requires-python|python_requires)\s*=\s*['\"]?([^'\"\n]+)", t)
        if m:
            up = re.search(r"<\s*(=?)\s*3\.(\d+)", m[1])
            if up:
                minor = int(up[2]) if up[1] else int(up[2]) - 1
                return _fmt((3, minor))

    # 4. nothing found
    return DEFAULT