"""Safe pre-route locked plane fanout respecting RuleAreas and island removal."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

ISLAND_REMOVAL_MODE_ALWAYS = "always"


@dataclass(frozen=True)
class RectRuleArea:
    """Rectangular copper/via keepout region in millimeters."""

    xmin_mm: float
    ymin_mm: float
    xmax_mm: float
    ymax_mm: float
    forbid_vias: bool = True

    def contains(self, x_mm: float, y_mm: float, margin_mm: float = 0.0) -> bool:
        return (
            (self.xmin_mm - margin_mm) <= x_mm <= (self.xmax_mm + margin_mm)
            and (self.ymin_mm - margin_mm) <= y_mm <= (self.ymax_mm + margin_mm)
        )


@dataclass(frozen=True)
class FanoutVia:
    """Pre-route locked fanout via connecting an SMD pad to an internal plane."""

    net: str
    x_mm: float
    y_mm: float
    diameter_mm: float = 0.60
    drill_mm: float = 0.30
    locked: bool = True


def plan_safe_plane_fanout(
    pad_xy_mm: tuple[float, float],
    net: str,
    rule_areas: Sequence[RectRuleArea] = (),
    offset_mm: float = 1.0,
    via_diameter_mm: float = 0.60,
    via_drill_mm: float = 0.30,
    clearance_mm: float = 0.25,
) -> FanoutVia | None:
    """Find the first collision-free locked fanout via around a pad."""
    px, py = pad_xy_mm
    radius_margin = (via_diameter_mm / 2.0) + clearance_mm
    candidates = [
        (px + offset_mm, py),
        (px - offset_mm, py),
        (px, py + offset_mm),
        (px, py - offset_mm),
    ]
    for cx, cy in candidates:
        blocked = any(
            area.forbid_vias and area.contains(cx, cy, margin_mm=radius_margin)
            for area in rule_areas
        )
        if not blocked:
            return FanoutVia(
                net=net,
                x_mm=round(cx, 4),
                y_mm=round(cy, 4),
                diameter_mm=via_diameter_mm,
                drill_mm=via_drill_mm,
                locked=True,
            )
    return None


def zone_fill_policy(domain: str) -> dict[str, object]:
    """Return deterministic KiCad zone-fill policy with island removal enabled."""
    clearance_map = {"GND": 0.22, "Power_LV": 0.26, "Power_HV": 0.52}
    return {
        "domain": domain,
        "local_clearance_mm": clearance_map.get(domain, 0.22),
        "min_thickness_mm": 0.15,
        "island_removal_mode": ISLAND_REMOVAL_MODE_ALWAYS,
    }
