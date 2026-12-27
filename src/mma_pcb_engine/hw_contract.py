"""Read-only Hardware-Firmware Pin Contract exporter with canonical SHA-256."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from mma_pcb_engine.lvs_checker import parse_kicad_netlist

_PROP_REF_RE = re.compile(r'\(property\s+"Reference"\s+"([^"]+)"')
_PROP_VAL_RE = re.compile(r'\(property\s+"Value"\s+"([^"]+)"')
_LABEL_RE = re.compile(r'\((?:global_label|hierarchical_label|label)\s+"([^"]+)"')
_PCB_NET_RE = re.compile(r'\(net\s+(?:\d+\s+)?"([^"]+)"\s*\)')
_REV_RE = re.compile(r'\(rev\s+"([^"]+)"\)')

_MCU_KEYWORDS = ("ESP32", "STM32", "RP2040", "MCU", "ATMEGA", "PIC", "NRF", "CAN")

_POWER_NET_PATTERNS = (
    "GND",
    "PGND",
    "AGND",
    "VCC",
    "VDD",
    "VBAT",
    "VIN",
    "VBUS",
    "+3V3",
    "+3.3V",
    "3V3",
    "+5V",
    "5V",
    "+12V",
    "12V",
    "+24V",
    "24V",
    "PWR",
    "BAT",
)


def _sha256_file(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _is_power_net(net_name: str) -> bool:
    upper = net_name.strip().upper()
    if not upper:
        return False
    return any(tok in upper for tok in _POWER_NET_PATTERNS)


def _extract_schematic_entities(sch_path: Path | None) -> tuple[str, list[dict[str, str]], list[str]]:
    if sch_path is None or not sch_path.is_file():
        return "unknown", [], []

    text = sch_path.read_text(encoding="utf-8", errors="replace")
    rev_m = _REV_RE.search(text)
    revision = rev_m.group(1) if rev_m else "unknown"

    refs = _PROP_REF_RE.findall(text)
    vals = _PROP_VAL_RE.findall(text)
    components: list[dict[str, str]] = []
    seen: set[str] = set()
    for idx, ref in enumerate(refs):
        if ref.startswith("#") or ref in seen:
            continue
        seen.add(ref)
        val = vals[idx] if idx < len(vals) else ""
        components.append({"ref": ref, "value": val})

    labels = sorted({m.group(1) for m in _LABEL_RE.finditer(text) if m.group(1).strip()})
    return revision, sorted(components, key=lambda c: c["ref"]), labels


def _extract_pcb_nets(pcb_path: Path | None) -> list[str]:
    if pcb_path is None or not pcb_path.is_file():
        return []
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    return sorted({m.group(1) for m in _PCB_NET_RE.finditer(text) if m.group(1).strip()})


def _extract_pcb_rev(pcb_path: Path | None) -> str:
    if pcb_path is None or not pcb_path.is_file():
        return "unknown"
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    rev_m = _REV_RE.search(text)
    return rev_m.group(1) if rev_m else "unknown"


def build_hardware_pin_contract(
    board_dir: Path,
    *,
    pcb_path: Path | None = None,
    sch_path: Path | None = None,
    net_path: Path | None = None,
) -> dict[str, Any]:
    """Build a deterministic hardware-firmware pin contract (strictly read-only)."""
    revision, sch_components, sch_labels = _extract_schematic_entities(sch_path)
    if revision == "unknown":
        revision = _extract_pcb_rev(pcb_path)

    comp_map: dict[str, dict[str, str]] = {c["ref"]: c for c in sch_components}
    netlist_nets: list[str] = []
    pin_to_net: dict[tuple[str, str], str] = {}

    if net_path is not None and net_path.is_file():
        try:
            parsed_net = parse_kicad_netlist(net_path)
            for ref, comp in parsed_net.components.items():
                if ref not in comp_map:
                    comp_map[ref] = {"ref": ref, "value": comp.value}
            netlist_nets = sorted(parsed_net.nets.keys())
            pin_to_net = parsed_net.pin_to_net
        except (OSError, ValueError):
            pass

    components = [comp_map[k] for k in sorted(comp_map)]
    pcb_nets = _extract_pcb_nets(pcb_path)
    all_nets = sorted(set(sch_labels) | set(netlist_nets) | set(pcb_nets))

    mcus = [
        c
        for c in components
        if c["ref"].upper().startswith("U")
        and any(k in c["value"].upper() for k in _MCU_KEYWORDS)
    ]
    mcu_refs = {m["ref"] for m in mcus}
    mcu_pins = [
        {"ref": ref, "pin": pin, "net": net}
        for (ref, pin), net in sorted(pin_to_net.items())
        if ref in mcu_refs and net
    ]

    connectors = [c for c in components if c["ref"].upper().startswith("J")]
    power_rails = [n for n in all_nets if _is_power_net(n)]

    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "board_name": pcb_path.stem if pcb_path else board_dir.name,
        "revision": revision,
        "pcb_sha256": _sha256_file(pcb_path),
        "sch_sha256": _sha256_file(sch_path),
        "net_sha256": _sha256_file(net_path),
        "mcus": mcus,
        "mcu_pins": mcu_pins,
        "connectors": connectors,
        "power_rails": power_rails,
        "nets": all_nets,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload["contract_sha256"] = hashlib.sha256(canonical).hexdigest()
    return payload


def export_hardware_pin_contract(
    board_dir: Path,
    out_file: Path,
    *,
    pcb_path: Path | None = None,
    sch_path: Path | None = None,
    net_path: Path | None = None,
) -> dict[str, Any]:
    """Build and write `hardware_pin_contract.json` to `out_file`."""
    contract = build_hardware_pin_contract(
        board_dir,
        pcb_path=pcb_path,
        sch_path=sch_path,
        net_path=net_path,
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(contract, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return contract
