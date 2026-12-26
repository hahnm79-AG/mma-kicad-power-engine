"""Tests for anti-zombie FreeRouting runner."""

import sys
from pathlib import Path
from unittest.mock import patch

from mma_pcb_engine.freerouting_safe import (
    build_freerouting_command,
    run_freerouting_safe,
    terminate_process_tree,
)


def test_build_freerouting_command() -> None:
    cmd = build_freerouting_command(
        Path("freerouting.jar"),
        Path("board.dsn"),
        Path("board.ses"),
        max_passes=7,
    )
    assert "-Djava.awt.headless=true" in cmd
    assert "-mp" in cmd and "7" in cmd


def test_terminate_process_tree_windows_calls_taskkill() -> None:
    with patch("mma_pcb_engine.freerouting_safe.subprocess.run") as mock_run:
        terminate_process_tree(12345, is_windows=True)
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args == ["taskkill", "/F", "/T", "/PID", "12345"]


def test_run_freerouting_safe_handles_timeout_cleanly(tmp_path: Path) -> None:
    # Use Python itself as a dummy sleeping process to verify timeout + cleanup
    jar = tmp_path / "dummy.jar"
    dsn = tmp_path / "dummy.dsn"
    ses = tmp_path / "dummy.ses"
    jar.write_text("", encoding="utf-8")
    dsn.write_text("", encoding="utf-8")

    with patch("mma_pcb_engine.freerouting_safe.build_freerouting_command") as mock_cmd:
        mock_cmd.return_value = [sys.executable, "-c", "import time; time.sleep(10)"]
        res = run_freerouting_safe(jar, dsn, ses, timeout_s=0.3)

    assert res.timed_out is True
    assert res.returncode == -9
    assert res.ses_exists is False
