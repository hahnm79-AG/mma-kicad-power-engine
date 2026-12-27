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

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DsnPatchReport:
    """Summary of transformations applied to a Specctra .dsn file."""

    planes_protected: tuple[str, ...]
    stubs_created: int
    classes_updated: tuple[str, ...]
    via_at_smd: str | None = None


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


def patch_dsn_file(
    dsn_path: str | Path,
    plane_layers: Sequence[str] = ("In1.Cu", "In2.Cu"),
    excluded_pins_by_class: Mapping[str, Iterable[str]] | None = None,
    output_path: str | Path | None = None,
    via_at_smd_allowed: bool = False,
) -> DsnPatchReport:
    """Read, patch, and write a Specctra .dsn file in UTF-8 without BOM."""
    src = Path(dsn_path)
    dst = Path(output_path) if output_path else src
    text = src.read_text(encoding="utf-8")

    text, protected = protect_internal_planes(text, plane_layers=plane_layers)
    text, via_applied = set_via_at_smd(text, allowed=via_at_smd_allowed)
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
    )
