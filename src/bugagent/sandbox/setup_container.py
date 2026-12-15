# src/bugagent/sandbox/setup_container.py
import json
import subprocess
import uuid
from pathlib import Path

from bugagent.sandbox.models import RunResult
from bugagent.sandbox.services import _decode

# apt-get still needs root, so instead of a normal user we drop every
# capability and add back only the few that package managers need
SECURITY_FLAGS = [
    "--cap-drop", "ALL",
    "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--cap-add", "FOWNER",
    "--cap-add", "SETUID", "--cap-add", "SETGID",
    "--security-opt", "no-new-privileges",
]

# the container is a throwaway box, so pip's root warning and update notice are
# just noise in the agent's context
QUIET_PIP = {"PIP_ROOT_USER_ACTION": "ignore", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}


class SetupContainer:
    """A long-running container where the setup agent installs things step by step.

    - Network ON (installing needs it).
    - The repo is COPIED in, never mounted, and no env vars or secrets are passed.
    - Each successful install command is recorded; a failed one is rolled back
      to the last good snapshot (Repo2Run style).
    - At the end, our code (not the LLM) turns the recorded commands into a Dockerfile.
    """

    def __init__(self, workdir: Path, cpus: str = "2", memory: str = "4g", pids: int = 512):
        self.workdir = workdir.resolve()
        self.cpus = cpus
        self.memory = memory
        self.pids = pids
        self.id = uuid.uuid4().hex[:8]
        self.name = f"bugagent-setup-{self.id}"
        self.base_image: str | None = None
        self.history: list[str] = []  # successful install commands, in order
        self._snapshot: str | None = None
        self._repo_hashes: dict[str, str] = {}  # tracked file -> md5 right after the copy

    # ---------- tools for the agent ----------

    def start(self, base_image: str) -> RunResult:
        """(Re)start from a base image, e.g. python:3.8-slim. Clears history."""
        self.close()
        self.base_image = base_image
        self.history = []
        r = self._docker(["pull", base_image], timeout=600)
        if r.exit_code != 0:
            return r
        r = self._start_from(base_image)
        if r.exit_code != 0:
            return r
        # a copy, not a mount: the folder on the Mac stays untouched
        r = self._docker(["cp", f"{self.workdir}/.", f"{self.name}:/repo"], timeout=300)
        if r.exit_code == 0:
            self._repo_hashes = self._hash_repo()
            self._checkpoint()
        return r

    def inspect(self, command: str, timeout: int = 60) -> RunResult:
        """Look around (ls, cat, pip list). Not recorded, no snapshot."""
        return self._exec(command, timeout)

    def install(self, command: str, timeout: int = 600) -> RunResult:
        """A command that changes the environment. Kept if it works, rolled back if it fails."""
        r = self._exec(command, timeout)
        if r.exit_code == 0 and not r.timed_out:
            self.history.append(command)
            self._checkpoint()
        else:
            self._rollback()
        return r

    def check_ready(self, test_command: str = "python -m pytest --collect-only -q -p no:cacheprovider",
                    timeout: int = 300) -> RunResult:
        """Ready = tests can be imported and discovered (they don't have to pass)."""
        return self._exec(test_command, timeout)

    # ---------- for our code, not the agent ----------

    def to_dockerfile(self) -> str:
        lines = [f"FROM {self.base_image}"]
        lines += [f"ENV {k}={v}" for k, v in QUIET_PIP.items()]
        lines += ["WORKDIR /repo", "COPY . ."]
        # JSON form keeps quotes and newlines in commands safe
        lines += [f"RUN {json.dumps(['sh', '-c', c])}" for c in self.history]
        return "\n".join(lines) + "\n"

    def changed_repo_files(self) -> list[str]:
        """Repo files that were there at start and are now changed or deleted.
        New files (build output like *.egg-info, __pycache__) are fine."""
        now = self._hash_repo()
        return sorted(p for p, h in self._repo_hashes.items() if now.get(p) != h)

    def close(self) -> None:
        self._docker(["rm", "-f", self.name], timeout=60)
        if self._snapshot:
            self._docker(["rmi", "-f", self._snapshot], timeout=60)
            self._snapshot = None

    # ---------- internals ----------

    def _start_from(self, image: str) -> RunResult:
        self._docker(["rm", "-f", self.name], timeout=60)
        cmd = [
            "run", "-d", "--name", self.name, "--pull", "never",
            "--cpus", self.cpus, "--memory", self.memory, "--pids-limit", str(self.pids),
            *SECURITY_FLAGS,
            *[f for k, v in QUIET_PIP.items() for f in ("-e", f"{k}={v}")],
            "-w", "/repo",
            image, "sleep", "infinity",
        ]
        return self._docker(cmd, timeout=120)

    def _checkpoint(self) -> None:
        tag = f"bugagent/snap:{self.id}"
        if self._docker(["commit", self.name, tag], timeout=300).exit_code == 0:
            self._snapshot = tag

    def _rollback(self) -> None:
        if self._snapshot:
            self._start_from(self._snapshot)

    def _tracked_files(self) -> set[str] | None:
        """Files git tracks, as './path'. Only these count as the repo's own files;
        anything else (old build output like *.egg-info) may change freely."""
        r = subprocess.run(["git", "-C", str(self.workdir), "ls-files", "-z"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return None  # not a git repo: watch every file
        return {"./" + f for f in r.stdout.split("\0") if f}

    def _hash_repo(self) -> dict[str, str]:
        r = self._exec("cd /repo && find . -type f -not -path './.git/*' -print0 | xargs -0 md5sum", 300)
        tracked = self._tracked_files()
        hashes = {}
        for line in r.stdout.splitlines():
            h, _, path = line.partition("  ")
            if path and (tracked is None or path in tracked):
                hashes[path] = h
        return hashes

    def _exec(self, command: str, timeout: int) -> RunResult:
        # `timeout` inside the container kills the command; the outer one is a backup
        cmd = ["exec", self.name, "timeout", "-s", "KILL", str(timeout), "sh", "-c", command]
        r = self._docker(cmd, timeout=timeout + 30)
        if r.exit_code == 137:  # killed by `timeout` (or out of memory)
            r.timed_out = True
        return r

    @staticmethod
    def _docker(args: list[str], timeout: int) -> RunResult:
        try:
            p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
            return RunResult(p.returncode, p.stdout, p.stderr, timed_out=False)
        except subprocess.TimeoutExpired as e:
            return RunResult(-1, _decode(e.stdout), _decode(e.stderr), timed_out=True)
