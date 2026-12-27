"""Gate G6: EMC, ESD Zero-Stub, Return Via Stitching & Isolation Moat gate (Domains 4 & 17)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from mma_pcb_engine.kicad_net_syntax import build_net_id_map, resolve_net_name
from mma_pcb_engine.profile_loader import MissionProfile


@dataclass(frozen=True)
class EmcFinding:
    """Structured finding emitted by Gate G6 (EMC / ESD / Isolation)."""

    severity: str  # "P0" | "P1" | "P2"
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class _Seg:
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    layer: str
    net_name: str


@dataclass(frozen=True)
class _Via:
    x: float
    y: float
    net_name: str


@dataclass(frozen=True)
class _PadPos:
    ref: str
    value: str
    x: float
    y: float
    net_name: str


def _extract_balanced(text: str, marker: str) -> list[str]:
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


def _segments_intersect(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float
) -> bool:
    def _ccw(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> float:
        return (ry - py) * (qx - px) - (qy - py) * (rx - px)

    d1 = _ccw(ax, ay, bx, by, cx, cy)
    d2 = _ccw(ax, ay, bx, by, dx, dy)
    d3 = _ccw(cx, cy, dx, dy, ax, ay)
    d4 = _ccw(cx, cy, dx, dy, bx, by)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _point_in_poly(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _seg_crosses_poly(seg: _Seg, poly: list[tuple[float, float]]) -> bool:
    if _point_in_poly(seg.x1, seg.y1, poly) or _point_in_poly(seg.x2, seg.y2, poly):
        return True
    n = len(poly)
    for i in range(n):
        x3, y3 = poly[i]
        x4, y4 = poly[(i + 1) % n]
        if _segments_intersect(seg.x1, seg.y1, seg.x2, seg.y2, x3, y3, x4, y4):
            return True
    return False


def _point_to_seg_dist(px: float, py: float, seg: _Seg) -> float:
    dx = seg.x2 - seg.x1
    dy = seg.y2 - seg.y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - seg.x1, py - seg.y1)
    t = max(0.0, min(1.0, ((px - seg.x1) * dx + (py - seg.y1) * dy) / l2))
    return math.hypot(px - (seg.x1 + t * dx), py - (seg.y1 + t * dy))


def run_emc_esd_gate(
    pcb_path: Path,
    profile: MissionProfile,
    *,
    stage: str = "evt",
    coverage: dict | None = None,
) -> list[EmcFinding]:
    """Run Domains 4 & 17 EMC/ESD/Via-Stitching/Isolation Moat checks (read-only).

    ``coverage`` is filled in place with the real number of items inspected.
    """
    policy = profile.policy_for_stage(stage)
    dfx = profile.dfx_tier1
    blocking = policy.emc_esd_block
    stage_l = stage.strip().lower()

    esd_stub_max_mm = float(dfx["esd_zero_stub_max_mm"])
    stitch_max_mm = float(dfx["return_via_stitch_max_mm"])
    crit_prefixes = tuple(
        str(p).upper()
        for p in dfx.get("critical_net_prefixes", ["CAN", "USB", "SPI", "CLK", "SCK", "PWM", "SWD", "ETH"])
    )

    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    id_to_net = build_net_id_map(text)

    segments: list[_Seg] = []
    for blk in _extract_balanced(text, "(segment"):
        s_m = re.search(r"\(start\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        e_m = re.search(r"\(end\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        w_m = re.search(r"\(width\s+([0-9.]+)\)", blk)
        l_m = re.search(r'\(layer\s+"?([^"\s)]+)"?\)', blk)
        n_name = resolve_net_name(blk, id_to_net)
        if s_m and e_m and w_m and l_m and n_name:
            segments.append(
                _Seg(
                    float(s_m.group(1)),
                    float(s_m.group(2)),
                    float(e_m.group(1)),
                    float(e_m.group(2)),
                    float(w_m.group(1)),
                    l_m.group(1),
                    n_name,
                )
            )

    vias: list[_Via] = []
    for blk in _extract_balanced(text, "(via"):
        at_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        n_name = resolve_net_name(blk, id_to_net)
        if at_m and n_name:
            vias.append(_Via(float(at_m.group(1)), float(at_m.group(2)), n_name))

    pads: list[_PadPos] = []
    for blk in _extract_balanced(text, "(footprint"):
        at_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)", blk)
        ref_m = re.search(r'\((?:property\s+"Reference"|fp_text\s+reference)\s+"([^"]+)"', blk)
        val_m = re.search(r'\((?:property\s+"Value"|fp_text\s+value)\s+"([^"]+)"', blk)
        if not (at_m and ref_m):
            continue
        fx, fy = float(at_m.group(1)), float(at_m.group(2))
        ref = ref_m.group(1)
        val = val_m.group(1) if val_m else ""
        for pblk in _extract_balanced(blk, "(pad"):
            pat_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)", pblk)
            pnet_name = resolve_net_name(pblk, id_to_net)
            if pnet_name:
                px = fx + (float(pat_m.group(1)) if pat_m else 0.0)
                py = fy + (float(pat_m.group(2)) if pat_m else 0.0)
                pads.append(_PadPos(ref=ref, value=val, x=px, y=py, net_name=pnet_name))

    # Extract keepout / isolation moat polygons
    keepout_polys: list[list[tuple[float, float]]] = []
    for blk in _extract_balanced(text, "(zone"):
        if "(keepout" not in blk:
            continue
        pts = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r"\(xy\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)]
        if len(pts) >= 3:
            keepout_polys.append(pts)

    findings: list[EmcFinding] = []

    # 1. ESD Zero-Stub rule on external connectors (J*, P*, CON*)
    pads_by_net: dict[str, list[_PadPos]] = {}
    for p in pads:
        pads_by_net.setdefault(p.net_name, []).append(p)

    for net_name, net_pads in pads_by_net.items():
        if "GND" in net_name.upper():
            continue
        conns = [p for p in net_pads if p.ref.upper().startswith(("J", "P", "CON"))]
        tvss = [
            p
            for p in net_pads
            if p.ref.upper().startswith(("D", "TVS", "ESD")) or "TVS" in p.value.upper() or "ESD" in p.value.upper()
        ]
        ics = [p for p in net_pads if p.ref.upper().startswith("U")]
        if not (conns and tvss and ics):
            continue
        conn = conns[0]
        tvs = tvss[0]
        ic = ics[0]
        # Main line vector from connector to IC; perpendicular distance of TVS is stub length
        main_seg = _Seg(conn.x, conn.y, ic.x, ic.y, 0.2, "F.Cu", 0)
        stub_len = _point_to_seg_dist(tvs.x, tvs.y, main_seg)
        dist_conn_tvs = math.hypot(tvs.x - conn.x, tvs.y - conn.y)
        dist_conn_ic = math.hypot(ic.x - conn.x, ic.y - conn.y)
        tvs_after_ic = dist_conn_tvs > dist_conn_ic + 0.5
        if stub_len > esd_stub_max_mm or tvs_after_ic:
            findings.append(
                EmcFinding(
                    severity="P0" if blocking else "P1",
                    gate="G6_EMC_ESD_ISOLATION",
                    code="EMC_ESD_STUB_VIOLATION",
                    message=(
                        f"Net '{net_name}': ESD/TVS {tvs.ref} stub={stub_len:.2f} mm "
                        f"(limit {esd_stub_max_mm:.1f} mm, after_ic={tvs_after_ic}) between {conn.ref} and {ic.ref}."
                    ),
                    standard="D17 / ESD Zero-Stub Flow-Through Routing",
                    blocking=blocking,
                    location=f"{tvs.ref} ({tvs.x:.2f}, {tvs.y:.2f})",
                )
            )

    # 2. Return Via Stitching for critical/high-speed nets
    gnd_vias = [v for v in vias if "GND" in v.net_name.upper()]
    for v in vias:
        net_name = v.net_name
        if not net_name.upper().startswith(crit_prefixes):
            continue
        has_stitch = any(math.hypot(v.x - gv.x, v.y - gv.y) <= stitch_max_mm for gv in gnd_vias)
        if not has_stitch:
            is_blk = blocking and stage_l in ("dvt", "pvt")
            findings.append(
                EmcFinding(
                    severity="P0" if is_blk else "P1",
                    gate="G6_EMC_ESD_ISOLATION",
                    code="EMC_MISSING_RETURN_VIA",
                    message=(
                        f"Critical net '{net_name}' layer-transition via at ({v.x:.2f}, {v.y:.2f}) mm "
                        f"has no GND return stitching via within {stitch_max_mm:.1f} mm."
                    ),
                    standard="D17 / Return Path Continuity & Via Stitching",
                    blocking=is_blk,
                    location=f"{net_name} ({v.x:.2f}, {v.y:.2f})",
                )
            )

    # 3. Isolation moat / keepout crossing
    for seg in segments:
        net_name = seg.net_name
        for poly in keepout_polys:
            if _seg_crosses_poly(seg, poly):
                findings.append(
                    EmcFinding(
                        severity="P0" if blocking else "P1",
                        gate="G6_EMC_ESD_ISOLATION",
                        code="EMC_ISOLATION_MOAT_CROSSING",
                        message=(
                            f"Trace on net '{net_name}' ({seg.layer}) from ({seg.x1:.2f}, {seg.y1:.2f}) to "
                            f"({seg.x2:.2f}, {seg.y2:.2f}) crosses galvanic isolation keepout/moat."
                        ),
                        standard="D4/D17 / Galvanic Isolation Barrier Integrity",
                        blocking=blocking,
                        location=f"{net_name} ({seg.x1:.2f}, {seg.y1:.2f})",
                    )
                )
                break

    if coverage is not None:
        coverage.update(
            {
                "items_checked": len(segments) + len(vias) + len(pads),
                "coverage_details": {
                    "segments_checked": len(segments),
                    "vias_checked": len(vias),
                    "pads_checked": len(pads),
                    "nets_with_pads": len(pads_by_net),
                    "keepout_moats_found": len(keepout_polys),
                    "critical_net_prefixes": list(crit_prefixes),
                },
            }
        )

    return findings
