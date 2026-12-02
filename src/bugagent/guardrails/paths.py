"""Guardrail 2: tools only read files inside the repo, never secret files."""

from pathlib import Path

BLOCKED_NAMES = {".env", ".npmrc", ".pypirc", "id_rsa", "id_ed25519", ".netrc"}
BLOCKED_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
BLOCKED_DIRS = {".git"}


class PathNotAllowed(Exception):
    pass


def safe_repo_path(repo_root: Path, relative: str) -> Path:
    root = repo_root.resolve()
    candidate = (root / relative).resolve()  # also resolves symlinks

    if not candidate.is_relative_to(root):
        raise PathNotAllowed(f"Path is outside the repo: {relative}")

    parts = candidate.relative_to(root).parts
    name = candidate.name
    if (
        name in BLOCKED_NAMES
        or name.startswith(".env.")
        or candidate.suffix in BLOCKED_SUFFIXES
        or any(p in BLOCKED_DIRS for p in parts)
    ):
        raise PathNotAllowed(f"Reading this file is blocked: {relative}")
    return candidate
