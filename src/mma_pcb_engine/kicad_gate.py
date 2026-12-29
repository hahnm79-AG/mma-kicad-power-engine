"""Fail-closed KiCad ERC/DRC/Parity gate via kicad-cli."""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.lvs_checker import lvs_report_to_dict, run_skidl_lvs


@dataclass(frozen=True)
class GateReport:
    """Fail-closed ERC/DRC/Parity verification result."""

    pcb_path: str
    sch_path: str | None
    erc_errors: int
    erc_warnings: int
    drc_violations: int
    drc_unconnected: int
    passed: bool
    summary: str
    exit_code: ExitCode = ExitCode.PASS
    drc_warnings: int = 0
    drc_exclusions: int = 0
    erc_exclusions: int = 0
    missing_schematic: bool = False
    drc_json_path: str | None = None
    erc_json_path: str | None = None
    error_detail: str | None = None
    net_path: str | None = None
    lvs_mode: bool = False
    lvs_mismatches: int = 0


def find_kicad_cli(explicit_path: str | None = None) -> str:
    """Locate kicad-cli executable on PATH or standard Windows/Linux locations."""
    if explicit_path and Path(explicit_path).exists():
        return explicit_path
    found = shutil.which("kicad-cli")
    if found:
        return found

    candidates: list[Path] = []
    for root in (
        Path("C:/Program Files/KiCad"),
        Path.home() / "AppData/Local/Programs/KiCad",
    ):
        if root.is_dir():
            candidates.extend(sorted(root.glob("*/bin/kicad-cli.exe"), reverse=True))

    candidates.extend(
        [
            Path.home() / "AppData/Local/Programs/KiCad/10.0/bin/kicad-cli.exe",
            Path("C:/Program Files/KiCad/10.0/bin/kicad-cli.exe"),
            Path("C:/Program Files/KiCad/9.0/bin/kicad-cli.exe"),
            Path("C:/Program Files/KiCad/8.0/bin/kicad-cli.exe"),
            Path("/usr/bin/kicad-cli"),
        ]
    )
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    raise FileNotFoundError("kicad-cli executable not found in PATH or standard locations.")


def parse_drc_json(data: dict[str, Any]) -> tuple[int, int, int, int]:
    """Return (errors, warnings, unconnected, exclusions) from KiCad DRC JSON."""
    errors = 0
    warnings = 0
    for item in data.get("violations", []):
        sev = str(item.get("severity", "")).lower()
        if sev == "error":
            errors += 1
        elif sev == "warning":
            warnings += 1
    for item in data.get("schematic_parity", []):
        sev = str(item.get("severity", "error")).lower()
        if sev == "warning":
            warnings += 1
        else:
            errors += 1
    unconnected = len(data.get("unconnected_items", []))
    exclusions = len(data.get("exclusions", []))
    return errors, warnings, unconnected, exclusions


def parse_erc_json(data: dict[str, Any]) -> tuple[int, int, int]:
    """Return (errors, warnings, exclusions) from KiCad ERC JSON."""
    errors = 0
    warnings = 0
    exclusions = 0
    for sheet in data.get("sheets", []):
        for item in sheet.get("violations", []):
            if item.get("excluded", False):
                exclusions += 1
                continue
            sev = str(item.get("severity", "")).lower()
            if sev == "error":
                errors += 1
            elif sev == "warning":
                warnings += 1
    exclusions += len(data.get("exclusions", []))
    return errors, warnings, exclusions


def _resolve_schematic(pcb: Path, sch_path: str | Path | None) -> Path | None:
    if sch_path is not None:
        return Path(sch_path).resolve()
    candidate = pcb.with_suffix(".kicad_sch")
    if candidate.exists():
        return candidate.resolve()
    return None


def _resolve_netlist(pcb: Path, net_path: str | Path | None) -> Path | None:
    if net_path is not None:
        p = Path(net_path).resolve()
        return p if p.exists() else None
    candidate = pcb.with_suffix(".net")
    if candidate.exists():
        return candidate.resolve()
    nets = sorted(pcb.parent.glob("*.net"))
    if nets:
        return nets[0].resolve()
    return None


