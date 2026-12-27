"""Heavy-copper (2 oz / 70 A) layout helpers: clustering, clearance segregation,
duplicate SMD pad bridging, and chained locked B.Cu backbone routing.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# Hard IPC/DFM floor in millimeters (never relax below these limits)
IPC_CLEARANCE_FLOOR_MM: dict[str, float] = {
    "GND": 0.22,
    "Power_LV": 0.26,
    "Power_HV": 0.52,
    "Default": 0.20,
}


@dataclass(frozen=True)
class PadPoint:
    """2D pad coordinate with net and reference metadata."""

    ref: str
    pad_number: str
    net: str
    x_mm: float
    y_mm: float
    is_smd: bool = False


@dataclass(frozen=True)
class BackboneSegment:
    """Locked B.Cu copper segment connecting heavy-copper pads."""

    net: str
    start_mm: tuple[float, float]
    end_mm: tuple[float, float]
    width_mm: float = 1.20
    layer: str = "B.Cu"
    locked: bool = True


def segregate_local_clearance_mm(domain: str, requested_mm: float | None = None) -> float:
    """Return segregated zone local_clearance_mm respecting IPC hard floors."""
    floor = IPC_CLEARANCE_FLOOR_MM.get(domain, IPC_CLEARANCE_FLOOR_MM["Default"])
    if requested_mm is None:
        return floor
    return max(floor, float(requested_mm))


def cluster_pads_by_y(
    pads: Sequence[PadPoint],
    max_y_delta_mm: float = 25.0,
) -> list[list[PadPoint]]:
    """Group heavy-copper pads into clusters where consecutive pads satisfy dY <= 25 mm."""
    if not pads:
        return []
    ordered = sorted(pads, key=lambda p: (p.y_mm, p.x_mm))
    clusters: list[list[PadPoint]] = [[ordered[0]]]
    for pad in ordered[1:]:
        if abs(pad.y_mm - clusters[-1][-1].y_mm) <= max_y_delta_mm:
            clusters[-1].append(pad)
        else:
            clusters.append([pad])
    return clusters


def find_duplicate_non_gnd_smd_bridges(
    pads: Iterable[PadPoint],
    gnd_nets: Sequence[str] = ("GND", "AGND", "PGND"),
    width_mm: float = 0.60,
) -> list[BackboneSegment]:
    """Bridge duplicate non-GND SMD pads sharing the same (ref, net) (e.g. DPAK tab + pin 2)."""
    gnd_set = {n.upper() for n in gnd_nets}
    grouped: dict[tuple[str, str], list[PadPoint]] = {}
    for pad in pads:
        if not pad.is_smd or pad.net.upper() in gnd_set or not pad.net:
            continue
        grouped.setdefault((pad.ref, pad.net), []).append(pad)

    bridges: list[BackboneSegment] = []
    for (_ref, net), group in grouped.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda p: (p.x_mm, p.y_mm))
        for a, b in itertools.pairwise(ordered):
            bridges.append(
                BackboneSegment(
                    net=net,
                    start_mm=(a.x_mm, a.y_mm),
                    end_mm=(b.x_mm, b.y_mm),
                    width_mm=width_mm,
                    layer="F.Cu",
                    locked=True,
                )
            )
    return bridges


def build_chained_bcu_backbone(
    pads: Sequence[PadPoint],
    board_bbox_mm: tuple[float, float, float, float] = (0.0, 0.0, 100.0, 80.0),
    edge_margin_mm: float = 2.0,
    width_mm: float = 1.20,
    max_y_delta_mm: float = 25.0,
) -> list[BackboneSegment]:
    """Generate locked orthogonal B.Cu backbone segments for clustered heavy-copper pads."""
    xmin, ymin, xmax, ymax = board_bbox_mm
    safe_xmin = xmin + edge_margin_mm
    safe_xmax = xmax - edge_margin_mm
    safe_ymin = ymin + edge_margin_mm
    safe_ymax = ymax - edge_margin_mm

    def _clamp(x: float, y: float) -> tuple[float, float]:
        return (
            min(max(x, safe_xmin), safe_xmax),
            min(max(y, safe_ymin), safe_ymax),
        )

    segments: list[BackboneSegment] = []
    for cluster in cluster_pads_by_y(pads, max_y_delta_mm=max_y_delta_mm):
        if len(cluster) < 2:
            continue
        # Nearest-neighbor chain inside the cluster
        remaining = list(cluster)
        current = remaining.pop(0)
        while remaining:
            nxt = min(
                remaining,
                key=lambda p: math.hypot(p.x_mm - current.x_mm, p.y_mm - current.y_mm),
            )
            remaining.remove(nxt)
            p1 = _clamp(current.x_mm, current.y_mm)
            p2 = _clamp(nxt.x_mm, nxt.y_mm)
            if abs(p1[0] - p2[0]) < 1e-6 or abs(p1[1] - p2[1]) < 1e-6:
                segments.append(
                    BackboneSegment(
                        net=current.net,
                        start_mm=p1,
                        end_mm=p2,
                        width_mm=width_mm,
                        layer="B.Cu",
                        locked=True,
                    )
                )
            else:
                elbow = _clamp(p2[0], p1[1])
                segments.append(
                    BackboneSegment(
                        net=current.net,
                        start_mm=p1,
                        end_mm=elbow,
                        width_mm=width_mm,
                        layer="B.Cu",
                        locked=True,
                    )
                )
                segments.append(
                    BackboneSegment(
                        net=current.net,
                        start_mm=elbow,
                        end_mm=p2,
                        width_mm=width_mm,
                        layer="B.Cu",
                        locked=True,
                    )
                )
            current = nxt
    return segments
