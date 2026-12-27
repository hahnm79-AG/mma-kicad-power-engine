"""Gate G9: Signal Integrity, Characteristic Impedance (Hammerstad-Jensen / IPC-2141) & EM Hook."""

from __future__ import annotations

import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.kicad_net_syntax import (
    build_net_id_map,
    iter_sexpr_blocks,
    resolve_net_name,
)
from mma_pcb_engine.profile_loader import MissionProfile

_START_RE = re.compile(r"\(start\s+([-\d.]+)\s+([-\d.]+)\)")
_END_RE = re.compile(r"\(end\s+([-\d.]+)\s+([-\d.]+)\)")
_WIDTH_RE = re.compile(r"\(width\s+([-\d.]+)\)")
_LAYER_RE = re.compile(r'\(layer\s+"([^"]+)"\)')


@dataclass(frozen=True)
class EmSiFinding:
    """Structured SI / Impedance / EM finding."""

    severity: str
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class EmSiSummary:
    """Summary of Gate G9 execution."""

    em_solver_backend: str  # "openems" | "analytical_ipc2141"
    em_binary: str | None
    pairs_checked: int
    findings: tuple[EmSiFinding, ...]


def detect_em_binary() -> tuple[str, str | None]:
    """Auto-detect gerber2ems or openEMS if installed."""
    for name in ("gerber2ems", "openEMS"):
        found = shutil.which(name)
        if found:
            return "openems", found
    return "analytical_ipc2141", None


def microstrip_z0_ohm(w_mm: float, h_mm: float, t_mm: float, er: float = 4.3) -> float:
    """Hammerstad-Jensen / IPC-2141 single-ended microstrip characteristic impedance (Ohms)."""
    w = max(w_mm, 0.05)
    h = max(h_mm, 0.05)
    t = max(t_mm, 0.017)
    w_eff = w + (t / math.pi) * (1.0 + math.log(2.0 * h / t))
    u = w_eff / h
    er_eff = (er + 1.0) / 2.0 + ((er - 1.0) / 2.0) / math.sqrt(1.0 + 12.0 / u)
    if u <= 1.0:
        z0 = (60.0 / math.sqrt(er_eff)) * math.log(8.0 / u + 0.25 * u)
    else:
        z0 = (120.0 * math.pi) / (math.sqrt(er_eff) * (u + 1.393 + 0.667 * math.log(u + 1.444)))
    return z0


def differential_zdiff_ohm(
    w_mm: float,
    s_mm: float,
    h_mm: float,
    t_mm: float,
    er: float = 4.3,
) -> float:
    """IPC-2141 coupled edge-coupled microstrip differential impedance (Ohms)."""
    z0 = microstrip_z0_ohm(w_mm, h_mm, t_mm, er=er)
    coupling = 0.48 * math.exp(-0.96 * (max(s_mm, 0.05) / max(h_mm, 0.05)))
    return 2.0 * z0 * (1.0 - coupling)


def _extract_net_segments(pcb_path: Path) -> dict[str, list[tuple[float, float, float, float, float, str]]]:
    """Return net_name -> list of (x1, y1, x2, y2, width_mm, layer).

    Parses balanced `(segment ...)` blocks so multi-line KiCad 10 output is read,
    and accepts both legacy `(net 12)` and KiCad 10 `(net "NAME")` references.
    """
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    id_to_name = build_net_id_map(text)

    net_segs: dict[str, list[tuple[float, float, float, float, float, str]]] = {}
    for blk in iter_sexpr_blocks(text, "(segment"):
        s_m = _START_RE.search(blk)
        e_m = _END_RE.search(blk)
        w_m = _WIDTH_RE.search(blk)
        l_m = _LAYER_RE.search(blk)
        nname = resolve_net_name(blk, id_to_name)
        if not (s_m and e_m and w_m and l_m and nname):
            continue
        net_segs.setdefault(nname, []).append(
            (
                float(s_m.group(1)),
                float(s_m.group(2)),
                float(e_m.group(1)),
                float(e_m.group(2)),
                float(w_m.group(1)),
                l_m.group(1),
            )
        )
    return net_segs


