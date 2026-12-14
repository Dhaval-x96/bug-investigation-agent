# src/bugagent/sandbox/services.py
import subprocess
import uuid
from pathlib import Path

from bugagent.sandbox.models import RunResult


def _decode(out) -> str:
    # TimeoutExpired always gives bytes, even with text=True
    if out is None:
        return ""
    return out.decode(errors="ignore") if isinstance(out, bytes) else out


class Sandbox:
    def __init__(self, image: str, cpus: str = "1", memory: str = "2g", pids: int = 256):
        self.image = image
        self.cpus = cpus
        self.memory = memory
        self.pids = pids
    
    def ensure_image(self) -> None:
        subprocess.run(["docker", "pull", self.image], check=True, capture_output=True)

    def run(self, workdir: Path, command: str, timeout: int = 120) -> RunResult:
        """Run a command inside Docker: no network, limited CPU/RAM, with timeout."""
        name = f"bugagent-{uuid.uuid4().hex[:8]}"
        cmd = [
            "docker", "run", "--rm", "--name", name,
            "--network", "none",
            "--pull", "never",
            "--cpus", self.cpus,
            "--memory", self.memory,
            "--pids-limit", str(self.pids),
            "-v", f"{workdir.resolve()}:/repo",
            "-w", "/repo",
            self.image, "sh", "-c", command,
        ]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return RunResult(p.returncode, p.stdout, p.stderr, timed_out=False)
        except subprocess.TimeoutExpired as e:
            # timeout only stops the docker client, so kill the container too
            subprocess.run(["docker", "kill", name], capture_output=True)
            return RunResult(-1, _decode(e.stdout), _decode(e.stderr), timed_out=True)