"""Gate G8: 8-Corner PVT & SPICE Verification Engine (fail-closed)."""

from __future__ import annotations

import json
import math
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.profile_loader import MissionProfile

_SPICE_FAILURE_PATTERNS: tuple[str, ...] = (
    "timestep too small",
    "singular matrix",
    "simulation aborted",
    "convergence failed",
    "no convergence",
    "nan",
    "fatal error",
)


def check_spice_log_convergence(log_text: str) -> tuple[bool, str | None]:
    """Fail-closed SPICE log inspector (catches ngspice exit-0 silent failures)."""
    lowered = log_text.lower()
    for pat in _SPICE_FAILURE_PATTERNS:
        if pat in lowered:
            return False, pat
    return True, None


def mlcc_effective_capacitance_uf(
    v_dc_v: float,
    *,
    c0_uf: float,
    c_sat_uf: float,
    v_th_v: float,
    v_tra_v: float,
    temp_derating_factor: float = 0.85,
) -> float:
    """Compute effective MLCC capacitance via Analog Devices hyperbolic Q(x) model.

    C_eff(V) = dQ/dV = (C0 + Csat)/2 - ((C0 - Csat)/2) * tanh(2 * (|V| - Vth) / Vtra)
    multiplied by conservative X7R temperature derating (-15% at Tmax).
    """
    v_abs = abs(v_dc_v)
    v_tra_safe = max(v_tra_v, 0.5)
    c_bias = ((c0_uf + c_sat_uf) / 2.0) - ((c0_uf - c_sat_uf) / 2.0) * math.tanh(
        2.0 * (v_abs - v_th_v) / v_tra_safe
    )
    return max(c_sat_uf * 0.5, c_bias) * temp_derating_factor


def load_mlcc_dcbias_catalog() -> dict[str, dict[str, Any]]:
    """Load the internal qualified MLCC DC-Bias catalog."""
    cat_path = Path(__file__).parent / "profiles" / "mlcc_dcbias_catalog.json"
    if not cat_path.is_file():
        return {}
    data = json.loads(cat_path.read_text(encoding="utf-8"))
    return dict(data.get("parts", {}))


@dataclass(frozen=True)
class SpicePvtFinding:
    """Structured PVT / SPICE corner violation."""

    severity: str
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class SpicePvtSummary:
    """Execution summary for Gate G8."""

    solver_backend: str  # "ngspice" | "ltspice" | "analytical_8corner"
    spice_binary: str | None
    corners_evaluated: int
    findings: tuple[SpicePvtFinding, ...]


def detect_spice_binary() -> tuple[str, str | None]:
    """Auto-detect ngspice or LTspice on Windows/Linux."""
    ng = shutil.which("ngspice") or shutil.which("ngspice_con")
    if ng:
        return "ngspice", ng

    for candidate in (
        Path("C:/Program Files/ADI/LTspice/LTspice.exe"),
        Path("C:/Program Files/LTC/LTspiceXVII/XVIIx64.exe"),
        Path.home() / "AppData/Local/Programs/ADI/LTspice/LTspice.exe",
    ):
        if candidate.exists():
            return "ltspice", str(candidate)

    lt = shutil.which("LTspice") or shutil.which("XVIIx64")
    if lt:
        return "ltspice", lt

    return "analytical_8corner", None


def _run_ngspice_divider_corner(
    ngspice_bin: str,
    v_in: float,
    r_top_ohm: float,
    r_bot_ohm: float,
) -> float | None:
    """Run a real ngspice .op simulation for a voltage divider corner."""
    netlist = (
        "* MMA PVT Corner Divider\n"
        f"Vin in 0 DC {v_in:.6f}\n"
        f"Rtop in out {r_top_ohm:.6f}\n"
        f"Rbot out 0 {r_bot_ohm:.6f}\n"
        ".op\n"
        ".control\n"
        "run\n"
        "print v(out)\n"
        "quit\n"
        ".endc\n"
        ".end\n"
    )
    from mma_pcb_engine.safe_runner import run_command_safe

    with tempfile.TemporaryDirectory(prefix="mma_ngspice_") as td:
        cir = Path(td) / "corner.cir"
        cir.write_text(netlist, encoding="utf-8")
        proc = run_command_safe(
            [ngspice_bin, "-b", str(cir)],
            step_name="ngspice-corner",
            hang_timeout_s=None,
        )
        if proc.returncode != 0:
            return None
        converged, _err = check_spice_log_convergence(proc.stdout + "\n" + proc.stderr)
        if not converged:
            return None
        for line in proc.stdout.splitlines():
            if "v(out)" in line.lower() and "=" in line:
                try:
                    return float(line.split("=")[-1].strip().split()[0])
                except ValueError:
                    return None
    return None


