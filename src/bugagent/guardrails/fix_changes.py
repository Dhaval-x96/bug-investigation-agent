"""Guardrail 7: drop suggested code edits whose `before` text is not really in the file."""

from collections.abc import Container
from pathlib import Path

from bugagent.guardrails.paths import PathNotAllowed, safe_repo_path
from bugagent.report.models import FixChange


def _strip_trailing(lines: list[str]) -> list[str]:
    # Trailing spaces never matter; indentation still has to match
    return [line.rstrip() for line in lines]


def _block_lines(text: str) -> list[str]:
    # Blank lines at the start or end of `before` are ignored
    return _strip_trailing(text.strip("\n").splitlines())


def _find_block(file_lines: list[str], block: list[str]) -> int | None:
    """Index of the first line where `block` appears as whole, consecutive lines."""
    n = len(block)
    for i in range(len(file_lines) - n + 1):
        if file_lines[i : i + n] == block:
            return i
    return None


def filter_fix_changes(
    changes: list[FixChange], files_read: Container[str], repo_root: Path
) -> list[FixChange]:
    """Keep a change only if the agent read its file and `before` is really in that file.

    Kept changes get start_line/end_line set to where `before` was found.
    """
    kept = []
    for change in changes:
        before = _block_lines(change.before)
        if not before or change.file_path not in files_read:
            continue
        try:
            text = safe_repo_path(repo_root, change.file_path).read_text(errors="replace")
        except (PathNotAllowed, OSError):
            continue
        index = _find_block(_strip_trailing(text.splitlines()), before)
        if index is None:
            continue
        change.start_line = index + 1
        change.end_line = index + len(before)
        kept.append(change)
    return kept