"""Declarative 'Board From Spec' generator (`mma-pcb build-from-spec`)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from mma_pcb_engine.auditor import AuditResult, run_board_audit
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.ipc2152 import min_trace_width_mm
from mma_pcb_engine.profile_loader import load_profile


@dataclass(frozen=True)
class SpecBuildResult:
    """Result of declarative spec-to-board generation and self-audit."""

    board_name: str
    out_dir: str
    pcb_path: str
    net_path: str
    audit_verdict: str
    exit_code: ExitCode
    trace_widths_mm: dict[str, float]


def _validate_spec(spec: dict[str, Any]) -> None:
    for req in ("board_name", "profile", "dimensions_mm", "rails"):
        if req not in spec:
            raise ValueError(f"board_spec.yaml missing required key '{req}'.")
    dims = spec["dimensions_mm"]
    if float(dims.get("width", 0)) < 20.0 or float(dims.get("height", 0)) < 20.0:
        raise ValueError("Board dimensions must be at least 20x20 mm.")


def _generate_netlist_sexpr(board_name: str, rails: list[dict[str, Any]], mcu: dict[str, Any]) -> str:
    mcu_ref = str(mcu.get("ref", "U1"))
    mcu_val = str(mcu.get("value", "ESP32-S3"))
    lines = [
        '(export (version "E")',
        "  (components",
        f'    (comp (ref "{mcu_ref}") (value "{mcu_val}") (footprint "Package_QFP:LQFP-48"))',
        '    (comp (ref "J1") (value "PWR_CONN") (footprint "Connector_Phoenix:Phoenix_2x1"))',
        '    (comp (ref "C1") (value "100nF") (footprint "Capacitor_SMD:C_0805"))',
        "  )",
        "  (nets",
    ]
    net_code = 1
    for r in rails:
        r_name = str(r["name"])
        pin = str(net_code)
        lines.append(f'    (net (code "{net_code}") (name "{r_name}")')
        lines.append(f'      (node (ref "J1") (pin "{pin}"))')
        lines.append(f'      (node (ref "{mcu_ref}") (pin "{pin}"))')
        lines.append(f'      (node (ref "C1") (pin "{pin}"))')
        lines.append("    )")
        net_code += 1
    lines.extend(["  )", ")", ""])
    return "\n".join(lines)


def _generate_pcb_sexpr(
    board_name: str,
    width_mm: float,
    height_mm: float,
    rails: list[dict[str, Any]],
    trace_widths: dict[str, float],
    mcu: dict[str, Any],
) -> str:
    mcu_ref = str(mcu.get("ref", "U1"))
    mcu_val = str(mcu.get("value", "ESP32-S3"))
    lines = [
        '(kicad_pcb (version 20240108) (generator "mma_spec_to_board")',
        '  (general (thickness 1.6))',
        '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '  (net 0 "")',
    ]
    for idx, r in enumerate(rails, start=1):
        lines.append(f'  (net {idx} "{r["name"]}")')

    # Edge.Cuts rectangle
    lines.extend(
        [
            f'  (gr_rect (start 0 0) (end {width_mm:.2f} {height_mm:.2f}) (layer "Edge.Cuts") (width 0.1))',
        ]
    )

    # Place J1, U1, C1 well away from board edges (>= 5 mm margin for MLCC safety)
    j1_x, j1_y = 10.0, height_mm / 2.0
    u1_x, u1_y = width_mm / 2.0, height_mm / 2.0
    c1_x, c1_y = width_mm - 12.0, height_mm / 2.0

    def _fp(ref: str, val: str, x: float, y: float) -> list[str]:
        blk = [
            f'  (footprint "MMA:{ref}" (layer "F.Cu") (at {x:.2f} {y:.2f})',
            f'    (property "Reference" "{ref}" (at 0 -2) (layer "F.SilkS"))',
            f'    (property "Value" "{val}" (at 0 2) (layer "F.Fab"))',
        ]
        for idx, r in enumerate(rails, start=1):
            py = (idx - 1) * 2.54
            blk.append(
                f'    (pad "{idx}" smd rect (at 0 {py:.2f}) (size 1.6 1.6) (layers "F.Cu" "F.Mask") (net {idx} "{r["name"]}"))'
            )
        blk.append("  )")
        return blk

    lines.extend(_fp("J1", "PWR_CONN", j1_x, j1_y))
    lines.extend(_fp(mcu_ref, mcu_val, u1_x, u1_y))
    lines.extend(_fp("C1", "100nF", c1_x, c1_y))

    # Route power tracks sized by IPC-2152
    for idx, r in enumerate(rails, start=1):
        r_name = str(r["name"])
        w = max(0.3, trace_widths.get(r_name, 0.5))
        y = j1_y + (idx - 1) * 2.54
        lines.append(
            f'  (segment (start {j1_x:.2f} {y:.2f}) (end {u1_x:.2f} {y:.2f}) '
            f'(width {w:.3f}) (layer "F.Cu") (net {idx}) (uuid "{uuid.uuid4()}"))'
        )
        lines.append(
            f'  (segment (start {u1_x:.2f} {y:.2f}) (end {c1_x:.2f} {y:.2f}) '
            f'(width {w:.3f}) (layer "F.Cu") (net {idx}) (uuid "{uuid.uuid4()}"))'
        )

    lines.append(")")
    lines.append("")
    return "\n".join(lines)


def build_board_from_spec(
    spec_path: str | Path,
    out_dir: str | Path,
    *,
    stage: str = "evt",
    run_self_audit: bool = True,
) -> SpecBuildResult:
    """Generate a KiCad board (.net + .kicad_pcb) from YAML spec and run G1-G9 self-audit."""
    spath = Path(spec_path).resolve()
    spec: dict[str, Any] = yaml.safe_load(spath.read_text(encoding="utf-8"))
    _validate_spec(spec)

    board_name = str(spec["board_name"])
    profile_name = str(spec["profile"])
    profile = load_profile(profile_name)
    copper_oz = float(profile.ipc2152.get("default_copper_oz", 2.0))
    max_dt = float(profile.ipc2152.get("max_temp_rise_c", 20.0))

    rails: list[dict[str, Any]] = list(spec.get("rails", []))
    mcu: dict[str, Any] = dict(spec.get("mcu", {"ref": "U1", "value": "ESP32-S3"}))
    dims = spec["dimensions_mm"]
    w_mm = float(dims["width"])
    h_mm = float(dims["height"])

    trace_widths: dict[str, float] = {}
    current_map: dict[str, float] = {}
    for r in rails:
        r_name = str(r["name"])
        i_a = float(r.get("current_a", 0.5))
        current_map[r_name] = i_a
        req_w = min_trace_width_mm(i_a, copper_oz=copper_oz, max_temp_rise_c=max_dt, is_internal=False)
        # Apply 1.25x engineering margin above IPC-2152 minimum
        trace_widths[r_name] = round(max(0.3, req_w * 1.25), 3)

    odir = Path(out_dir).resolve()
    odir.mkdir(parents=True, exist_ok=True)
    net_path = odir / f"{board_name}.net"
    pcb_path = odir / f"{board_name}.kicad_pcb"

    net_path.write_text(_generate_netlist_sexpr(board_name, rails, mcu), encoding="utf-8")
    pcb_path.write_text(
        _generate_pcb_sexpr(board_name, w_mm, h_mm, rails, trace_widths, mcu),
        encoding="utf-8",
    )
    (odir / "current_map.json").write_text(json.dumps(current_map, indent=2) + "\n", encoding="utf-8")

    audit_verdict = "SKIPPED"
    exit_code = ExitCode.PASS
    if run_self_audit:
        res: AuditResult = run_board_audit(
            odir,
            profile_name=profile_name,
            stage=stage,
            out_dir=odir / "self_audit",
            current_map=current_map,
        )
        audit_verdict = res.verdict
        exit_code = res.exit_code

    return SpecBuildResult(
        board_name=board_name,
        out_dir=str(odir),
        pcb_path=str(pcb_path),
        net_path=str(net_path),
        audit_verdict=audit_verdict,
        exit_code=exit_code,
        trace_widths_mm=trace_widths,
    )