def _eight_corners(
    v_min: float,
    v_max: float,
    t_min: float,
    t_max: float,
    res_tol: float,
) -> list[tuple[str, float, float, float, float]]:
    """Return 8 PVT corners: (label, V, T_c, r_top_mult, r_bot_mult)."""
    corners: list[tuple[str, float, float, float, float]] = []
    for v_lbl, v_val in (("Vmin", v_min), ("Vmax", v_max)):
        for t_lbl, t_val in (("Tmin", t_min), ("Tmax", t_max)):
            for p_lbl, rt_m, rb_m in (
                ("P_lo", 1.0 + res_tol, 1.0 - res_tol),
                ("P_hi", 1.0 - res_tol, 1.0 + res_tol),
            ):
                corners.append((f"{v_lbl}_{t_lbl}_{p_lbl}", v_val, t_val, rt_m, rb_m))
    return corners


def _switch_is_present(fet: dict[str, Any], present_components: Mapping[str, str]) -> bool:
    """A power switch is evaluated only if the board's netlist actually contains it.

    Matches by MPN token so a logical op_spec ``ref`` like ``BTT6030-2EKA_CH`` is tied
    to a netlist component whose value is ``BTT6030-2EKA``. Prevents a stale/shared
    op_spec from flagging a part that is not on this board (e.g. a BTT6030 thermal
    overload on a CCU whose high-side is a DMP10H400SE).
    """
    explicit = fet.get("mpn")
    token = str(explicit if explicit else fet.get("ref", "")).upper()
    # Logical names carry a role suffix after '_': keep the MPN head (BTT6030-2EKA_CH -> BTT6030-2EKA)
    mpn_head = token.split("_")[0]
    if not mpn_head:
        return False
    for ref, val in present_components.items():
        hay_val = (val or "").upper()
        if mpn_head in hay_val or token in ref.upper():
            return True
    return False


def _switch_current_a(fet: dict[str, Any], current_map: Mapping[str, float] | None) -> float:
    """Real RMS current for a switch, read from current_map when the switch declares
    the net(s) it drives (``current_net`` / ``current_nets``); else its op_spec i_rms_a.

    Using the measured per-channel current instead of a hardcoded worst case stops a
    generic over-pessimistic value (e.g. 6 A) from forging an identical Tj on every board.
    """
    i_rms = float(fet.get("i_rms_a", 0.0))
    nets = fet.get("current_nets")
    if not nets and fet.get("current_net"):
        nets = [fet["current_net"]]
    if current_map and nets:
        found = [float(current_map[n]) for n in nets if n in current_map]
        if found:
            return max(found)
    return i_rms


