"""Anti-zombie FreeRouting process runner for Windows and Linux."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FreeRoutingResult:
    """Outcome of a single FreeRouting execution."""

    returncode: int
    elapsed_s: float
    timed_out: bool
    stdout: str
    stderr: str
    ses_exists: bool


def terminate_process_tree(pid: int, is_windows: bool | None = None) -> None:
    """Forcefully terminate a process and all its children without leaving zombies."""
    if pid <= 0:
        return
    use_windows = (os.name == "nt") if is_windows is None else is_windows
    if use_windows:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def build_freerouting_command(
    jar_path: Path,
    dsn_path: Path,
    ses_path: Path,
    max_passes: int = 10,
    java_exe: str = "java",
    extra_args: Sequence[str] = (),
) -> list[str]:
    """Build deterministic headless FreeRouting command line."""
    return [
        java_exe,
        "-Djava.awt.headless=true",
        "-jar",
        str(jar_path),
        "-de",
        str(dsn_path),
        "-do",
        str(ses_path),
        "-mp",
        str(max_passes),
        *extra_args,
    ]


def run_freerouting_safe(
    jar_path: str | Path,
    dsn_path: str | Path,
    ses_path: str | Path,
    timeout_s: float = 240.0,
    max_passes: int = 10,
    java_exe: str = "java",
    extra_args: Sequence[str] = (),
    cwd: str | Path | None = None,
) -> FreeRoutingResult:
    """Execute FreeRouting with guaranteed process-tree cleanup on timeout or error."""
    jar = Path(jar_path)
    dsn = Path(dsn_path)
    ses = Path(ses_path)
    cmd = build_freerouting_command(
        jar_path=jar,
        dsn_path=dsn,
        ses_path=ses,
        max_passes=max_passes,
        java_exe=java_exe,
        extra_args=extra_args,
    )

    popen_kwargs: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "cwd": str(cwd) if cwd else None,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    t0 = time.monotonic()
    proc: subprocess.Popen[str] | None = None
    timed_out = False
    stdout = ""
    stderr = ""
    returncode = -1

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
            returncode = proc.returncode if proc.returncode is not None else -1
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate_process_tree(proc.pid)
            try:
                stdout, stderr = proc.communicate(timeout=5.0)
            except subprocess.TimeoutExpired:
                stdout, stderr = "", "Timed out while collecting output after kill."
            returncode = -9
    except OSError as exc:
        stderr = f"Failed to launch FreeRouting: {exc}"
        returncode = -1
    finally:
        if proc is not None and proc.poll() is None:
            terminate_process_tree(proc.pid)
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                pass

    elapsed_s = round(time.monotonic() - t0, 3)
    return FreeRoutingResult(
        returncode=returncode,
        elapsed_s=elapsed_s,
        timed_out=timed_out,
        stdout=stdout,
        stderr=stderr,
        ses_exists=ses.exists() and ses.stat().st_size > 0,
    )


def main_smoke_check() -> int:
    """Return 0 when module imports cleanly."""
    return 0 if sys.version_info >= (3, 10) else 1
