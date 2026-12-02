"""Guardrail 4: remove keys and tokens from code before it reaches the LLM."""

import re

_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),           # Anthropic
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),               # OpenAI style
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),           # GitHub
    re.compile(r"AKIA[0-9A-Z]{16}"),                     # AWS access key id
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),        # Slack
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]

# key = "value" where the key name looks secret
_ASSIGNMENT = re.compile(
    r"""(?i)((?:api[_-]?key|secret|token|password|passwd)\w*\s*[:=]\s*)(['"])([^'"\s]{8,})\2"""
)

REDACTED = "[REDACTED]"


def strip_secrets(text: str) -> str:
    for p in _PATTERNS:
        text = p.sub(REDACTED, text)
    return _ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}{m.group(2)}", text)