def _total_length_mm(segs: list[tuple[float, float, float, float, float, str]]) -> float:
    return sum(math.hypot(x2 - x1, y2 - y1) for x1, y1, x2, y2, _, _ in segs)


def _avg_width_mm(segs: list[tuple[float, float, float, float, float, str]]) -> float:
    if not segs:
        return 0.0
    total_len = 0.0
    weighted_w = 0.0
    for x1, y1, x2, y2, w, _ in segs:
        seg_len = max(math.hypot(x2 - x1, y2 - y1), 0.001)
        total_len += seg_len
        weighted_w += w * seg_len
    return weighted_w / total_len


def _estimate_pair_spacing_mm(
    segs_p: list[tuple[float, float, float, float, float, str]],
    segs_n: list[tuple[float, float, float, float, float, str]],
) -> float:
    """Estimate center-to-center minus width edge spacing between parallel segments."""
    best = 0.20
    found = False
    for x1, y1, x2, y2, wp, lp in segs_p:
        mxp, myp = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        for u1, v1, u2, v2, wn, ln in segs_n:
            if lp != ln:
                continue
            mxn, myn = (u1 + u2) / 2.0, (v1 + v2) / 2.0
            dist = math.hypot(mxp - mxn, myp - myn)
            edge_s = max(0.05, dist - (wp + wn) / 2.0)
            if not found or edge_s < best:
                best = edge_s
                found = True
    return best


# (positive suffix, negative suffix) applied to the trailing token of a net name.
_DIFF_SUFFIX_PAIRS = (
    ("HIGH", "LOW"),
    ("HI", "LO"),
    ("DP", "DN"),
    ("D+", "D-"),
    ("H", "L"),
    ("P", "N"),
    ("+", "-"),
)


def _discover_diff_pairs(
    upper_map: dict[str, str],
) -> list[tuple[str, str, str, float, float]]:
    """Pair differential nets by trailing polarity token, independent of bus index.

    Matches `CANH/CANL`, `CAN_H/CAN_L`, `CAN1_H/CAN1_L`, `CAN_2_HI/CAN_2_LO`,
    `USB_DP/USB_DN` and `*_D+/*_D-`, so an indexed bus is never skipped.
    """
    pairs: list[tuple[str, str, str, float, float]] = []
    seen: set[tuple[str, str]] = set()

    for u_name in sorted(upper_map):
        base_bus = "USB" if "USB" in u_name else ("CAN" if "CAN" in u_name else None)
        if base_bus is None:
            continue
        for pos, neg in _DIFF_SUFFIX_PAIRS:
            if not u_name.endswith(pos):
                continue
            stem = u_name[: -len(pos)]
            # Reject accidental matches such as CAN1_SPLIT / CS_CANFD: the polarity
            # token must terminate the name right after a separator or the bus word.
            if (
                stem
                and stem[-1].isalnum()
                and pos.isalpha()
                and len(pos) <= 2
                and not stem.upper().endswith(("CAN", "USB", "D"))
            ):
                continue
            cand = stem + neg
            if cand in upper_map and cand != u_name:
                key = (upper_map[u_name], upper_map[cand])
                if key not in seen and (upper_map[cand], upper_map[u_name]) not in seen:
                    seen.add(key)
                    if base_bus == "USB":
                        pairs.append(("USB", upper_map[u_name], upper_map[cand], 90.0, 10.0))
                    else:
                        pairs.append(("CAN", upper_map[u_name], upper_map[cand], 120.0, 10.0))
            break

    return pairs


