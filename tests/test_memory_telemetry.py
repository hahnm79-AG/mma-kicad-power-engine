"""Tests for JSONL telemetry and profile recommendation."""

from pathlib import Path

from mma_pcb_engine.memory_telemetry import (
    IPC_HARD_FLOOR,
    RunTelemetry,
    load_entries,
    record_run,
    suggest_profile_from_memory,
)


def test_record_and_suggest_profile(tmp_path: Path) -> None:
    mem = tmp_path / "lessons.jsonl"
    record_run(
        mem,
        RunTelemetry(
            board="demo_power_4l_2oz",
            copper_oz=2.0,
            passes=8,
            timeout_s=240,
            elapsed_s=77.0,
            erc_errors=0,
            erc_warnings=0,
            drc_violations=0,
            drc_unconnected=0,
            gate_pass=True,
            tags=["2oz", "4L"],
        ),
    )
    entries = load_entries(mem)
    assert len(entries) == 1
    assert entries[0]["gate_pass"] is True

    profile = suggest_profile_from_memory(mem, copper_oz=2.0)
    assert profile["passes"] == 8
    assert profile["protect_internal_planes"] is True
    assert profile["use_netclass_pin_stubs"] is True
    assert profile["ipc_hard_floor"] == IPC_HARD_FLOOR
    assert profile["samples_used"] == 1
