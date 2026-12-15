# src/bugagent/sandbox/services.py
import hashlib
import subprocess
import uuid
from pathlib import Path

from bugagent.sandbox.models import RunResult
from bugagent.sandbox.python_version import detect_python

DEP_FILES = (
    "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
    "requirements-dev.txt", "requirements-test.txt", "test-requirements.txt",
)

SETUP_SCRIPT = """
set -e
uv venv --python "$PY" /env/venv
for f in requirements.txt requirements-dev.txt requirements-test.txt test-requirements.txt; do
  if [ -f "$f" ]; then uv pip install -r "$f"; fi
done
if [ -f pyproject.toml ] || [ -f setup.py ]; then uv pip install -e .; fi
uv pip install pytest pytest-mock
"""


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
        """Fail early if the base image is not built yet."""
        r = subprocess.run(["docker", "image", "inspect", self.image], capture_output=True)
        if r.returncode != 0:
            raise RuntimeError(
                f"Image {self.image} not found. Build it: "
                f"docker build -f docker/python.Dockerfile -t {self.image} docker/"
            )

    def prepare_env(self, workdir: Path, extra_install: str = "",
                    python: str | None = None, timeout: int = 900) -> str:
        """Install Python + repo deps once into a Docker volume (network ON). Returns volume name."""
        python = python or detect_python(workdir)  # recipe value wins, else read from repo
        volume = f"bugagent-venv-{self._deps_hash(workdir, extra_install + python)}"
        if self._volume_exists(volume):
            return volume

        subprocess.run(["docker", "volume", "create", volume], check=True, capture_output=True)

        # NEW: only install package versions that existed on the commit date
        cutoff = self._commit_date(workdir)
        script = f"PY={python}\n"
        if cutoff:
            script += f"export UV_EXCLUDE_NEWER={cutoff}\n"
        script += SETUP_SCRIPT + "\n" + extra_install

        r = self._docker_run(workdir, script, timeout, network=True, volume=volume)
        if r.exit_code != 0:
            # don't keep a half-installed venv
            subprocess.run(["docker", "volume", "rm", "-f", volume], capture_output=True)
            raise RuntimeError(f"Env setup failed:\n{r.stderr[-3000:]}")
        return volume

    def run(self, workdir: Path, command: str, volume: str, timeout: int = 120) -> RunResult:
        """Run a command with the repo's venv: no network, limited CPU/RAM, with timeout."""
        return self._docker_run(workdir, command, timeout, network=False, volume=volume)

    def _docker_run(self, workdir: Path, command: str, timeout: int,
                    network: bool, volume: str | None = None) -> RunResult:
        name = f"bugagent-{uuid.uuid4().hex[:8]}"
        cmd = [
            "docker", "run", "--rm", "--name", name,
            "--pull", "never",
            "--cpus", self.cpus,
            "--memory", self.memory,
            "--pids-limit", str(self.pids),
            "-v", f"{workdir.resolve()}:/repo",
            "-w", "/repo",
        ]
        if not network:
            cmd += ["--network", "none"]
        if volume:
            # /env holds both the downloaded Python and the venv,
            # so both are there when the network is off
            cmd += [
                "-v", f"{volume}:/env",
                "-e", "VIRTUAL_ENV=/env/venv",
                "-e", "UV_PYTHON_INSTALL_DIR=/env/python",
                "-e", "PATH=/env/venv/bin:/usr/local/bin:/usr/bin:/bin",
            ]
        cmd += [self.image, "sh", "-c", command]

        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return RunResult(p.returncode, p.stdout, p.stderr, timed_out=False)
        except subprocess.TimeoutExpired as e:
            # timeout only stops the docker client, so kill the container too
            subprocess.run(["docker", "kill", name], capture_output=True)
            return RunResult(-1, _decode(e.stdout), _decode(e.stderr), timed_out=True)

    def _deps_hash(self, workdir: Path, extra: str) -> str:
        h = hashlib.sha256((self.image + extra).encode())
        for f in DEP_FILES:
            p = workdir / f
            if p.exists():
                h.update(f.encode())
                h.update(p.read_bytes())
        return h.hexdigest()[:12]

    @staticmethod
    def _volume_exists(volume: str) -> bool:
        r = subprocess.run(["docker", "volume", "inspect", volume], capture_output=True)
        return r.returncode == 0
    
    @staticmethod
    def _commit_date(workdir: Path) -> str | None:
        r = subprocess.run(["git", "-C", str(workdir), "log", "-1", "--format=%cI"],
                           capture_output=True, text=True)
        return r.stdout.strip() or None