"""Cross-platform subprocess runner: no wall-clock cutoff, live heartbeat, anti-deadlock, anti-zombie.

Design principles:
1. No arbitrary wall-clock timeout: never kills a long-running CAD/EDA/SPICE/CAM process
   while it is actively producing output or updating watched files.
2. Non-blocking I/O draining: dedicated daemon threads continuously drain stdout and
   stderr pipes, eliminating Windows/Linux PIPE buffer deadlocks.
3. Live heartbeat telemetry: periodically emits elapsed time and output line count so
   long steps never freeze the console in silence.
4. Real hang detection + recursive process-tree cleanup: optionally detects true hangs
   (zero I/O and zero watched-file progress for ``hang_timeout_s``) and cleanly kills
   the entire child process tree on hang, error, or Ctrl+C.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SafeRunResult:
    """Result of a non-blocking, zombie-free subprocess execution."""

    returncode: int
    stdout: str
    stderr: str
    elapsed_s: float
    hung: bool = False
    command: tuple[str, ...] = ()


def kill_process_tree(pid: int) -> None:
    """Recursively terminate a process and all its children (Windows & POSIX)."""
    if pid <= 0:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=15.0,
            )
        except (OSError, subprocess.SubprocessError):
            return
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
            time.sleep(0.25)
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                return


def _snapshot_watch_paths(paths: Sequence[Path]) -> tuple[tuple[str, int, int], ...]:
    snap: list[tuple[str, int, int]] = []
    for p in paths:
        try:
            if p.exists():
                st = p.stat()
                snap.append((str(p), st.st_size, int(st.st_mtime_ns)))
            else:
                snap.append((str(p), -1, -1))
        except OSError:
            snap.append((str(p), -1, -1))
    return tuple(snap)


def run_command_safe(
    cmd: Sequence[str],
    *,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    step_name: str = "subprocess",
    heartbeat_interval_s: float = 10.0,
    hang_timeout_s: float | None = None,
    watch_paths: Sequence[str | Path] | None = None,
    on_heartbeat: Callable[[str, float, int], None] | None = None,
    emit_heartbeat: bool = False,
) -> SafeRunResult:
    """Run ``cmd`` with non-blocking I/O draining, heartbeat, and recursive cleanup.

    Parameters
    ----------
    cmd:
        Command and arguments.
    cwd:
        Working directory.
    env:
        Optional environment variables.
    step_name:
        Human-readable label for heartbeat messages.
    heartbeat_interval_s:
        Interval between heartbeat callbacks/logs while process is running.
    hang_timeout_s:
        Optional inactivity threshold (seconds with zero stdout/stderr bytes AND zero
        changes in ``watch_paths``) before declaring a real hang. ``None`` disables
        inactivity cutoff (no wall-clock cutoff).
    watch_paths:
        Optional files/directories whose size/mtime changes count as live progress.
    on_heartbeat:
        Optional callback ``(step_name, elapsed_s, lines_seen)``.
    emit_heartbeat:
        If True and ``on_heartbeat`` is None, prints heartbeat lines to ``sys.stderr``.
    """
    cmd_list = [str(c) for c in cmd]
    watched = [Path(p) for p in (watch_paths or ())]

    popen_kwargs: dict[str, object] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if cwd is not None:
        popen_kwargs["cwd"] = str(cwd)
    if env is not None:
        popen_kwargs["env"] = env
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    t0 = time.monotonic()
    last_activity = t0
    last_heartbeat = t0
    lines_seen = 0
    lock = threading.Lock()
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _drain(stream: object, target: list[str]) -> None:
        nonlocal last_activity, lines_seen
        if stream is None:
            return
        try:
            for line in iter(stream.readline, ""):  # type: ignore[attr-defined]
                with lock:
                    target.append(line)
                    last_activity = time.monotonic()
                    lines_seen += 1
        except (OSError, ValueError):
            return
        finally:
            with contextlib.suppress(OSError, ValueError):
                stream.close()  # type: ignore[attr-defined]

    proc: subprocess.Popen[str] | None = None
    hung = False
    try:
        proc = subprocess.Popen(cmd_list, **popen_kwargs)  # type: ignore[arg-type]
        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        t_out.start()
        t_err.start()

        prev_watch = _snapshot_watch_paths(watched) if watched else ()

        while proc.poll() is None:
            now = time.monotonic()
            if watched:
                cur_watch = _snapshot_watch_paths(watched)
                if cur_watch != prev_watch:
                    prev_watch = cur_watch
                    with lock:
                        last_activity = now

            if heartbeat_interval_s > 0 and (now - last_heartbeat) >= heartbeat_interval_s:
                last_heartbeat = now
                elapsed = now - t0
                with lock:
                    cur_lines = lines_seen
                if on_heartbeat is not None:
                    on_heartbeat(step_name, elapsed, cur_lines)
                elif emit_heartbeat:
                    print(
                        f"[HEARTBEAT] {step_name} | elapsed={elapsed:.1f}s | lines={cur_lines}",
                        file=sys.stderr,
                        flush=True,
                    )

            if hang_timeout_s is not None:
                with lock:
                    idle_s = now - last_activity
                if idle_s >= hang_timeout_s:
                    hung = True
                    kill_process_tree(proc.pid)
                    break

            time.sleep(0.05)

        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        returncode = proc.returncode if proc.returncode is not None else (-9 if hung else -1)
    except KeyboardInterrupt:
        if proc is not None and proc.poll() is None:
            kill_process_tree(proc.pid)
        raise
    finally:
        if proc is not None and proc.poll() is None:
            kill_process_tree(proc.pid)
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                proc.wait(timeout=3.0)

    elapsed_s = round(time.monotonic() - t0, 3)
    return SafeRunResult(
        returncode=returncode,
        stdout="".join(stdout_chunks),
        stderr="".join(stderr_chunks),
        elapsed_s=elapsed_s,
        hung=hung,
        command=tuple(cmd_list),
    )
