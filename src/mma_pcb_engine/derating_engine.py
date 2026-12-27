"""Gate G7: NASA EEE-INST-002 Derating & PVT Corner Verification Engine (Domains 3 & 18)."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.profile_loader import MissionProfile


@dataclass(frozen=True)
class DeratingFinding:
    """Structured finding emitted by Gate G7 (Derating & PVT)."""

    severity: str  # "P0" | "P1" | "P2"
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


def _parse_voltage_rating(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*V\b", text.upper())
    return float(m.group(1)) if m else None


def check_capacitor_derating(
    *,
    ref: str,
    description: str,
    v_rated: float,
    v_op_max: float,
    profile: MissionProfile,
    stage: str = "evt",
    is_electrolytic: bool = False,
) -> list[DeratingFinding]:
    """Check single capacitor against NASA EEE-INST-002 voltage ratio & forbidden dielectrics."""
    policy = profile.policy_for_stage(stage)
    blocking = policy.derating_block
    der = profile.derating
    max_ratio = float(
        der["electrolytic_voltage_max_ratio"] if is_electrolytic else der["mlcc_voltage_max_ratio"]
    )
    forbidden = [str(d).upper() for d in der.get("forbidden_dielectrics", [])]
    findings: list[DeratingFinding] = []

    desc_u = description.upper()
    for diel in forbidden:
        if diel in desc_u:
            findings.append(
                DeratingFinding(
                    severity="P0" if blocking else "P1",
                    gate="G7_DERATING_PVT",
                    code="DERATING_FORBIDDEN_DIELECTRIC",
                    message=f"Capacitor {ref} uses forbidden dielectric '{diel}' for profile '{profile.profile_id}'.",
                    standard="D3 / NASA EEE-INST-002 Forbidden Dielectrics",
                    blocking=blocking,
                    location=ref,
                )
            )

    if v_rated > 0.0:
        ratio = v_op_max / v_rated
        if ratio > max_ratio + 1e-6:
            findings.append(
                DeratingFinding(
                    severity="P0" if blocking else "P1",
                    gate="G7_DERATING_PVT",
                    code="DERATING_CAP_VOLTAGE",
                    message=(
                        f"Capacitor {ref} rated {v_rated:.1f}V on {v_op_max:.1f}V rail -> "
                        f"stress ratio {ratio:.2f} > {max_ratio:.2f} profile limit."
                    ),
                    standard="D3 / NASA EEE-INST-002 Capacitor Voltage Derating",
                    blocking=blocking,
                    location=ref,
                )
            )
    return findings


def check_semiconductor_tj(
    *,
    ref: str,
    p_diss_w: float,
    rth_ja_c_per_w: float,
    tj_max_datasheet_c: float,
    profile: MissionProfile,
    stage: str = "evt",
) -> list[DeratingFinding]:
    """Check semiconductor junction temperature Tj = Ta_max + P_diss * Rth_ja."""
    policy = profile.policy_for_stage(stage)
    blocking = policy.derating_block
    ta_max = float(profile.ipc2152.get("ambient_temp_max_c", 85.0))
    tj_profile_max = float(profile.derating["junction_temp_max_c"])
    tj_margin = float(profile.derating.get("junction_temp_margin_c", 20.0))
    tj_limit = min(tj_profile_max, tj_max_datasheet_c - tj_margin)
    tj_est = ta_max + (p_diss_w * rth_ja_c_per_w)

    if tj_est > tj_limit + 1e-6:
        return [
            DeratingFinding(
                severity="P0" if blocking else "P1",
                gate="G7_DERATING_PVT",
                code="DERATING_TJ_EXCEEDED",
                message=(
                    f"Semiconductor {ref}: estimated Tj={tj_est:.1f}°C "
                    f"(Ta={ta_max:.1f}°C, P={p_diss_w:.2f}W, Rth={rth_ja_c_per_w:.1f}°C/W) "
                    f"> limit {tj_limit:.1f}°C."
                ),
                standard="D3 / NASA EEE-INST-002 Junction Temperature Derating",
                blocking=blocking,
                location=ref,
            )
        ]
    return []


def check_adc_divider_pvt_corners(
    *,
    net_name: str,
    r_top_ohm: float,
    r_bot_ohm: float,
    v_in_min: float,
    v_in_max: float,
    profile: MissionProfile,
    stage: str = "evt",
    has_clamp: bool = False,
) -> list[DeratingFinding]:
    """Evaluate 8 PVT corners (V_min/V_max x R_top +-tol x R_bot +-tol) for ADC dividers."""
    policy = profile.policy_for_stage(stage)
    blocking = policy.derating_block
    tol = float(profile.derating.get("adc_resistor_tol_pct", 1.0)) / 100.0
    v_limit = float(profile.derating.get("mcu_vdd_v", 3.3)) + float(
        profile.derating.get("mcu_pin_overvoltage_margin_v", 0.3)
    )

    worst_v_adc = 0.0
    for vin in (v_in_min, v_in_max):
        for t_top in (1.0 - tol, 1.0 + tol):
            for t_bot in (1.0 - tol, 1.0 + tol):
                rt = r_top_ohm * t_top
                rb = r_bot_ohm * t_bot
                v_adc = vin * (rb / (rt + rb))
                worst_v_adc = max(worst_v_adc, v_adc)

    if not has_clamp and worst_v_adc > v_limit + 1e-6:
        return [
            DeratingFinding(
                severity="P0" if blocking else "P1",
                gate="G7_DERATING_PVT",
                code="PVT_ADC_OVERVOLTAGE",
                message=(
                    f"ADC divider '{net_name}': worst-case PVT corner V_adc={worst_v_adc:.2f}V "
                    f"(at V_in={v_in_max:.1f}V, tol=±{tol * 100:.1f}%) > {v_limit:.2f}V without clamp."
                ),
                standard="D18 / PVT Corner Analysis (MCU Pin Overvoltage)",
                blocking=blocking,
                location=net_name,
            )
        ]
    return []


def run_derating_gate(
    board_dir: Path,
    profile: MissionProfile,
    *,
    stage: str = "evt",
    op_spec: dict[str, Any] | None = None,
) -> list[DeratingFinding]:
    """Run Domain 3 & 18 Derating + PVT checks over BOM CSVs and optional op_spec."""
    findings: list[DeratingFinding] = []
    v_bus_cont = float(profile.derating.get("continuous_bus_max_v", profile.isolation["nominal_bus_v"]))

    bom_files = [
        p
        for p in sorted(board_dir.rglob("*.csv"))
        if p.is_file() and "bom" in p.name.lower()
    ]
    for bom in bom_files:
        with bom.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                continue
            norm = {f.strip().lower(): f for f in reader.fieldnames}
            ref_c = next((norm[k] for k in ("reference", "ref", "designator") if k in norm), None)
            val_c = next((norm[k] for k in ("value", "val", "description") if k in norm), None)
            net_c = next((norm[k] for k in ("net", "rail", "voltage") if k in norm), None)
            if not (ref_c and val_c):
                continue
            for row in reader:
                ref = str(row.get(ref_c, "")).strip()
                val = str(row.get(val_c, "")).strip()
                if not ref.upper().startswith("C"):
                    continue
                v_rated = _parse_voltage_rating(val)
                if v_rated is None:
                    continue
                v_op = v_bus_cont
                if net_c and row.get(net_c):
                    parsed_net_v = _parse_voltage_rating(str(row[net_c]))
                    if parsed_net_v is not None:
                        v_op = parsed_net_v
                is_elec = any(k in val.upper() for k in ("ELEC", "ALUM", "UF")) and v_rated >= 10.0 and "MLCC" not in val.upper()
                findings.extend(
                    check_capacitor_derating(
                        ref=ref,
                        description=val,
                        v_rated=v_rated,
                        v_op_max=v_op,
                        profile=profile,
                        stage=stage,
                        is_electrolytic=is_elec,
                    )
                )

    if op_spec:
        for cap in op_spec.get("capacitors", []):
            findings.extend(
                check_capacitor_derating(
                    ref=str(cap["ref"]),
                    description=str(cap.get("description", "")),
                    v_rated=float(cap["v_rated"]),
                    v_op_max=float(cap["v_op_max"]),
                    profile=profile,
                    stage=stage,
                    is_electrolytic=bool(cap.get("is_electrolytic", False)),
                )
            )
        for semi in op_spec.get("semiconductors", []):
            findings.extend(
                check_semiconductor_tj(
                    ref=str(semi["ref"]),
                    p_diss_w=float(semi["p_diss_w"]),
                    rth_ja_c_per_w=float(semi["rth_ja_c_per_w"]),
                    tj_max_datasheet_c=float(semi.get("tj_max_datasheet_c", 150.0)),
                    profile=profile,
                    stage=stage,
                )
            )
        for div in op_spec.get("adc_dividers", []):
            findings.extend(
                check_adc_divider_pvt_corners(
                    net_name=str(div["net_name"]),
                    r_top_ohm=float(div["r_top_ohm"]),
                    r_bot_ohm=float(div["r_bot_ohm"]),
                    v_in_min=float(div.get("v_in_min", 9.0)),
                    v_in_max=float(div.get("v_in_max", profile.isolation["load_dump_peak_v"])),
                    profile=profile,
                    stage=stage,
                    has_clamp=bool(div.get("has_clamp", False)),
                )
            )

    return findings
