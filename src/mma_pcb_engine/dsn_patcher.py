"""Specctra DSN patcher for 4-layer 2oz power PCBs.

Capabilities:
1. Protect internal copper planes (In1.Cu, In2.Cu) by converting `(type signal)`
   to `(type power)` so FreeRouting does not slice power/GND planes.
2. Forbid via-in-pad on SMD pads (`(control (via_at_smd off))`) so the router
   produces dog-bone fanout instead of vias the fab cannot fill and cap without
   an IPC-4761 Type VII (VIPPO) process.
3. Preserve native NetClass clearances (`Power_HV`, `Power_LV`) when excluding
   plane-connected pins from ratsnest by creating 1-pin stubs (`__pstub_N`)
   inside the corresponding `(class ...)` blocks.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mma_pcb_engine.dfx_yield_gate import _parse_pcb_geometry, _thermal_pad_indices


@dataclass(frozen=True)
class DsnPatchReport:
    """Summary of transformations applied to a Specctra .dsn file."""

    planes_protected: tuple[str, ...]
    stubs_created: int
    classes_updated: tuple[str, ...]
    via_at_smd: str | None = None
    smd_via_keepouts: int = 0
    padstacks_attach_off: int = 0


@dataclass(frozen=True)
class DogboneFanout:
    """Locked Class-3 dog-bone fanout geometry for an SMD pad."""

    ref: str
    pad_number: str
    net_name: str
    pad_x: float
    pad_y: float
    via_x: float
    via_y: float
    via_size_mm: float
    via_drill_mm: float
    trace_width_mm: float


def protect_internal_planes(
    dsn_text: str,
    plane_layers: Sequence[str] = ("In1.Cu", "In2.Cu"),
) -> tuple[str, list[str]]:
    """Convert `(layer <name> (type signal))` to `(layer <name> (type power))`."""
    protected: list[str] = []
    updated = dsn_text
    for layer in plane_layers:
        pattern = re.compile(
            rf"(\(layer\s+{re.escape(layer)}\s+\(type\s+)signal(\)\s*\))",
            re.IGNORECASE,
        )
        new_text, count = pattern.subn(r"\1power\2", updated)
        if count > 0:
            protected.append(layer)
            updated = new_text
    return updated, protected


def set_via_at_smd(dsn_text: str, allowed: bool = False) -> tuple[str, bool]:
    """Force `(control (via_at_smd on|off))` inside the DSN `(structure ...)` scope.

    FreeRouting defaults to placing a via directly inside an SMD pad when it needs a
    layer change there. On a standard 4-layer process those vias wick solder away
    from the joint and cannot be filled and capped, so every one of them is a
    manufacturing defect unless the fab runs IPC-4761 Type VII. Turning this off
    makes the router escape the pad first and drop the via on open copper.

    Returns ``(patched_text, applied)``.
    """
    value = "on" if allowed else "off"
    existing = re.search(r"\(via_at_smd\s+(on|off)\s*\)", dsn_text, re.IGNORECASE)
    if existing:
        return (
            dsn_text[: existing.start()] + f"(via_at_smd {value})" + dsn_text[existing.end() :],
            True,
        )

    control = re.search(r"\(control\b", dsn_text, re.IGNORECASE)
    if control:
        insert_at = control.end()
        return dsn_text[:insert_at] + f"\n      (via_at_smd {value})" + dsn_text[insert_at:], True

    structure = re.search(r"\(structure\b", dsn_text, re.IGNORECASE)
    if structure:
        insert_at = structure.end()
        block = f"\n    (control\n      (via_at_smd {value})\n    )"
        return dsn_text[:insert_at] + block + dsn_text[insert_at:], True

    return dsn_text, False


def inject_netclass_pin_stubs(
    dsn_text: str,
    excluded_pins_by_class: Mapping[str, Iterable[str]],
    stub_prefix: str = "__pstub_",
) -> tuple[str, int, list[str]]:
    """Create 1-pin stub nets and register them in their native `(class ...)` blocks.

    Args:
        dsn_text: Raw Specctra DSN content.
        excluded_pins_by_class: Mapping of NetClass name (e.g. ``Power_HV``)
            to an iterable of pin references (e.g. ``["K1-1", "J1-2"]``).
        stub_prefix: Prefix for synthetic 1-pin stub net names.

    Returns:
        Tuple of ``(patched_dsn_text, stubs_created, classes_updated)``.
    """
    stub_defs: list[str] = []
    stubs_by_class: dict[str, list[str]] = {}
    counter = 1

    for netclass, pins in excluded_pins_by_class.items():
        pin_list = [p.strip() for p in pins if p and p.strip()]
        if not pin_list:
            continue
        stubs_by_class[netclass] = []
        for pin in pin_list:
            stub_name = f"{stub_prefix}{counter}"
            counter += 1
            stub_defs.append(f"    (net {stub_name} (pins {pin}))")
            stubs_by_class[netclass].append(stub_name)

    if not stub_defs:
        return dsn_text, 0, []

    updated = dsn_text
    network_anchor = re.search(r"\(network\b", updated)
    if network_anchor:
        insert_pos = network_anchor.end()
        stub_block = "\n" + "\n".join(stub_defs)
        updated = updated[:insert_pos] + stub_block + updated[insert_pos:]

    classes_updated: list[str] = []
    for netclass, stub_names in stubs_by_class.items():
        class_pattern = re.compile(
            rf"(\(class\s+{re.escape(netclass)}\b)",
            re.IGNORECASE,
        )
        stub_tokens = " " + " ".join(stub_names)
        new_text, count = class_pattern.subn(rf"\1{stub_tokens}", updated, count=1)
        if count > 0:
            updated = new_text
            classes_updated.append(netclass)

    return updated, len(stub_defs), classes_updated


def _detect_dsn_mm_scale(dsn_text: str) -> float:
    """Return multiplier to convert mm into Specctra DSN coordinate units."""
    m = re.search(r"\(resolution\s+(mm|um|mil|inch)\s+([0-9]+)\)", dsn_text, re.IGNORECASE)
    if not m:
        return 1.0
    unit = m.group(1).lower()
    if unit == "mm":
        return 1.0
    if unit == "um":
        return 1000.0
    if unit == "mil":
        return 1000.0 / 25.4
    if unit == "inch":
        return 1.0 / 25.4
    return 1.0


def inject_smd_via_keepouts(
    dsn_text: str,
    pcb_path: str | Path,
    *,
    margin_mm: float = 0.05,
    invert_y: bool = True,
) -> tuple[str, int]:
    """Inject `(keepout (type via) (rect signal ...))` over every non-thermal SMD pad.

    Uses the exact same thermal-pad exemption criterion as `dfx_yield_gate.py` so
    FreeRouting 2.6.0 cannot drop a via inside a signal or passive SMD pad even
    when it ignores `(via_at_smd off)`.
    """
    _edges, _holes, footprints, _vias, _fids, _sm = _parse_pcb_geometry(Path(pcb_path), 2.5)
    scale = _detect_dsn_mm_scale(dsn_text)
    keepout_lines: list[str] = []

    for fp in footprints:
        exempt = _thermal_pad_indices(fp)
        for idx, (px, py, pw, ph, _net, _num) in enumerate(fp.smd_pads):
            if idx in exempt:
                continue
            hx = (pw / 2.0) + margin_mm
            hy = (ph / 2.0) + margin_mm
            x1 = (px - hx) * scale
            x2 = (px + hx) * scale
            if invert_y:
                y1 = -(py + hy) * scale
                y2 = -(py - hy) * scale
            else:
                y1 = (py - hy) * scale
                y2 = (py + hy) * scale
            keepout_lines.append(
                f"    (via_keepout (rect signal {x1:.3f} {y1:.3f} {x2:.3f} {y2:.3f}))"
            )

    if not keepout_lines:
        return dsn_text, 0

    structure = re.search(r"\(structure\b", dsn_text, re.IGNORECASE)
    if not structure:
        return dsn_text, 0

    insert_at = structure.end()
    block = "\n" + "\n".join(keepout_lines)
    return dsn_text[:insert_at] + block + dsn_text[insert_at:], len(keepout_lines)


def plan_smd_dogbone_fanout(
    pcb_path: str | Path,
    *,
    target_nets: Sequence[str] | None = None,
    via_size_mm: float = 0.65,
    via_drill_mm: float = 0.30,
    clearance_mm: float = 0.25,
    trace_width_mm: float = 0.25,
) -> list[DogboneFanout]:
    """Plan locked Class-3 dog-bone fanout vias for SMD pads needing plane/inner access.

    Default via is 0.65 mm pad / 0.30 mm drill -> 175 um annular ring (>3x Class 3 min).
    """
    if via_size_mm < 0.65:
        raise ValueError("Class 3 dog-bone via_size_mm must be >= 0.65 mm.")
    if via_drill_mm <= 0.0 or (via_size_mm - via_drill_mm) / 2.0 < 0.05:
        raise ValueError("Via annular ring must be >= 50 um.")

    _edges, holes, footprints, existing_vias, _fids, _sm = _parse_pcb_geometry(Path(pcb_path), 2.5)
    target_set = {n.upper() for n in target_nets} if target_nets is not None else None
    all_pads: list[tuple[float, float, float, float, str]] = []
    for fp in footprints:
        for px, py, pw, ph, net, _num in fp.smd_pads:
            all_pads.append((px, py, pw, ph, net))

    placed: list[tuple[float, float]] = [(v.x, v.y) for v in existing_vias]
    fanouts: list[DogboneFanout] = []
    via_r = via_size_mm / 2.0

    for fp in footprints:
        exempt = _thermal_pad_indices(fp)
        for idx, (px, py, pw, ph, net, num) in enumerate(fp.smd_pads):
            if idx in exempt or not net:
                continue
            if target_set is not None and net.upper() not in target_set:
                continue
            min_offset = max(pw, ph) / 2.0 + via_r + clearance_mm
            best_pt: tuple[float, float] | None = None
            for radius in (min_offset, min_offset + 0.25, min_offset + 0.50):
                for step in range(16):
                    ang = (2.0 * math.pi * step) / 16.0
                    cx = px + radius * math.cos(ang)
                    cy = py + radius * math.sin(ang)
                    collision = False
                    for ox, oy, ow, oh, _onet in all_pads:
                        if abs(cx - ox) < (ow / 2.0 + via_r + clearance_mm) and abs(cy - oy) < (
                            oh / 2.0 + via_r + clearance_mm
                        ):
                            collision = True
                            break
                    if collision:
                        continue
                    for h in holes:
                        if math.hypot(cx - h.x, cy - h.y) < (h.drill_mm / 2.0 + via_r + clearance_mm):
                            collision = True
                            break
                    if collision:
                        continue
                    for vx, vy in placed:
                        if math.hypot(cx - vx, cy - vy) < (via_size_mm + clearance_mm):
                            collision = True
                            break
                    if not collision:
                        best_pt = (round(cx, 4), round(cy, 4))
                        break
                if best_pt is not None:
                    break
            if best_pt is not None:
                placed.append(best_pt)
                fanouts.append(
                    DogboneFanout(
                        ref=fp.ref,
                        pad_number=num or str(idx + 1),
                        net_name=net,
                        pad_x=px,
                        pad_y=py,
                        via_x=best_pt[0],
                        via_y=best_pt[1],
                        via_size_mm=via_size_mm,
                        via_drill_mm=via_drill_mm,
                        trace_width_mm=trace_width_mm,
                    )
                )
    return fanouts


def inject_padstack_attach_off(dsn_text: str) -> tuple[str, int]:
    """Force `(attach off)` inside via padstack definitions in Specctra DSN.

    FreeRouting 2.6.0 (Issues #1031/#1042/#1281) can ignore `(via_at_smd off)`
    when thermal vias exist on the board unless signal via padstacks explicitly
    declare `(attach off)`.
    """
    count = 0

    def _patch_padstack(m: re.Match[str]) -> str:
        nonlocal count
        blk = m.group(0)
        # Only patch via padstacks (not SMD/THT component padstacks)
        if not re.search(r'\(padstack\s+"?Via', blk, re.IGNORECASE):
            return blk
        if re.search(r"\(attach\s+off\)", blk, re.IGNORECASE):
            return blk
        if re.search(r"\(attach\s+on\)", blk, re.IGNORECASE):
            count += 1
            return re.sub(r"\(attach\s+on\)", "(attach off)", blk, flags=re.IGNORECASE)
        count += 1
        return blk[:-1] + " (attach off))"

    patched = re.sub(
        r'\(padstack\s+"?Via[^)]*(?:\([^)]*\)[^)]*)*\)',
        _patch_padstack,
        dsn_text,
        flags=re.IGNORECASE,
    )
    return patched, count


def patch_dsn_file(
    dsn_path: str | Path,
    plane_layers: Sequence[str] = ("In1.Cu", "In2.Cu"),
    excluded_pins_by_class: Mapping[str, Iterable[str]] | None = None,
    output_path: str | Path | None = None,
    via_at_smd_allowed: bool = False,
    pcb_path: str | Path | None = None,
    smd_via_keepout_margin_mm: float = 0.05,
) -> DsnPatchReport:
    """Read, patch, and write a Specctra .dsn file in UTF-8 without BOM."""
    src = Path(dsn_path)
    dst = Path(output_path) if output_path else src
    text = src.read_text(encoding="utf-8")

    text, protected = protect_internal_planes(text, plane_layers=plane_layers)
    text, via_applied = set_via_at_smd(text, allowed=via_at_smd_allowed)
    keepouts_added = 0
    attach_off_count = 0
    if not via_at_smd_allowed:
        text, attach_off_count = inject_padstack_attach_off(text)
    if pcb_path is not None and not via_at_smd_allowed:
        text, keepouts_added = inject_smd_via_keepouts(
            text,
            pcb_path,
            margin_mm=smd_via_keepout_margin_mm,
        )
    stubs_created = 0
    classes_updated: list[str] = []
    if excluded_pins_by_class:
        text, stubs_created, classes_updated = inject_netclass_pin_stubs(
            text, excluded_pins_by_class=excluded_pins_by_class
        )

    dst.write_text(text, encoding="utf-8", newline="\n")
    return DsnPatchReport(
        planes_protected=tuple(protected),
        stubs_created=stubs_created,
        classes_updated=tuple(classes_updated),
        via_at_smd=("on" if via_at_smd_allowed else "off") if via_applied else None,
        smd_via_keepouts=keepouts_added,
        padstacks_attach_off=attach_off_count,
    )
