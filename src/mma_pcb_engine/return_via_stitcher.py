"""Automatic GND Return Via Stitcher (post-FreeRouting, pre-zone-refill).

Inspects all layer-transition vias on critical/high-speed nets (CAN*, SPI*, PWM*,
CLK*, SCK*, SWD*, USB*, ETH* or profile-defined prefixes), finds the nearest
collision-free point within `max_distance_mm` (default 1.3 mm), and inserts a
Class-3 GND return via (0.65 mm pad / 0.30 mm drill -> 175 um annular ring).
"""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from mma_pcb_engine.dfx_yield_gate import (
    _EdgeSeg,
    _parse_pcb_geometry,
    _point_to_segment_dist,
)
from mma_pcb_engine.kicad_net_syntax import build_net_id_map, resolve_net_name

if TYPE_CHECKING:
    from mma_pcb_engine.profile_loader import MissionProfile

DEFAULT_CRITICAL_PREFIXES: tuple[str, ...] = (
    "CAN",
    "SPI",
    "PWM",
    "CLK",
    "SCK",
    "SWD",
    "USB",
    "ETH",
)


@dataclass(frozen=True)
class StitchedVia:
    """Metadata for an inserted GND return stitching via."""

    x: float
    y: float
    for_net: str
    for_via_x: float
    for_via_y: float
    distance_mm: float
    size_mm: float
    drill_mm: float


@dataclass(frozen=True)
class ReturnViaStitchReport:
    """Summary of automatic GND return via stitching."""

    critical_vias_checked: int
    already_stitched: int
    stitched_count: int
    unresolved_count: int
    inserted_vias: tuple[StitchedVia, ...]


@dataclass(frozen=True)
class _Seg:
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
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


def _point_to_seg_dist(px: float, py: float, seg: _Seg) -> float:
    dx = seg.x2 - seg.x1
    dy = seg.y2 - seg.y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - seg.x1, py - seg.y1)
    t = max(0.0, min(1.0, ((px - seg.x1) * dx + (py - seg.y1) * dy) / l2))
    return math.hypot(px - (seg.x1 + t * dx), py - (seg.y1 + t * dy))


def _point_inside_board(px: float, py: float, edges: list[_EdgeSeg]) -> bool:
    if not edges:
        return True
    xs = [e.x1 for e in edges] + [e.x2 for e in edges]
    ys = [e.y1 for e in edges] + [e.y2 for e in edges]
    return (min(xs) <= px <= max(xs)) and (min(ys) <= py <= max(ys))


def _find_gnd_net_id(id_to_net: dict[int, str], gnd_net_name: str = "GND") -> int | None:
    for nid, name in id_to_net.items():
        if name.upper() == gnd_net_name.upper():
            return nid
    for nid, name in id_to_net.items():
        if "GND" in name.upper():
            return nid
    return None


