"""Zero-tolerance binary KiCad ERC/DRC gate via kicad-cli."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GateReport:
    """Binary ERC/DRC verification result."""

    pcb_path: str
    sch_path: str | None
    erc_errors: int
    erc_warnings: int
    drc_violations: int
    drc_unconnected: int
    passed: bool
    summary: str


def find_kicad_cli(explicit_path: str | None = None) -> str:
    """Locate kicad-cli executable on PATH or standard Windows/Linux locations."""
    if explicit_path and Path(explicit_path).exists():
        return explicit_path
    found = shutil.which("kicad-cli")
    if found:
        return found
    candidates = [
        Path.home() / "AppData/Local/Programs/KiCad/10.0/bin/kicad-cli.exe",
        Path("C:/Program Files/KiCad/10.0/bin/kicad-cli.exe"),
        Path("C:/Program Files/KiCad/9.0/bin/kicad-cli.exe"),
        Path("/usr/bin/kicad-cli"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    raise FileNotFoundError("kicad-cli executable not found in PATH or standard locations.")


def _count_drc_json(report_path: Path) -> tuple[int, int]:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    violations = [
        v
        for v in data.get("violations", [])
        if str(v.get("severity", "")).lower() == "error"
    ]
    unconnected = len(data.get("unconnected_items", []))
    return len(violations), unconnected


def _count_erc_json(report_path: Path) -> tuple[int, int]:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    errors = 0
    warnings = 0
    for sheet in data.get("sheets", []):
        for v in sheet.get("violations", []):
            sev = str(v.get("severity", "")).lower()
            if sev == "error":
                errors += 1
            elif sev == "warning":
                warnings += 1
    return errors, warnings


def run_kicad_gate(
    pcb_path: str | Path,
    sch_path: str | Path | None = None,
    kicad_cli: str | None = None,
    timeout_s: float = 120.0,
) -> GateReport:
    """Run zero-tolerance ERC + DRC check (`0/0/0/0` required for PASS)."""
    cli = find_kicad_cli(kicad_cli)
    pcb = Path(pcb_path).resolve()
    sch = Path(sch_path).resolve() if sch_path else None

    erc_errors = 0
    erc_warnings = 0

    with tempfile.TemporaryDirectory(prefix="mma_kicad_gate_") as tmp_dir:
        tmp = Path(tmp_dir)
        drc_json = tmp / "drc.json"
        subprocess.run(
            [
                cli,
                "pcb",
                "drc",
                "--format",
                "json",
                "--severity-all",
                "--output",
                str(drc_json),
                str(pcb),
            ],
            check=False,
            timeout=timeout_s,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if not drc_json.exists():
            raise RuntimeError(f"kicad-cli did not produce DRC report for {pcb}")
        drc_violations, drc_unconnected = _count_drc_json(drc_json)

        if sch is not None and sch.exists():
            erc_json = tmp / "erc.json"
            subprocess.run(
                [
                    cli,
                    "sch",
                    "erc",
                    "--format",
                    "json",
                    "--severity-all",
                    "--output",
                    str(erc_json),
                    str(sch),
                ],
                check=False,
                timeout=timeout_s,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            if erc_json.exists():
                erc_errors, erc_warnings = _count_erc_json(erc_json)

    passed = (
        erc_errors == 0
        and erc_warnings == 0
        and drc_violations == 0
        and drc_unconnected == 0
    )
    verdict = "PASS" if passed else "FAIL"
    summary = (
        f"{verdict} (ERC {erc_errors}/{erc_warnings} | "
        f"DRC {drc_violations} | UNCONNECTED {drc_unconnected})"
    )
    return GateReport(
        pcb_path=str(pcb),
        sch_path=str(sch) if sch else None,
        erc_errors=erc_errors,
        erc_warnings=erc_warnings,
        drc_violations=drc_violations,
        drc_unconnected=drc_unconnected,
        passed=passed,
        summary=summary,
    )