def evaluate_gate_counts(
    *,
    pcb_path: str,
    sch_path: str | None,
    erc_errors: int,
    erc_warnings: int,
    erc_exclusions: int,
    drc_errors: int,
    drc_warnings: int,
    drc_unconnected: int,
    drc_exclusions: int,
    stage: str = "evt",
    allow_warnings: bool | None = None,
    allow_exclusions: bool = False,
    drc_json_path: str | None = None,
    erc_json_path: str | None = None,
) -> GateReport:
    """Evaluate ERC/DRC counts against stage policy (fail-closed in evt/dvt/pvt)."""
    stage_norm = stage.strip().lower()
    if allow_warnings is None:
        allow_warnings = stage_norm == "proto"

    erc_failed = (
        erc_errors > 0
        or (not allow_warnings and erc_warnings > 0)
        or (not allow_exclusions and erc_exclusions > 0)
    )
    drc_failed = (
        drc_errors > 0
        or drc_unconnected > 0
        or (not allow_warnings and drc_warnings > 0)
        or (not allow_exclusions and drc_exclusions > 0)
    )

    if erc_failed:
        exit_code = ExitCode.FAIL_ERC_OR_MISSING_SCH
        passed = False
    elif drc_failed:
        exit_code = ExitCode.FAIL_DRC_OR_PARITY
        passed = False
    else:
        exit_code = ExitCode.PASS
        passed = True

    verdict = "PASS" if passed else "FAIL"
    summary = (
        f"{verdict} [stage={stage_norm}] "
        f"(ERC err={erc_errors} warn={erc_warnings} excl={erc_exclusions} | "
        f"DRC err={drc_errors} warn={drc_warnings} unconn={drc_unconnected} excl={drc_exclusions})"
    )
    return GateReport(
        pcb_path=pcb_path,
        sch_path=sch_path,
        erc_errors=erc_errors,
        erc_warnings=erc_warnings,
        erc_exclusions=erc_exclusions,
        drc_violations=drc_errors,
        drc_warnings=drc_warnings,
        drc_unconnected=drc_unconnected,
        drc_exclusions=drc_exclusions,
        passed=passed,
        summary=summary,
        exit_code=exit_code,
        missing_schematic=False,
        drc_json_path=drc_json_path,
        erc_json_path=erc_json_path,
    )


