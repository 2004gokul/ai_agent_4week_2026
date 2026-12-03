"""Isolated Python execution sandbox (Docker --network none or scrubbed subprocess isolation)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SandboxResult:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str
    mode: str


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=3)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def run_sandboxed_python(
    code: str,
    workspace_dir: Path,
    *,
    timeout_seconds: int = 10,
    prefer_docker: bool = True,
    require_container: bool = False,
) -> SandboxResult:
    """Execute Python code isolated from host $HOME and internet (--network none)."""
    ws = workspace_dir.resolve()
    ws.mkdir(parents=True, exist_ok=True)

    if prefer_docker and _docker_available():
        cmd = [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=64",
            "--user=65534:65534",
            "--memory",
            "256m",
            "--cpus",
            "0.5",
            "-v",
            f"{ws}:/workspace:ro",
            "-w",
            "/workspace",
            "python:3.13-slim",
            "python",
            "-c",
            code,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
        return SandboxResult(
            ok=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            mode="docker",
        )

    if require_container:
        return SandboxResult(False, 126, "", "Docker isolation unavailable; code execution refused.", "unavailable")

    # Strict local subprocess isolation fallback: scrubbed env, blocked sockets, locked workspace
    with tempfile.TemporaryDirectory() as sandbox_home:
        preamble = f"""
import os, socket, builtins
_ALLOWED_ROOT = {str(ws)!r}
_SANDBOX_HOME = {sandbox_home!r}
def _deny_net(*a, **kw):
    raise PermissionError("Sandbox network access disabled (--network none)")
socket.socket = _deny_net
socket.create_connection = _deny_net
_orig_open = builtins.open
def _guarded_open(file, *args, **kwargs):
    if isinstance(file, (str, bytes, os.PathLike)):
        p = os.path.abspath(os.fspath(file))
        if not (p.startswith(_ALLOWED_ROOT) or p.startswith(_SANDBOX_HOME) or p.startswith(os.path.abspath(os.path.dirname(os.__file__)))):
            raise PermissionError(f"Sandbox path denied outside workspace: {{p}}")
    return _orig_open(file, *args, **kwargs)
builtins.open = _guarded_open
"""
        full_code = preamble + "\n" + code
        clean_env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "HOME": sandbox_home,
            "USERPROFILE": sandbox_home,
            "PYTHONPATH": "",
        }
        proc = subprocess.run(
            [sys.executable, "-I", "-c", full_code],
            cwd=str(ws),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        return SandboxResult(
            ok=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            mode="isolated_subprocess",
        )
