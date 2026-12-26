"""JSONL telemetry and self-improving profile recommender with IPC hard floors."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IPC_HARD_FLOOR = {
    "power_hv_clearance_mm": 0.50,
    "power_lv_clearance_mm": 0.25,
    "default_clearance_mm": 0.20,
    "min_signal_track_mm": 0.20,
    "min_power_track_mm": 0.25,
}


@dataclass(frozen=True)
class RunTelemetry:
    """Single PCB pipeline execution record."""

    board: str
    copper_oz: float
    passes: int
    timeout_s: int
    elapsed_s: float
    erc_errors: int
    erc_warnings: int
    drc_violations: int
    drc_unconnected: int
    gate_pass: bool
    tags: list[str]
    notes: str = ""
    ts_utc: str = ""


def record_run(memory_file: str | Path, record: RunTelemetry) -> dict[str, Any]:
    """Append a run telemetry JSONL line in UTF-8 without BOM."""
    path = Path(memory_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(record)
    payload["kind"] = "run_telemetry"
    if not payload["ts_utc"]:
        payload["ts_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return payload


def load_entries(memory_file: str | Path) -> list[dict[str, Any]]:
    """Load all valid JSONL entries from memory_file."""
    path = Path(memory_file)
    if not path.exists():
        return []
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        entries.append(json.loads(line))
    return entries


def suggest_profile_from_memory(
    memory_file: str | Path,
    copper_oz: float = 2.0,
) -> dict[str, Any]:
    """Suggest FreeRouting passes, timeout, and DSN flags from past PASS runs."""
    entries = load_entries(memory_file)
    matching = [
        e
        for e in entries
        if e.get("kind") == "run_telemetry"
        and e.get("gate_pass") is True
        and abs(float(e.get("copper_oz", 0.0)) - float(copper_oz)) < 0.25
    ]

    if matching:
        avg_passes = round(sum(int(e["passes"]) for e in matching) / len(matching))
        max_elapsed = max(float(e["elapsed_s"]) for e in matching)
        timeout_s = max(180, int(max_elapsed * 2.5))
    else:
        avg_passes = 10 if copper_oz >= 2.0 else 15
        timeout_s = 240 if copper_oz >= 2.0 else 180

    return {
        "copper_oz": copper_oz,
        "passes": max(5, avg_passes),
        "timeout_s": timeout_s,
        "protect_internal_planes": copper_oz >= 2.0,
        "use_netclass_pin_stubs": copper_oz >= 2.0,
        "ipc_hard_floor": dict(IPC_HARD_FLOOR),
        "samples_used": len(matching),
    }