def run_kicad_gate(
    pcb_path: str | Path,
    sch_path: str | Path | None = None,
    kicad_cli: str | None = None,
    timeout_s: float | None = None,
    stage: str = "evt",
    allow_warnings: bool | None = None,
    allow_exclusions: bool = False,
    evidence_dir: str | Path | None = None,
    net_path: str | Path | None = None,
) -> GateReport:
    """Run fail-closed ERC + DRC + schematic-parity (or SKiDL .net LVS + DRC) via kicad-cli."""
    pcb = Path(pcb_path).resolve()
    sch = _resolve_schematic(pcb, sch_path)
    net = _resolve_netlist(pcb, net_path) if (sch is None or not sch.exists()) else None

    if (sch is None or not sch.exists()) and net is None:
        detail = f"Required schematic (.kicad_sch) or SKiDL netlist (.net) not found for PCB: {pcb}"
        return GateReport(
            pcb_path=str(pcb),
            sch_path=str(sch) if sch else None,
            erc_errors=1,
            erc_warnings=0,
            drc_violations=0,
            drc_unconnected=0,
            passed=False,
            summary=f"FAIL [stage={stage.lower()}] ({detail})",
            exit_code=ExitCode.FAIL_ERC_OR_MISSING_SCH,
            missing_schematic=True,
            error_detail=detail,
        )

    # SKiDL / Code-first fail-closed LVS + DRC mode (when .kicad_sch is absent but .net exists)
    if (sch is None or not sch.exists()) and net is not None:
        lvs_rep = run_skidl_lvs(net, pcb)
        if evidence_dir is not None:
            out_root = Path(evidence_dir).resolve()
            out_root.mkdir(parents=True, exist_ok=True)
            (out_root / "lvs.json").write_text(
                json.dumps(lvs_report_to_dict(lvs_rep), indent=2) + "\n",
                encoding="utf-8",
            )
        # NOTE: a failing LVS must NOT short-circuit the DRC.
        #
        # This branch used to `return` here with `drc_unconnected=0` and
        # `drc_warnings` left at its default of 0, *without ever running
        # kicad-cli*. Those zeros were placeholders, not measurements, yet they
        # were reported exactly like measured values. On the Combine_RetroFit
        # PMU boards that masked a real 22 and 35 unconnected items (plus 36
        # and 19 warnings) behind an apparent "DRC 0/0/0/0", which in turn made
        # a stale FROZEN record look valid.
        #
        # Fail-closed means reporting *more* truth, not less: the LVS verdict
        # is remembered and still fails the gate below, but the DRC now always
        # runs so its counts are real.
        lvs_failed = not lvs_rep.passed

        try:
            cli = find_kicad_cli(kicad_cli)
        except FileNotFoundError as exc:
            return GateReport(
                pcb_path=str(pcb),
                sch_path=None,
                net_path=str(net),
                lvs_mode=True,
                erc_errors=0,
                erc_warnings=0,
                drc_violations=0,
                drc_unconnected=0,
                passed=False,
                summary=f"FAIL ({exc})",
                exit_code=ExitCode.ERR_ENV_OR_TOOL_MISSING,
                error_detail=str(exc),
            )

        with tempfile.TemporaryDirectory(prefix="mma_kicad_lvs_gate_") as tmp_dir:
            out_root = Path(evidence_dir).resolve() if evidence_dir is not None else Path(tmp_dir)
            out_root.mkdir(parents=True, exist_ok=True)
            drc_json = out_root / "drc.json"
            from mma_pcb_engine.safe_runner import run_command_safe

            drc_proc = run_command_safe(
                [
                    cli,
                    "pcb",
                    "drc",
                    "--format",
                    "json",
                    "--severity-all",
                    "--refill-zones",
                    "--output",
                    str(drc_json),
                    str(pcb),
                ],
                step_name=f"kicad-cli drc ({pcb.name})",
                hang_timeout_s=timeout_s,
                watch_paths=(drc_json,),
            )
            if drc_proc.returncode != 0 or not drc_json.exists():
                detail = (
                    f"kicad-cli pcb drc failed (rc={drc_proc.returncode}): "
                    f"{(drc_proc.stderr or drc_proc.stdout).strip()}"
                )
                return GateReport(
                    pcb_path=str(pcb),
                    sch_path=None,
                    net_path=str(net),
                    lvs_mode=True,
                    erc_errors=0,
                    erc_warnings=0,
                    drc_violations=1,
                    drc_unconnected=0,
                    passed=False,
                    summary=f"FAIL ({detail})",
                    exit_code=ExitCode.FAIL_DRC_OR_PARITY,
                    drc_json_path=str(drc_json) if evidence_dir and drc_json.exists() else None,
                    error_detail=detail,
                )

            drc_data = json.loads(drc_json.read_text(encoding="utf-8"))
            drc_errors, drc_warnings, drc_unconnected, drc_exclusions = parse_drc_json(drc_data)
            base_rep = evaluate_gate_counts(
                pcb_path=str(pcb),
                sch_path=None,
                erc_errors=0,
                erc_warnings=0,
                erc_exclusions=0,
                drc_errors=drc_errors,
                drc_warnings=drc_warnings,
                drc_unconnected=drc_unconnected,
                drc_exclusions=drc_exclusions,
                stage=stage,
                allow_warnings=allow_warnings,
                allow_exclusions=allow_exclusions,
                drc_json_path=str(drc_json) if evidence_dir else None,
                erc_json_path=None,
            )
            # O LVS reprovado continua reprovando o portao — mas agora ao lado
            # de contagens de DRC REAIS, medidas, em vez de zeros placeholder.
            return GateReport(
                pcb_path=base_rep.pcb_path,
                sch_path=None,
                net_path=str(net),
                lvs_mode=True,
                lvs_mismatches=len(lvs_rep.mismatches),
                erc_errors=0,
                erc_warnings=0,
                erc_exclusions=0,
                drc_violations=base_rep.drc_violations + (
                    len(lvs_rep.mismatches) if lvs_failed else 0
                ),
                drc_warnings=base_rep.drc_warnings,
                drc_unconnected=base_rep.drc_unconnected,
                drc_exclusions=base_rep.drc_exclusions,
                passed=base_rep.passed and not lvs_failed,
                summary=f"{base_rep.summary} | {lvs_rep.summary}",
                exit_code=(
                    ExitCode.FAIL_DRC_OR_PARITY if lvs_failed else base_rep.exit_code
                ),
                missing_schematic=False,
                drc_json_path=base_rep.drc_json_path,
                erc_json_path=None,
                error_detail=(
                    lvs_rep.mismatches[0].message
                    if lvs_failed and lvs_rep.mismatches
                    else None
                ),
            )

    try:
        cli = find_kicad_cli(kicad_cli)
    except FileNotFoundError as exc:
        return GateReport(
            pcb_path=str(pcb),
            sch_path=str(sch),
            erc_errors=0,
            erc_warnings=0,
            drc_violations=0,
            drc_unconnected=0,
            passed=False,
            summary=f"FAIL ({exc})",
            exit_code=ExitCode.ERR_ENV_OR_TOOL_MISSING,
            error_detail=str(exc),
        )

    with tempfile.TemporaryDirectory(prefix="mma_kicad_gate_") as tmp_dir:
        out_root = Path(evidence_dir).resolve() if evidence_dir is not None else Path(tmp_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        drc_json = out_root / "drc.json"
        erc_json = out_root / "erc.json"

        from mma_pcb_engine.safe_runner import run_command_safe

        erc_proc = run_command_safe(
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
            step_name=f"kicad-cli erc ({sch.name})",
            hang_timeout_s=timeout_s,
            watch_paths=(erc_json,),
        )
        if erc_proc.returncode != 0 or not erc_json.exists():
            detail = (
                f"kicad-cli sch erc failed (rc={erc_proc.returncode}): "
                f"{(erc_proc.stderr or erc_proc.stdout).strip()}"
            )
            return GateReport(
                pcb_path=str(pcb),
                sch_path=str(sch),
                erc_errors=1,
                erc_warnings=0,
                drc_violations=0,
                drc_unconnected=0,
                passed=False,
                summary=f"FAIL ({detail})",
                exit_code=ExitCode.FAIL_ERC_OR_MISSING_SCH,
                erc_json_path=str(erc_json) if evidence_dir and erc_json.exists() else None,
                error_detail=detail,
            )

        drc_proc = run_command_safe(
            [
                cli,
                "pcb",
                "drc",
                "--format",
                "json",
                "--severity-all",
                "--refill-zones",
                "--schematic-parity",
                "--output",
                str(drc_json),
                str(pcb),
            ],
            step_name=f"kicad-cli drc ({pcb.name})",
            hang_timeout_s=timeout_s,
            watch_paths=(drc_json,),
        )
        if drc_proc.returncode != 0 or not drc_json.exists():
            detail = (
                f"kicad-cli pcb drc failed (rc={drc_proc.returncode}): "
                f"{(drc_proc.stderr or drc_proc.stdout).strip()}"
            )
            return GateReport(
                pcb_path=str(pcb),
                sch_path=str(sch),
                erc_errors=0,
                erc_warnings=0,
                drc_violations=1,
                drc_unconnected=0,
                passed=False,
                summary=f"FAIL ({detail})",
                exit_code=ExitCode.FAIL_DRC_OR_PARITY,
                drc_json_path=str(drc_json) if evidence_dir and drc_json.exists() else None,
                erc_json_path=str(erc_json) if evidence_dir and erc_json.exists() else None,
                error_detail=detail,
            )

        erc_data = json.loads(erc_json.read_text(encoding="utf-8"))
        drc_data = json.loads(drc_json.read_text(encoding="utf-8"))
        erc_errors, erc_warnings, erc_exclusions = parse_erc_json(erc_data)
        drc_errors, drc_warnings, drc_unconnected, drc_exclusions = parse_drc_json(drc_data)

        return evaluate_gate_counts(
            pcb_path=str(pcb),
            sch_path=str(sch),
            erc_errors=erc_errors,
            erc_warnings=erc_warnings,
            erc_exclusions=erc_exclusions,
            drc_errors=drc_errors,
            drc_warnings=drc_warnings,
            drc_unconnected=drc_unconnected,
            drc_exclusions=drc_exclusions,
            stage=stage,
            allow_warnings=allow_warnings,
            allow_exclusions=allow_exclusions,
            drc_json_path=str(drc_json) if evidence_dir else None,
            erc_json_path=str(erc_json) if evidence_dir else None,
        )
