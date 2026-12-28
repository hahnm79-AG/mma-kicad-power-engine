"""Anti-zombie FreeRouting process runner for Windows and Linux."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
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
    timeout_s: float | None = None,
    max_passes: int = 10,
    java_exe: str = "java",
    extra_args: Sequence[str] = (),
    cwd: str | Path | None = None,
    *,
    hang_timeout_s: float | None = None,
    emit_heartbeat: bool = True,
) -> FreeRoutingResult:
    """Execute FreeRouting with streaming I/O, heartbeat, and guaranteed process-tree cleanup.

    No arbitrary wall-clock cutoff: ``hang_timeout_s`` (or legacy ``timeout_s`` if
    explicitly supplied) only triggers when FreeRouting produces zero stdout/stderr
    output AND zero changes to ``ses_path`` for that duration.
    """
    from mma_pcb_engine.safe_runner import run_command_safe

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

    effective_hang = hang_timeout_s if hang_timeout_s is not None else timeout_s
    try:
        res = run_command_safe(
            cmd,
            cwd=cwd,
            step_name=f"freerouting({dsn.name})",
            heartbeat_interval_s=10.0,
            hang_timeout_s=effective_hang,
            watch_paths=(ses,),
            emit_heartbeat=emit_heartbeat,
        )
    except OSError as exc:
        return FreeRoutingResult(
            returncode=-1,
            elapsed_s=0.0,
            timed_out=False,
            stdout="",
            stderr=f"Failed to launch FreeRouting: {exc}",
            ses_exists=ses.exists() and ses.stat().st_size > 0,
        )

    return FreeRoutingResult(
        returncode=res.returncode,
        elapsed_s=res.elapsed_s,
        timed_out=res.hung,
        stdout=res.stdout,
        stderr=res.stderr,
        ses_exists=ses.exists() and ses.stat().st_size > 0,
    )


def main_smoke_check() -> int:
    """Return 0 when module imports cleanly."""
    return 0 if sys.version_info >= (3, 10) else 1
