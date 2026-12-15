# src/bugagent/sandbox/services.py
import re
import subprocess
import uuid
from pathlib import Path

from bugagent.sandbox.models import RunResult

IMAGE_PREFIX = "bugagent/env"
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


def _decode(out) -> str:
    # TimeoutExpired always gives bytes, even with text=True
    if out is None:
        return ""
    return out.decode(errors="ignore") if isinstance(out, bytes) else out


class Sandbox:
    def __init__(self, cpus: str = "1", memory: str = "2g", pids: int = 256):
        self.cpus = cpus
        self.memory = memory
        self.pids = pids

    def build_image(self, workdir: Path, dockerfile: str, tag: str,
                    timeout: int = 900) -> tuple[str, RunResult]:
        """Build an image from a Dockerfile written by the agent. Network ON, to install deps.
        Build context is the repo, so the Dockerfile can COPY its files."""
        if not TAG_RE.match(tag):
            raise ValueError(f"Bad tag {tag!r}: use lowercase letters, digits, . _ -")
        image = f"{IMAGE_PREFIX}:{tag}"
        cmd = ["docker", "build", "--progress=plain", "-f", "-", "-t", image, str(workdir.resolve())]
        return image, self._exec(cmd, timeout, stdin=dockerfile)

    def run(self, image: str, workdir: Path, command: str, timeout: int = 120) -> RunResult:
        """Run a command in an agent-built image: no network, limited CPU/RAM/processes, timeout.
        The repo is mounted at /repo, so each run sees the current code."""
        if not image.startswith(IMAGE_PREFIX + ":"):
            raise ValueError(f"Only images built by build_image can run, got {image!r}")
        name = f"bugagent-{uuid.uuid4().hex[:8]}"
        cmd = [
            "docker", "run", "--rm", "--name", name,
            "--pull", "never",
            "--network", "none",
            "--cpus", self.cpus,
            "--memory", self.memory,
            "--pids-limit", str(self.pids),
            "-v", f"{workdir.resolve()}:/repo",
            "-w", "/repo",
            image, "sh", "-c", command,
        ]
        return self._exec(cmd, timeout, kill_name=name)

    @staticmethod
    def _exec(cmd: list[str], timeout: int, stdin: str | None = None,
              kill_name: str | None = None) -> RunResult:
        try:
            p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
            return RunResult(p.returncode, p.stdout, p.stderr, timed_out=False)
        except subprocess.TimeoutExpired as e:
            # timeout only stops the docker client, so kill the container too
            if kill_name:
                subprocess.run(["docker", "kill", kill_name], capture_output=True)
            return RunResult(-1, _decode(e.stdout), _decode(e.stderr), timed_out=True)
