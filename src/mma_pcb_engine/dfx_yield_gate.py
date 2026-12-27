"""Gate G5: Apple/Tier-1 DfX manufacturing yield & MLCC mechanical stress gate (Domain 16)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from mma_pcb_engine.kicad_net_syntax import build_net_id_map, resolve_net_name

if TYPE_CHECKING:
    from mma_pcb_engine.profile_loader import MissionProfile

_PKG_ORDER = {"0201": 1, "0402": 2, "0603": 3, "0805": 4, "1206": 5, "1210": 6, "1812": 7, "2220": 8}


@dataclass(frozen=True)
class DfxFinding:
    """Structured finding emitted by Gate G5 (DfX Yield & Mechanical)."""

    severity: str  # "P0" | "P1" | "P2"
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class _EdgeSeg:
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True)
class _Hole:
    x: float
    y: float
    drill_mm: float
    ref: str


@dataclass(frozen=True)
class _FootprintGeom:
    ref: str
    value: str
    footprint: str
    x: float
    y: float
    angle_deg: float
    # (abs_x, abs_y, w, h, net, pad_number)
    smd_pads: tuple[tuple[float, float, float, float, str, str], ...]


@dataclass(frozen=True)
class _ViaGeom:
    x: float
    y: float
    size_mm: float
    drill_mm: float
    net_name: str


def _extract_balanced_blocks(text: str, marker: str) -> list[str]:
    blocks: list[str] = []
    pos = 0
    n = len(text)
    while True:
        start = text.find(marker, pos)
        if start == -1:
            break
        depth = 0
        idx = start
        while idx < n:
            ch = text[idx]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    blocks.append(text[start : idx + 1])
                    pos = idx + 1
                    break
            idx += 1
        else:
            break
    return blocks


def _point_to_segment_dist(px: float, py: float, seg: _EdgeSeg) -> float:
    dx = seg.x2 - seg.x1
    dy = seg.y2 - seg.y1
    len_sq = dx * dx + dy * dy
    if len_sq < 1e-12:
        return math.hypot(px - seg.x1, py - seg.y1)
    t = max(0.0, min(1.0, ((px - seg.x1) * dx + (py - seg.y1) * dy) / len_sq))
    proj_x = seg.x1 + t * dx
    proj_y = seg.y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _extract_package_code(footprint: str) -> str | None:
    m = re.search(r"\b(0201|0402|0603|0805|1206|1210|1812|2220)\b", footprint)
    if m:
        return m.group(1)
    m2 = re.search(r"_(0201|0402|0603|0805|1206|1210|1812|2220)_", footprint)
    return m2.group(1) if m2 else None


def _parse_pcb_geometry(
    pcb_path: Path,
    min_hole_drill_mm: float,
) -> tuple[list[_EdgeSeg], list[_Hole], list[_FootprintGeom], list[_ViaGeom], int, float | None]:
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    _net_id_map = build_net_id_map(text)
    edges: list[_EdgeSeg] = []
    holes: list[_Hole] = []
    footprints: list[_FootprintGeom] = []
    vias: list[_ViaGeom] = []
    fiducial_count = 0

    sm_m = re.search(r"\(solder_mask_min_width\s+([0-9.]+)\)", text)
    solder_mask_min_mm = float(sm_m.group(1)) if sm_m else None

    for blk in _extract_balanced_blocks(text, "(gr_line"):
        if '"Edge.Cuts"' not in blk and "Edge.Cuts" not in blk:
            continue
        s_m = re.search(r"\(start\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        e_m = re.search(r"\(end\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        if s_m and e_m:
            edges.append(
                _EdgeSeg(float(s_m.group(1)), float(s_m.group(2)), float(e_m.group(1)), float(e_m.group(2)))
            )

    for blk in _extract_balanced_blocks(text, "(gr_rect"):
        if '"Edge.Cuts"' not in blk and "Edge.Cuts" not in blk:
            continue
        s_m = re.search(r"\(start\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        e_m = re.search(r"\(end\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        if s_m and e_m:
            x1, y1 = float(s_m.group(1)), float(s_m.group(2))
            x2, y2 = float(e_m.group(1)), float(e_m.group(2))
            edges.extend(
                [
                    _EdgeSeg(x1, y1, x2, y1),
                    _EdgeSeg(x2, y1, x2, y2),
                    _EdgeSeg(x2, y2, x1, y2),
                    _EdgeSeg(x1, y2, x1, y1),
                ]
            )

    for blk in _extract_balanced_blocks(text, "(via"):
        at_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        sz_m = re.search(r"\(size\s+([0-9.]+)\)", blk)
        dr_m = re.search(r"\(drill\s+([0-9.]+)\)", blk)
        via_net = resolve_net_name(blk, _net_id_map) or ""
        if at_m and sz_m and dr_m:
            vias.append(
                _ViaGeom(
                    x=float(at_m.group(1)),
                    y=float(at_m.group(2)),
                    size_mm=float(sz_m.group(1)),
                    drill_mm=float(dr_m.group(1)),
                    net_name=via_net,
                )
            )

    for blk in _extract_balanced_blocks(text, "(footprint"):
        fp_m = re.search(r'\(footprint\s+"([^"]+)"', blk)
        at_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)", blk)
        ref_m = re.search(r'\((?:property\s+"Reference"|fp_text\s+reference)\s+"([^"]+)"', blk)
        val_m = re.search(r'\((?:property\s+"Value"|fp_text\s+value)\s+"([^"]+)"', blk)
        if not at_m:
            continue
        fp_name = fp_m.group(1) if fp_m else ""
        ref = ref_m.group(1) if ref_m else ""
        val = val_m.group(1) if val_m else ""
        fx, fy = float(at_m.group(1)), float(at_m.group(2))
        fang = float(at_m.group(3)) if at_m.group(3) else 0.0

        if "FIDUCIAL" in fp_name.upper() or ref.upper().startswith("FID"):
            fiducial_count += 1

        smd_pads: list[tuple[float, float, float, float, str, str]] = []
        for pad_blk in _extract_balanced_blocks(blk, "(pad"):
            pnum_m = re.search(r'\(pad\s+"([^"]*)"', pad_blk)
            pat_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)", pad_blk)
            psz_m = re.search(r"\(size\s+([0-9.]+)\s+([0-9.]+)\)", pad_blk)
            pdr_m = re.search(r"\(drill\s+([0-9.]+)", pad_blk)
            pad_net = resolve_net_name(pad_blk, _net_id_map) or ""
            px = fx + (float(pat_m.group(1)) if pat_m else 0.0)
            py = fy + (float(pat_m.group(2)) if pat_m else 0.0)
            if "np_thru_hole" in pad_blk or "thru_hole" in pad_blk:
                drill = float(pdr_m.group(1)) if pdr_m else 0.0
                if drill >= min_hole_drill_mm or "MOUNTINGHOLE" in fp_name.upper() or ref.upper().startswith("H"):
                    holes.append(_Hole(x=px, y=py, drill_mm=drill, ref=ref or fp_name))
            elif " smd " in pad_blk and psz_m:
                smd_pads.append(
                    (
                        px,
                        py,
                        float(psz_m.group(1)),
                        float(psz_m.group(2)),
                        pad_net,
                        pnum_m.group(1) if pnum_m else "",
                    )
                )

        footprints.append(
            _FootprintGeom(
                ref=ref,
                value=val,
                footprint=fp_name,
                x=fx,
                y=fy,
                angle_deg=fang,
                smd_pads=tuple(smd_pads),
            )
        )

    return edges, holes, footprints, vias, fiducial_count, solder_mask_min_mm


_THERMAL_PAD_NAMES = {"EP", "TH", "THERMAL", "PAD", "EPAD", "TAB", "DAP"}
_THERMAL_MIN_AREA_MM2 = 4.0
_THERMAL_MIN_SIDE_MM = 1.8


def _thermal_pad_indices(fp: _FootprintGeom) -> set[int]:
    """Indices of SMD pads that qualify as a central exposed thermal pad (IPC-7093).

    A pad qualifies only if it is clearly the heat-sinking pad of a power package:
    either explicitly named (EP / THERMAL / TAB / DAP, or a number above the signal
    pin count), or it is the single largest pad, is big in both axes, and sits near
    the footprint origin while the part has other, much smaller pads.
    """
    pads = fp.smd_pads
    if not pads:
        return set()

    exempt: set[int] = set()
    areas = [pw * ph for _x, _y, pw, ph, _n, _num in pads]
    max_area = max(areas)

    for idx, (_px, _py, _pw, _ph, _net, num) in enumerate(pads):
        if num.strip().upper() in _THERMAL_PAD_NAMES:
            exempt.add(idx)

    if exempt:
        return exempt

    if len(pads) < 3:
        return exempt

    # Largest pad, provided it genuinely dominates the signal pads of the package.
    signal_areas = sorted(areas)[:-1]
    median_signal = signal_areas[len(signal_areas) // 2] if signal_areas else 0.0
    best = areas.index(max_area)
    px, py, pw, ph, _net, _num = pads[best]
    centred = abs(px - fp.x) <= max(pw, 1.5) and abs(py - fp.y) <= max(ph, 1.5)
    if (
        max_area >= _THERMAL_MIN_AREA_MM2
        and min(pw, ph) >= _THERMAL_MIN_SIDE_MM
        and median_signal > 0.0
        and max_area >= 4.0 * median_signal
        and centred
    ):
        exempt.add(best)
    return exempt


def run_dfx_yield_gate(
    pcb_path: Path,
    profile: MissionProfile,
    *,
    stage: str = "evt",
    coverage: dict | None = None,
) -> list[DfxFinding]:
    """Run Domain 16 Apple/Tier-1 DfX checks on a .kicad_pcb (strictly read-only).

    ``coverage`` is filled in place with the real number of geometry items inspected.
    """
    policy = profile.policy_for_stage(stage)
    dfx = profile.dfx_tier1
    blocking = policy.dfx_block

    min_pkg = str(dfx.get("mlcc_min_package_keepout", "0805"))
    min_pkg_rank = _PKG_ORDER.get(min_pkg, 4)
    keepout_mm = float(dfx["mlcc_edge_and_m3_keepout_mm"])
    parallel_warn_mm = float(dfx.get("mlcc_parallel_warn_mm", keepout_mm + 2.0))
    min_hole_drill = float(dfx.get("mounting_hole_min_drill_mm", 2.5))
    allow_vippo = bool(dfx.get("allow_vippo", False))
    min_fiducials = int(dfx.get("min_fiducials", 3))
    sm_min_um = float(dfx["solder_mask_dam_min_um"])
    annular_ext_min_mm = float(dfx["annular_ring_ext_min_um"]) / 1000.0

    edges, holes, footprints, vias, fiducial_count, sm_min_mm = _parse_pcb_geometry(
        pcb_path, min_hole_drill
    )
    findings: list[DfxFinding] = []

    # 1. MLCC mechanical stress near Edge.Cuts and mounting holes
    for fp in footprints:
        if not fp.ref.upper().startswith("C"):
            continue
        pkg = _extract_package_code(fp.footprint)
        if pkg is None or _PKG_ORDER.get(pkg, 0) < min_pkg_rank:
            continue

        # Check distance to mounting holes
        for hole in holes:
            dist_center = math.hypot(fp.x - hole.x, fp.y - hole.y)
            dist_edge = max(0.0, dist_center - (hole.drill_mm / 2.0))
            if dist_edge < keepout_mm:
                findings.append(
                    DfxFinding(
                        severity="P0" if blocking else "P1",
                        gate="G5_DFX_YIELD_MECHANICAL",
                        code="DFX_MLCC_STRESS_HOLE",
                        message=(
                            f"MLCC {fp.ref} ({pkg}) at ({fp.x:.2f}, {fp.y:.2f}) mm is "
                            f"{dist_edge:.2f} mm from mounting hole {hole.ref} (< {keepout_mm:.1f} mm limit)."
                        ),
                        standard="D16 / Apple DfX - MLCC Mechanical Flex Stress",
                        blocking=blocking,
                        location=f"{fp.ref} ({fp.x:.2f}, {fp.y:.2f})",
                    )
                )

        # Check distance to Edge.Cuts
        if edges:
            min_edge_dist = min(_point_to_segment_dist(fp.x, fp.y, seg) for seg in edges)
            if min_edge_dist < keepout_mm:
                findings.append(
                    DfxFinding(
                        severity="P0" if blocking else "P1",
                        gate="G5_DFX_YIELD_MECHANICAL",
                        code="DFX_MLCC_STRESS_EDGE",
                        message=(
                            f"MLCC {fp.ref} ({pkg}) at ({fp.x:.2f}, {fp.y:.2f}) mm is "
                            f"{min_edge_dist:.2f} mm from Edge.Cuts (< {keepout_mm:.1f} mm limit)."
                        ),
                        standard="D16 / Apple DfX - MLCC Board Edge Stress",
                        blocking=blocking,
                        location=f"{fp.ref} ({fp.x:.2f}, {fp.y:.2f})",
                    )
                )
            elif min_edge_dist < parallel_warn_mm:
                findings.append(
                    DfxFinding(
                        severity="P1",
                        gate="G5_DFX_YIELD_MECHANICAL",
                        code="DFX_MLCC_NEAR_EDGE_ORIENTATION",
                        message=(
                            f"MLCC {fp.ref} ({pkg}) at ({fp.x:.2f}, {fp.y:.2f}) mm is within "
                            f"{min_edge_dist:.2f} mm of Edge.Cuts; verify perpendicular orientation to flex axis."
                        ),
                        standard="D16 / Apple DfX - MLCC Orientation",
                        blocking=False,
                        location=f"{fp.ref} ({fp.x:.2f}, {fp.y:.2f})",
                    )
                )

    # 2. Via-in-Pad (VIPPO) check — IPC-4761 Type VII.
    # Only deliberate thermal vias in a central exposed thermal pad (QFN/DPAK/regulator
    # EP) are exempt. Every via landing on a signal or passive SMD pad stays blocking
    # while `vippo_ipc4761_type_vii` is false, because those cannot be reliably filled
    # and capped on a standard, low-cost 4-layer process.
    if not allow_vippo:
        for fp in footprints:
            exempt = _thermal_pad_indices(fp)
            for idx, (px, py, pw, ph, _net, _num) in enumerate(fp.smd_pads):
                if idx in exempt:
                    continue
                for v in vias:
                    if abs(v.x - px) <= (pw / 2.0) and abs(v.y - py) <= (ph / 2.0):
                        findings.append(
                            DfxFinding(
                                severity="P0" if blocking else "P1",
                                gate="G5_DFX_YIELD_MECHANICAL",
                                code="DFX_VIPPO_FORBIDDEN",
                                message=(
                                    f"Via at ({v.x:.2f}, {v.y:.2f}) falls inside signal/passive SMD "
                                    f"pad '{_num or idx + 1}' of {fp.ref} without VIPPO enabled in profile."
                                ),
                                standard="D16 / IPC-4761 Type VII VIPPO",
                                blocking=blocking,
                                location=f"{fp.ref} ({v.x:.2f}, {v.y:.2f})",
                            )
                        )

    # 3. Class 3 Annular Ring on vias
    for v in vias:
        annular_mm = (v.size_mm - v.drill_mm) / 2.0
        if annular_mm + 1e-6 < annular_ext_min_mm:
            findings.append(
                DfxFinding(
                    severity="P0" if blocking else "P1",
                    gate="G5_DFX_YIELD_MECHANICAL",
                    code="DFX_ANNULAR_RING_VIOLATION",
                    message=(
                        f"Via at ({v.x:.2f}, {v.y:.2f}) has annular ring {annular_mm * 1000:.1f} um "
                        f"< {annular_ext_min_mm * 1000:.1f} um Class 3 minimum."
                    ),
                    standard="D16 / IPC-6012 Class 3 Annular Ring",
                    blocking=blocking,
                    location=f"({v.x:.2f}, {v.y:.2f})",
                )
            )

    # 4. Solder mask dam & fiducials (dvt/pvt)
    if sm_min_mm is not None and (sm_min_mm * 1000.0) + 1e-6 < sm_min_um:
        findings.append(
            DfxFinding(
                severity="P0" if blocking else "P1",
                gate="G5_DFX_YIELD_MECHANICAL",
                code="DFX_SOLDER_MASK_DAM",
                message=(
                    f"Board solder_mask_min_width={sm_min_mm * 1000:.1f} um "
                    f"< {sm_min_um:.1f} um profile minimum."
                ),
                standard="D16 / Solder Mask Dam Yield",
                blocking=blocking,
                location="board_setup",
            )
        )

    if stage.lower() in ("dvt", "pvt") and footprints and fiducial_count < min_fiducials:
        findings.append(
            DfxFinding(
                severity="P1",
                gate="G5_DFX_YIELD_MECHANICAL",
                code="DFX_MISSING_FIDUCIALS",
                message=(
                    f"Found {fiducial_count} global fiducial(s); {min_fiducials} recommended for SMT assembly."
                ),
                standard="D16 / SMT Pick-and-Place Fiducials",
                blocking=False,
                location="board_global",
            )
        )

    if coverage is not None:
        smd_pads = sum(len(f.smd_pads) for f in footprints)
        coverage.update(
            {
                "items_checked": len(footprints) + len(vias) + len(holes) + len(edges),
                "coverage_details": {
                    "footprints_checked": len(footprints),
                    "pads_checked": smd_pads,
                    "vias_checked": len(vias),
                    "mounting_holes_checked": len(holes),
                    "edge_segments_checked": len(edges),
                    "fiducials_found": fiducial_count,
                    "solder_mask_min_mm": sm_min_mm,
                    "vippo_allowed": allow_vippo,
                },
            }
        )

    return findings
