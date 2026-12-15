# src/bugagent/sandbox/fix_container.py
import shlex
import subprocess
import uuid

from bugagent.sandbox.models import RunResult
from bugagent.sandbox.services import IMAGE_PREFIX


class FixContainer:
    """A running container from the setup image, where the fix agent works.

    - NO network, all capabilities dropped, CPU/RAM/process limits.
    - The image already holds a copy of the repo at /repo, so nothing from
      the Mac is mounted. reset() throws all edits away.
    """

    def __init__(self, image: str, cpus: str = "2", memory: str = "4g", pids: int = 512):
        if not image.startswith(IMAGE_PREFIX + ":"):
            raise ValueError(f"Only images built by the setup step can run, got {image!r}")
        self.image = image
        self.cpus = cpus
        self.memory = memory
        self.pids = pids
        self.name = f"bugagent-fix-{uuid.uuid4().hex[:8]}"

    def start(self) -> RunResult:
        self._docker(["rm", "-f", self.name], timeout=60)
        return self._docker([
            "run", "-d", "--name", self.name, "--pull", "never",
            "--network", "none",
            "--cpus", self.cpus, "--memory", self.memory, "--pids-limit", str(self.pids),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "-w", "/repo",
            self.image, "sleep", "infinity",
        ], timeout=120)

    def reset(self) -> RunResult:
        """Back to the clean repo: a new container from the same image."""
        return self.start()

    def exec(self, command: str, timeout: int = 120) -> RunResult:
        # `timeout` inside the container kills the command; the outer one is a backup
        r = self._docker(["exec", self.name, "timeout", "-s", "KILL", str(timeout), "sh", "-c", command],
                         timeout=timeout + 30)
        if r.exit_code == 137:
            r.timed_out = True
        return r

    def read(self, path: str) -> str | None:
        r = self.exec(f"cat -- {shlex.quote(path)}", timeout=30)
        return r.stdout if r.exit_code == 0 else None

    def exists(self, path: str) -> bool:
        return self.exec(f"test -e {shlex.quote(path)}", timeout=30).exit_code == 0

    def write(self, path: str, content: str) -> RunResult:
        # content goes in through stdin, so quotes and newlines are safe
        return self._docker(
            ["exec", "-i", self.name, "sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1"', "sh", path],
            timeout=60, stdin=content,
        )

    def close(self) -> None:
        self._docker(["rm", "-f", self.name], timeout=60)

    @staticmethod
    def _docker(args: list[str], timeout: int, stdin: str | None = None) -> RunResult:
        try:
            p = subprocess.run(["docker", *args], input=stdin, capture_output=True,
                               encoding="utf-8", errors="replace", timeout=timeout)
            return RunResult(p.returncode, p.stdout, p.stderr, timed_out=False)
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            return RunResult(-1, out, err, timed_out=True)