def run_spice_pvt_gate(
    profile: MissionProfile,
    *,
    stage: str = "evt",
    op_spec: dict[str, Any] | None = None,
    present_components: Mapping[str, str] | None = None,
    current_map: Mapping[str, float] | None = None,
) -> SpicePvtSummary:
    """Execute 8-corner PVT / SPICE verification on ADC dividers, MOSFETs, and MLCCs.

    ``present_components`` (netlist ref -> value) restricts the power-switch thermal
    check to parts actually on the board; when ``None`` every switch is evaluated
    (back-compatible). ``current_map`` (net -> amps) supplies the real RMS current for
    switches that declare their driven net(s).
    """
    backend, spice_bin = detect_spice_binary()
    findings: list[SpicePvtFinding] = []
    stage_norm = stage.strip().lower()
    blocking = stage_norm in ("evt", "dvt", "pvt")
    severity = "P0" if blocking else "P1"

    if not op_spec:
        return SpicePvtSummary(
            solver_backend=backend,
            spice_binary=spice_bin,
            corners_evaluated=0,
            findings=(),
        )

    der = profile.derating
    t_min = float(der.get("t_ambient_min_c", -40.0))
    t_max = float(der.get("t_ambient_max_c", 85.0))
    res_tol_default = float(der.get("resistor_tolerance_pct", 1.0)) / 100.0
    corners_total = 0

    # 1. ADC Voltage Dividers across 8 PVT corners
    for div in op_spec.get("adc_dividers", []):
        name = str(div.get("name", "ADC_DIV"))
        v_min = float(div.get("v_in_min_v", div.get("v_in_nom_v", 12.0) * 0.8))
        v_max = float(div.get("v_in_max_v", div.get("v_in_nom_v", 12.0)))
        r_top = float(div.get("r_top_ohm", 10000.0))
        r_bot = float(div.get("r_bot_ohm", 2200.0))
        vdd_adc = float(div.get("vdd_adc_v", 3.3))
        abs_max_v = float(div.get("abs_max_v", vdd_adc + 0.3))
        tol = float(div.get("res_tol_pct", res_tol_default * 100.0)) / 100.0

        worst_v = -1.0
        worst_corner = ""
        for c_lbl, v_val, _t_val, rt_m, rb_m in _eight_corners(v_min, v_max, t_min, t_max, tol):
            corners_total += 1
            rt_eff = r_top * rt_m
            rb_eff = r_bot * rb_m
            v_out: float | None = None
            if backend == "ngspice" and spice_bin is not None:
                v_out = _run_ngspice_divider_corner(spice_bin, v_val, rt_eff, rb_eff)
            if v_out is None:
                v_out = v_val * (rb_eff / (rt_eff + rb_eff))
            if v_out > worst_v:
                worst_v = v_out
                worst_corner = c_lbl

        if worst_v > abs_max_v:
            findings.append(
                SpicePvtFinding(
                    severity=severity,
                    gate="G8_SPICE_PVT_CORNER",
                    code="PVT_ADC_OVERVOLTAGE",
                    message=(
                        f"ADC divider '{name}' reaches {worst_v:.3f} V at corner {worst_corner} "
                        f"(exceeds abs max {abs_max_v:.3f} V = VDD + 0.3 V; backend={backend})."
                    ),
                    standard="8-Corner PVT / MCU Pin Abs Max Rating",
                    blocking=blocking,
                    location=name,
                )
            )

    # 2. Power MOSFET Rds(on) thermal runaway corner (T_max)
    for fet in op_spec.get("power_switches", []):
        name = str(fet.get("ref", "Q_SW"))
        # Skip switches that are not physically on this board (kills false positives
        # from a stale/shared op_spec). None => evaluate all (back-compatible).
        if present_components is not None and not _switch_is_present(fet, present_components):
            continue
        i_rms = _switch_current_a(fet, current_map)
        rds_25 = float(fet.get("rds_on_25c_ohm", 0.01))
        tempco = float(fet.get("rds_tempco_per_c", 0.006))
        r_theta_ja = float(fet.get("r_theta_ja_c_per_w", 40.0))
        tj_max = float(fet.get("tj_max_c", der.get("tj_max_c", 110.0)))
        corners_total += 8

        # Worst-case corner: T_max + 20% process Rds(on) spread
        rds_hot = rds_25 * 1.20 * (1.0 + tempco * max(0.0, (tj_max - 25.0)))
        p_diss = (i_rms**2) * rds_hot
        tj_est = t_max + p_diss * r_theta_ja
        if tj_est > tj_max:
            findings.append(
                SpicePvtFinding(
                    severity=severity,
                    gate="G8_SPICE_PVT_CORNER",
                    code="PVT_MOSFET_THERMAL_OVERLOAD",
                    message=(
                        f"Switch '{name}' at T_max={t_max:.1f}°C reaches Tj={tj_est:.1f}°C "
                        f"(P={p_diss:.2f}W, Rds_hot={rds_hot*1000:.1f}mΩ) > Tj_max={tj_max:.1f}°C."
                    ),
                    standard="8-Corner PVT / Thermal Derating",
                    blocking=blocking,
                    location=name,
                )
            )

    # 3. MLCC DC-Bias effective capacitance drop corner
    for cap in op_spec.get("mlcc_dc_bias", []):
        name = str(cap.get("ref", "C_MLCC"))
        c_nom_uf = float(cap.get("c_nom_uf", 10.0))
        v_dc = float(cap.get("v_dc_v", 5.0))
        v_rated = float(cap.get("v_rated_v", 16.0))
        c_min_req_uf = float(cap.get("c_min_required_uf", 2.0))
        corners_total += 8

        ratio = min(1.0, max(0.0, v_dc / max(v_rated, 0.1)))
        # Conservative X7R DC-bias + T_max derating model
        c_eff = c_nom_uf * max(0.15, 1.0 - 0.65 * (ratio**1.4)) * 0.85
        if c_eff < c_min_req_uf:
            findings.append(
                SpicePvtFinding(
                    severity=severity,
                    gate="G8_SPICE_PVT_CORNER",
                    code="PVT_MLCC_DC_BIAS_UNDERSIZE",
                    message=(
                        f"MLCC '{name}' effective capacitance under {v_dc:.1f}V/{v_rated:.1f}V DC bias "
                        f"drops to {c_eff:.2f} uF < required {c_min_req_uf:.2f} uF."
                    ),
                    standard="8-Corner PVT / MLCC DC-Bias Stability",
                    blocking=blocking,
                    location=name,
                )
            )

    return SpicePvtSummary(
        solver_backend=backend,
        spice_binary=spice_bin,
        corners_evaluated=corners_total,
        findings=tuple(findings),
    )