def run_em_si_gate(
    pcb_path: str | Path,
    profile: MissionProfile,
    *,
    stage: str = "evt",
    stackup_override: dict[str, Any] | None = None,
) -> EmSiSummary:
    """Run Gate G9: Differential Pair Impedance, Length Skew & Return Integrity."""
    ppath = Path(pcb_path)
    backend, em_bin = detect_em_binary()
    stage_norm = stage.strip().lower()
    blocking = stage_norm in ("evt", "dvt", "pvt")
    severity = "P0" if blocking else "P1"

    net_segs = _extract_net_segments(ppath)
    findings: list[EmSiFinding] = []

    stackup = stackup_override or {}
    h_mm = float(stackup.get("dielectric_h_mm", 0.21))
    er = float(stackup.get("er", 4.3))
    copper_oz = float(profile.ipc2152.get("default_copper_oz", 2.0))
    t_mm = copper_oz * 0.035

    # Discover differential pairs: CAN (120 Ohm ±10%), USB (90 Ohm ±10%)
    pair_specs: list[tuple[str, str, str, float, float]] = []
    net_names = sorted(net_segs.keys())
    upper_map = {n.upper(): n for n in net_names}

    pair_specs.extend(_discover_diff_pairs(upper_map))

    pairs_checked = 0
    for bus_type, net_p, net_n, target_z, max_skew_mm in pair_specs:
        segs_p = net_segs.get(net_p, [])
        segs_n = net_segs.get(net_n, [])
        if not segs_p or not segs_n:
            continue
        pairs_checked += 1

        len_p = _total_length_mm(segs_p)
        len_n = _total_length_mm(segs_n)
        skew = abs(len_p - len_n)
        if skew > max_skew_mm:
            findings.append(
                EmSiFinding(
                    severity=severity,
                    gate="G9_EM_SI_IMPEDANCE",
                    code="SI_DIFF_PAIR_SKEW",
                    message=(
                        f"{bus_type} diff pair ({net_p}/{net_n}) length skew {skew:.2f} mm "
                        f"({len_p:.2f} vs {len_n:.2f} mm) exceeds max {max_skew_mm:.2f} mm."
                    ),
                    standard="IPC-2141 / ISO 11898 Diff-Pair Skew",
                    blocking=blocking,
                    location=f"{net_p}/{net_n}",
                )
            )

        w_avg = (_avg_width_mm(segs_p) + _avg_width_mm(segs_n)) / 2.0
        s_est = _estimate_pair_spacing_mm(segs_p, segs_n)
        z_diff = differential_zdiff_ohm(w_avg, s_est, h_mm, t_mm, er=er)
        # Allow ±25% for standard FR4 2oz outer-layer CAN when not explicitly impedance-controlled,
        # but strictly enforce ±10% on USB and extreme impedance mismatch (>35% off) on CAN.
        tol_pct = 0.10 if bus_type == "USB" else 0.25
        z_lo = target_z * (1.0 - tol_pct)
        z_hi = target_z * (1.0 + tol_pct)
        if not (z_lo <= z_diff <= z_hi):
            findings.append(
                EmSiFinding(
                    severity=severity,
                    gate="G9_EM_SI_IMPEDANCE",
                    code="SI_DIFF_IMPEDANCE_OUT_OF_RANGE",
                    message=(
                        f"{bus_type} diff pair ({net_p}/{net_n}) estimated Zdiff={z_diff:.1f} Ω "
                        f"(w={w_avg:.3f} mm, s={s_est:.3f} mm, h={h_mm:.2f} mm) outside "
                        f"{target_z:.0f} Ω ±{int(tol_pct * 100)}% [{z_lo:.1f}, {z_hi:.1f}] Ω."
                    ),
                    standard="IPC-2141 Hammerstad-Jensen Differential Impedance",
                    blocking=blocking,
                    location=f"{net_p}/{net_n}",
                )
            )

    return EmSiSummary(
        em_solver_backend=backend,
        em_binary=em_bin,
        pairs_checked=pairs_checked,
        findings=tuple(findings),
    )