def stitch_return_vias(
    pcb_path: str | Path,
    *,
    output_path: str | Path | None = None,
    profile: MissionProfile | None = None,
    critical_prefixes: Sequence[str] | None = None,
    max_distance_mm: float = 1.30,
    via_size_mm: float = 0.65,
    via_drill_mm: float = 0.30,
    clearance_mm: float = 0.22,
    edge_clearance_mm: float = 0.50,
    gnd_net_name: str = "GND",
) -> ReturnViaStitchReport:
    """Insert collision-free Class-3 GND return vias next to critical signal vias."""
    src = Path(pcb_path)
    dst = Path(output_path) if output_path else src
    text = src.read_text(encoding="utf-8")
    id_to_net = build_net_id_map(text)

    if critical_prefixes is not None:
        prefixes = tuple(p.upper() for p in critical_prefixes)
    elif profile is not None:
        prefixes = tuple(
            str(p).upper()
            for p in profile.dfx_tier1.get("critical_net_prefixes", DEFAULT_CRITICAL_PREFIXES)
        )
    else:
        prefixes = DEFAULT_CRITICAL_PREFIXES

    gnd_net_id = _find_gnd_net_id(id_to_net, gnd_net_name=gnd_net_name)
    if gnd_net_id is not None:
        gnd_net_expr = f"(net {gnd_net_id})"
    elif f'(net "{gnd_net_name}")' in text or f"(net {gnd_net_name})" in text:
        gnd_net_expr = f'(net "{gnd_net_name}")'
    else:
        return ReturnViaStitchReport(0, 0, 0, 0, ())

    edges, holes, footprints, vias, _fids, _sm = _parse_pcb_geometry(src, 2.5)

    # Parse all copper segments for clearance checks
    segments: list[_Seg] = []
    for blk in _extract_balanced(text, "(segment"):
        s_m = re.search(r"\(start\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        e_m = re.search(r"\(end\s+([-0-9.]+)\s+([-0-9.]+)\)", blk)
        w_m = re.search(r"\(width\s+([0-9.]+)\)", blk)
        n_name = resolve_net_name(blk, id_to_net) or ""
        if s_m and e_m and w_m:
            segments.append(
                _Seg(
                    float(s_m.group(1)),
                    float(s_m.group(2)),
                    float(e_m.group(1)),
                    float(e_m.group(2)),
                    float(w_m.group(1)),
                    n_name,
                )
            )

    # All pads (SMD + THT)
    all_pads: list[tuple[float, float, float, float, str]] = []
    for fp in footprints:
        for px, py, pw, ph, net, _num in fp.smd_pads:
            all_pads.append((px, py, pw, ph, net))

    gnd_via_coords: list[tuple[float, float]] = [
        (v.x, v.y) for v in vias if "GND" in v.net_name.upper()
    ]
    all_via_geom: list[tuple[float, float, float]] = [
        (v.x, v.y, v.size_mm) for v in vias
    ]

    via_r = via_size_mm / 2.0
    crit_checked = 0
    already_stitched = 0
    unresolved = 0
    inserted: list[StitchedVia] = []

    def _is_clear(cx: float, cy: float) -> bool:
        if not _point_inside_board(cx, cy, edges):
            return False
        for seg_edge in edges:
            if _point_to_segment_dist(cx, cy, seg_edge) < (via_r + edge_clearance_mm):
                return False
        for vx, vy, vsz in all_via_geom:
            if math.hypot(cx - vx, cy - vy) < (via_r + vsz / 2.0 + clearance_mm):
                return False
        for px, py, pw, ph, _pnet in all_pads:
            if abs(cx - px) < (pw / 2.0 + via_r + clearance_mm) and abs(cy - py) < (
                ph / 2.0 + via_r + clearance_mm
            ):
                return False
        for h in holes:
            if math.hypot(cx - h.x, cy - h.y) < (h.drill_mm / 2.0 + via_r + clearance_mm):
                return False
        for seg in segments:
            if "GND" in seg.net_name.upper():
                continue
            if _point_to_seg_dist(cx, cy, seg) < (seg.width / 2.0 + via_r + clearance_mm):
                return False
        return True

    radii = [
        round(r, 3)
        for r in (
            via_size_mm + clearance_mm + 0.05,
            0.95,
            1.05,
            1.15,
            1.25,
            max_distance_mm,
        )
        if r <= max_distance_mm + 1e-6
    ]
    radii = sorted(set(radii))

    for v in vias:
        if not v.net_name.upper().startswith(prefixes):
            continue
        crit_checked += 1
        if any(math.hypot(v.x - gx, v.y - gy) <= max_distance_mm for gx, gy in gnd_via_coords):
            already_stitched += 1
            continue

        best: tuple[float, float, float] | None = None
        for r in radii:
            for step in range(24):
                ang = (2.0 * math.pi * step) / 24.0
                cx = round(v.x + r * math.cos(ang), 4)
                cy = round(v.y + r * math.sin(ang), 4)
                if _is_clear(cx, cy):
                    best = (cx, cy, math.hypot(cx - v.x, cy - v.y))
                    break
            if best is not None:
                break

        if best is not None:
            cx, cy, dist = best
            gnd_via_coords.append((cx, cy))
            all_via_geom.append((cx, cy, via_size_mm))
            inserted.append(
                StitchedVia(
                    x=cx,
                    y=cy,
                    for_net=v.net_name,
                    for_via_x=v.x,
                    for_via_y=v.y,
                    distance_mm=round(dist, 4),
                    size_mm=via_size_mm,
                    drill_mm=via_drill_mm,
                )
            )
        else:
            unresolved += 1

    if inserted:
        via_blocks = [
            (
                f'  (via (at {sv.x:.4f} {sv.y:.4f}) (size {sv.size_mm:.3f}) '
                f'(drill {sv.drill_mm:.3f}) (layers "F.Cu" "B.Cu") '
                f'{gnd_net_expr} (uuid "{uuid.uuid4()}"))'
            )
            for sv in inserted
        ]
        close_idx = text.rfind(")")
        if close_idx != -1:
            patched = text[:close_idx] + "\n" + "\n".join(via_blocks) + "\n)\n"
            dst.write_text(patched, encoding="utf-8", newline="\n")

    return ReturnViaStitchReport(
        critical_vias_checked=crit_checked,
        already_stitched=already_stitched,
        stitched_count=len(inserted),
        unresolved_count=unresolved,
        inserted_vias=tuple(inserted),
    )
