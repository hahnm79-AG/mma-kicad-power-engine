"""Fail-closed Layout-vs-Schematic (LVS) checker for SKiDL / KiCad .net vs .kicad_pcb."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class NetlistComponent:
    """Component entry extracted from a KiCad S-expression .net file."""

    ref: str
    value: str
    footprint: str = ""


@dataclass(frozen=True)
class ParsedNetlist:
    """Structured representation of a KiCad S-expression .net file."""

    components: dict[str, NetlistComponent]
    pin_to_net: dict[tuple[str, str], str]
    nets: dict[str, tuple[tuple[str, str], ...]]


@dataclass(frozen=True)
class LvsMismatch:
    """Single LVS discrepancy between .net and .kicad_pcb."""

    kind: str  # "MISSING_COMPONENT" | "MISSING_PAD" | "NET_MISMATCH" | "INVALID_NETLIST"
    ref: str
    pin: str
    expected_net: str
    actual_net: str
    message: str


@dataclass(frozen=True)
class LvsReport:
    """Fail-closed LVS verification result."""

    net_path: str
    pcb_path: str
    passed: bool
    netlist_components: int
    pcb_footprints: int
    checked_pins: int
    mismatches: tuple[LvsMismatch, ...]
    summary: str


def _iter_sexpr_blocks(text: str, head: str) -> list[str]:
    """Extract top-level or nested S-expression blocks starting with `(head `."""
    blocks: list[str] = []
    token = f"({head}"
    idx = 0
    n = len(text)
    while idx < n:
        pos = text.find(token, idx)
        if pos < 0:
            break
        next_ch = text[pos + len(token)] if (pos + len(token)) < n else ""
        if next_ch not in (" ", "\t", "\r", "\n", "("):
            idx = pos + len(token)
            continue
        depth = 0
        in_str = False
        esc = False
        end = pos
        for j in range(pos, n):
            ch = text[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
        if depth == 0 and end > pos:
            blocks.append(text[pos:end])
            idx = end
        else:
            idx = pos + len(token)
    return blocks


def _norm_net_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.startswith("unconnected-"):
        return ""
    return cleaned


def parse_kicad_netlist(net_path: str | Path) -> ParsedNetlist:
    """Parse a KiCad / SKiDL S-expression .net file."""
    path = Path(net_path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if "(export" not in text and "(nets" not in text:
        raise ValueError(f"File '{path.name}' is not a valid KiCad S-expression netlist.")

    components: dict[str, NetlistComponent] = {}
    for comp_blk in _iter_sexpr_blocks(text, "comp"):
        ref_m = re.search(r'\(ref\s+"?([^"\s)]+)"?\)', comp_blk)
        if not ref_m:
            continue
        ref = ref_m.group(1).strip()
        if not ref or ref.startswith("#"):
            continue
        val_m = re.search(r'\(value\s+"([^"]*)"\)', comp_blk) or re.search(
            r"\(value\s+([^\s)]+)\)", comp_blk
        )
        fp_m = re.search(r'\(footprint\s+"([^"]*)"\)', comp_blk) or re.search(
            r"\(footprint\s+([^\s)]+)\)", comp_blk
        )
        components[ref] = NetlistComponent(
            ref=ref,
            value=val_m.group(1).strip() if val_m else "",
            footprint=fp_m.group(1).strip() if fp_m else "",
        )

    pin_to_net: dict[tuple[str, str], str] = {}
    nets: dict[str, list[tuple[str, str]]] = {}

    for net_blk in _iter_sexpr_blocks(text, "net"):
        name_m = re.search(r'\(name\s+"([^"]*)"\)', net_blk) or re.search(
            r"\(name\s+([^\s)]+)\)", net_blk
        )
        if not name_m:
            continue
        net_name = _norm_net_name(name_m.group(1))
        nodes: list[tuple[str, str]] = []
        for node_blk in _iter_sexpr_blocks(net_blk, "node"):
            n_ref_m = re.search(r'\(ref\s+"?([^"\s)]+)"?\)', node_blk)
            n_pin_m = re.search(r'\(pin\s+"?([^"\s)]+)"?\)', node_blk)
            if not n_ref_m or not n_pin_m:
                continue
            ref = n_ref_m.group(1).strip()
            pin = n_pin_m.group(1).strip()
            if ref.startswith("#"):
                continue
            nodes.append((ref, pin))
            if net_name:
                pin_to_net[(ref, pin)] = net_name
        if net_name and nodes:
            nets.setdefault(net_name, []).extend(nodes)

    frozen_nets = {k: tuple(sorted(set(v))) for k, v in sorted(nets.items())}
    return ParsedNetlist(components=components, pin_to_net=pin_to_net, nets=frozen_nets)


def _extract_pcb_footprint_pads(pcb_path: Path) -> dict[str, dict[str, str]]:
    """Return mapping ref -> {pin_number: net_name} from a .kicad_pcb file."""
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    fp_pads: dict[str, dict[str, str]] = {}

    for fp_blk in _iter_sexpr_blocks(text, "footprint"):
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', fp_blk) or re.search(
            r'\(fp_text\s+reference\s+"?([^"\s)]+)"?', fp_blk
        )
        if not ref_m:
            continue
        ref = ref_m.group(1).strip()
        if not ref or ref.startswith("#"):
            continue
        pads = fp_pads.setdefault(ref, {})
        for pad_blk in _iter_sexpr_blocks(fp_blk, "pad"):
            pad_m = re.match(r'\(pad\s+"?([^"\s)]+)"?', pad_blk)
            if not pad_m:
                continue
            pin = pad_m.group(1).strip()
            net_m = re.search(r'\(net\s+(?:\d+\s+)?"([^"]*)"\)', pad_blk)
            net_name = _norm_net_name(net_m.group(1)) if net_m else ""
            # If multiple pads share a pin number, prefer non-empty net
            if pin not in pads or (not pads[pin] and net_name):
                pads[pin] = net_name
    return fp_pads


def run_skidl_lvs(net_path: str | Path, pcb_path: str | Path) -> LvsReport:
    """Compare 100% of RefDes, pins, and nets between .net and .kicad_pcb (fail-closed)."""
    npath = Path(net_path).resolve()
    ppath = Path(pcb_path).resolve()

    try:
        netlist = parse_kicad_netlist(npath)
    except (OSError, ValueError) as exc:
        mismatch = LvsMismatch(
            kind="INVALID_NETLIST",
            ref="",
            pin="",
            expected_net="",
            actual_net="",
            message=str(exc),
        )
        return LvsReport(
            net_path=str(npath),
            pcb_path=str(ppath),
            passed=False,
            netlist_components=0,
            pcb_footprints=0,
            checked_pins=0,
            mismatches=(mismatch,),
            summary=f"FAIL LVS (invalid netlist: {exc})",
        )

    if not netlist.components and not netlist.pin_to_net:
        mismatch = LvsMismatch(
            kind="INVALID_NETLIST",
            ref="",
            pin="",
            expected_net="",
            actual_net="",
            message=f"Netlist '{npath.name}' contains zero components and zero nets.",
        )
        return LvsReport(
            net_path=str(npath),
            pcb_path=str(ppath),
            passed=False,
            netlist_components=0,
            pcb_footprints=0,
            checked_pins=0,
            mismatches=(mismatch,),
            summary="FAIL LVS (empty netlist)",
        )

    pcb_pads = _extract_pcb_footprint_pads(ppath)
    mismatches: list[LvsMismatch] = []

    for ref in sorted(netlist.components):
        if ref not in pcb_pads:
            mismatches.append(
                LvsMismatch(
                    kind="MISSING_COMPONENT",
                    ref=ref,
                    pin="",
                    expected_net="",
                    actual_net="",
                    message=f"Component '{ref}' present in .net but missing from .kicad_pcb.",
                )
            )

    checked_pins = 0
    for (ref, pin), expected_net in sorted(netlist.pin_to_net.items()):
        checked_pins += 1
        if ref not in pcb_pads:
            if ref not in netlist.components:
                mismatches.append(
                    LvsMismatch(
                        kind="MISSING_COMPONENT",
                        ref=ref,
                        pin=pin,
                        expected_net=expected_net,
                        actual_net="",
                        message=f"Component '{ref}' (pin {pin} -> '{expected_net}') missing from .kicad_pcb.",
                    )
                )
            continue
        pads = pcb_pads[ref]
        if pin not in pads:
            mismatches.append(
                LvsMismatch(
                    kind="MISSING_PAD",
                    ref=ref,
                    pin=pin,
                    expected_net=expected_net,
                    actual_net="",
                    message=f"Pad {ref}.{pin} (expected net '{expected_net}') missing on .kicad_pcb.",
                )
            )
            continue
        actual_net = pads[pin]
        if actual_net != expected_net:
            mismatches.append(
                LvsMismatch(
                    kind="NET_MISMATCH",
                    ref=ref,
                    pin=pin,
                    expected_net=expected_net,
                    actual_net=actual_net,
                    message=(
                        f"LVS net mismatch at {ref}.{pin}: .net expects '{expected_net}', "
                        f".kicad_pcb has '{actual_net or 'UNCONNECTED'}'."
                    ),
                )
            )

    passed = len(mismatches) == 0
    verdict = "PASS" if passed else "FAIL"
    summary = (
        f"{verdict} LVS (comps={len(netlist.components)}, pcb_fps={len(pcb_pads)}, "
        f"pins={checked_pins}, mismatches={len(mismatches)})"
    )
    return LvsReport(
        net_path=str(npath),
        pcb_path=str(ppath),
        passed=passed,
        netlist_components=len(netlist.components),
        pcb_footprints=len(pcb_pads),
        checked_pins=checked_pins,
        mismatches=tuple(mismatches),
        summary=summary,
    )


def lvs_report_to_dict(report: LvsReport) -> dict[str, Any]:
    """Serialize LvsReport to a JSON-safe dictionary."""
    return {
        "net_path": report.net_path,
        "pcb_path": report.pcb_path,
        "passed": report.passed,
        "netlist_components": report.netlist_components,
        "pcb_footprints": report.pcb_footprints,
        "checked_pins": report.checked_pins,
        "mismatch_count": len(report.mismatches),
        "mismatches": [
            {
                "kind": m.kind,
                "ref": m.ref,
                "pin": m.pin,
                "expected_net": m.expected_net,
                "actual_net": m.actual_net,
                "message": m.message,
            }
            for m in report.mismatches
        ],
        "summary": report.summary,
    }
