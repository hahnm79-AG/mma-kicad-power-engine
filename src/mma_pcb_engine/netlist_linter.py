"""Gate G4: Apple/Tier-1 static electrical netlist linter (Domain 15)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from mma_pcb_engine.kicad_net_syntax import build_net_id_map, resolve_net_name
from mma_pcb_engine.profile_loader import MissionProfile

_MCU_TOKENS = ("ESP32", "STM32", "RP2040", "ATMEGA", "NRF52", "PIC1", "PIC2", "PIC3", "DSPIC", "MCU")
_CAN_XCVR_TOKENS = ("TJA105", "SN65HVD", "MCP2551", "MCP2562", "ISO1042", "CAN")
_INDUCTIVE_TOKENS = ("RELAY", "SOLENOID", "COIL", "VALVE", "INDUCTOR", "K1", "K2")
_ESP32_STRAPPING_PINS = {"GPIO0", "GPIO2", "GPIO12", "GPIO15", "EN"}
_STM32_STRAPPING_PINS = {"BOOT0", "NRST"}


@dataclass(frozen=True)
class LinterFinding:
    """Structured finding emitted by Gate G4 (Netlist Linter)."""

    severity: str  # "P0" | "P1" | "P2"
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class ComponentNode:
    """Component metadata in the electrical netlist."""

    ref: str
    value: str
    footprint: str = ""
    voltage_domain: str = ""


@dataclass(frozen=True)
class NetPin:
    """Pin connection inside a net."""

    ref: str
    pin: str
    pin_name: str = ""


@dataclass(frozen=True)
class NetlistModel:
    """In-memory electrical netlist model (read-only)."""

    components: dict[str, ComponentNode] = field(default_factory=dict)
    nets: dict[str, list[NetPin]] = field(default_factory=dict)


def _infer_net_voltage_v(net_name: str) -> float | None:
    upper = net_name.upper()
    if any(k in upper for k in ("48V",)):
        return 48.0
    if any(k in upper for k in ("24V", "+24")):
        return 24.0
    if any(k in upper for k in ("12V", "+12", "VBAT", "V_IGN", "VIGN", "V_ALT")):
        return 12.0
    if any(k in upper for k in ("5V", "+5V", "VBUS")):
        return 5.0
    if any(k in upper for k in ("3V3", "3.3V", "+3V3", "VDD_MCU")):
        return 3.3
    return None


def infer_net_voltage_v(net_name: str) -> float | None:
    """Public alias: best-effort nominal rail voltage inferred from a net name."""
    return _infer_net_voltage_v(net_name)


def _is_mcu(comp: ComponentNode) -> bool:
    val_u = comp.value.upper()
    return comp.ref.upper().startswith("U") and any(t in val_u for t in _MCU_TOKENS)


def _is_protection_or_level_shifter(comp: ComponentNode) -> bool:
    ref_u = comp.ref.upper()
    val_u = comp.value.upper()
    if ref_u.startswith(("R", "D", "TVS", "ESD", "FB")):
        return True
    return any(k in val_u for k in ("OPTO", "PC817", "TLP", "TXB", "BSS138", "ISO", "TVS", "ZENER"))


def _is_inductive_load(comp: ComponentNode) -> bool:
    ref_u = comp.ref.upper()
    val_u = comp.value.upper()
    return ref_u.startswith(("K", "L", "RLY")) or any(t in val_u for t in _INDUCTIVE_TOKENS)


def _is_switch_driver(comp: ComponentNode) -> bool:
    ref_u = comp.ref.upper()
    val_u = comp.value.upper()
    return ref_u.startswith("Q") or any(k in val_u for k in ("MOSFET", "IRLZ", "AOD", "BTS", "VNQ", "ULN"))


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


def parse_kicad_pcb_to_netlist(pcb_path: Path) -> NetlistModel:
    """Best-effort read-only netlist extraction from `.kicad_pcb` footprints & pads."""
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    _net_id_map = build_net_id_map(text)
    components: dict[str, ComponentNode] = {}
    nets: dict[str, list[NetPin]] = {}

    fp_marker = "(footprint "
    pos = 0
    n = len(text)
    while True:
        start = text.find(fp_marker, pos)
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
                    block = text[start : idx + 1]
                    pos = idx + 1
                    break
            idx += 1
        else:
            break

        ref_m = re.search(r'\((?:property\s+"Reference"|fp_text\s+reference)\s+"([^"]+)"', block)
        val_m = re.search(r'\((?:property\s+"Value"|fp_text\s+value)\s+"([^"]+)"', block)
        fp_m = re.search(r'\(footprint\s+"([^"]+)"', block)
        if not ref_m:
            continue
        ref = ref_m.group(1)
        val = val_m.group(1) if val_m else ""
        fp = fp_m.group(1) if fp_m else ""
        components[ref] = ComponentNode(ref=ref, value=val, footprint=fp)

        for pad_blk in _extract_balanced_blocks(block, "(pad"):
            pnum_m = re.search(r'\(pad\s+"([^"]*)"', pad_blk)
            pnet_name = resolve_net_name(pad_blk, _net_id_map)
            if pnum_m and pnet_name:
                nets.setdefault(pnet_name, []).append(
                    NetPin(ref=ref, pin=pnum_m.group(1))
                )

    return NetlistModel(components=components, nets=nets)


def _is_direct_hv_source(comp: ComponentNode) -> bool:
    """True if component can directly source/inject high-voltage bus power onto a net."""
    ref_u = comp.ref.upper()
    val_u = comp.value.upper()
    if ref_u.startswith(("J", "P", "CN", "F", "K", "Q", "BT")):
        return True
    if ref_u.startswith("U") and not _is_mcu(comp):
        # Non-MCU IC (regulator, power switch, driver) unless it is an opto/isolator/level-shifter
        if not any(k in val_u for k in ("OPTO", "PC817", "TLP", "TXB", "BSS138", "ISO")):
            return True
    return False


def _is_passive_conditioning(comp: ComponentNode) -> bool:
    """True for passive divider/filter/clamp parts (R, C, D, TVS, ESD, FB)."""
    ref_u = comp.ref.upper()
    return ref_u.startswith(("R", "C", "D", "TVS", "ESD", "FB"))


def lint_netlist(
    model: NetlistModel,
    profile: MissionProfile,
    *,
    stage: str = "evt",
    op_spec: dict[str, object] | None = None,
) -> list[LinterFinding]:
    """Run Domain 15 Apple/Tier-1 static electrical checks on a NetlistModel."""
    policy = profile.policy_for_stage(stage)
    blocking = policy.netlist_linter_block
    mcu_vdd = float(profile.derating.get("mcu_vdd_v", 3.3))
    margin_v = float(profile.derating.get("mcu_pin_overvoltage_margin_v", 0.3))
    findings: list[LinterFinding] = []

    # 1. Back-powering / direct high-voltage domain connected to 3.3V MCU pin
    # Topological check: a net whose name mentions VBAT/12V/24V (e.g. ADC_VBAT_DIV)
    # is NOT back-powering if it only connects the MCU pin to passive conditioning
    # (resistor divider / RC filter / clamp) with NO direct HV power source on the net.
    for net_name, pins in model.nets.items():
        net_v = _infer_net_voltage_v(net_name)
        if net_v is None or net_v <= mcu_vdd + margin_v:
            continue
        mcu_pins = [
            p
            for p in pins
            if p.ref in model.components and _is_mcu(model.components[p.ref])
        ]
        if not mcu_pins:
            continue

        other_comps = [
            model.components[p.ref]
            for p in pins
            if p.ref in model.components and not _is_mcu(model.components[p.ref])
        ]
        has_direct_source = any(_is_direct_hv_source(c) for c in other_comps)
        has_passive_divider_or_guard = any(_is_passive_conditioning(c) for c in other_comps)
        has_guard = any(_is_protection_or_level_shifter(c) for c in other_comps)

        # If the net has passive conditioning (e.g. resistor divider / clamp) AND
        # NO direct HV source (connector, fuse, regulator, MOSFET, relay) on the
        # same net, it is a conditioned/post-divider sense node, not direct HV.
        if has_passive_divider_or_guard and not has_direct_source:
            continue

        # Direct HV rail tied directly to an MCU pin (either with a direct HV source
        # on the same net, or an unguarded HV rail net with no conditioning at all).
        if has_direct_source or not has_guard or net_v >= 12.0:
            refs = ", ".join(f"{p.ref}.{p.pin}" for p in mcu_pins)
            findings.append(
                LinterFinding(
                    severity="P0" if blocking else "P1",
                    gate="G4_NETLIST_LINTER",
                    code="NET_BACK_POWERING",
                    message=(
                        f"High-voltage domain net '{net_name}' ({net_v}V) connected directly to "
                        f"MCU pin(s) [{refs}] (> {mcu_vdd + margin_v:.1f}V limit)."
                    ),
                    standard="D15 / Apple Netlist Linter - Back-Powering & Domain Crossing",
                    blocking=blocking,
                    location=refs,
                )
            )

    # 2. Boot / Strapping pin conflicts (ESP32 / STM32)
    for net_name, pins in model.nets.items():
        for pin in pins:
            comp = model.components.get(pin.ref)
            if comp is None or not _is_mcu(comp):
                continue
            pname = (pin.pin_name or pin.pin).upper()
            is_esp = "ESP32" in comp.value.upper()
            is_stm = "STM32" in comp.value.upper()
            if (is_esp and pname in _ESP32_STRAPPING_PINS) or (is_stm and pname in _STM32_STRAPPING_PINS):
                heavy_loads = [
                    p.ref
                    for p in pins
                    if p.ref != pin.ref
                    and p.ref in model.components
                    and (_is_inductive_load(model.components[p.ref]) or _is_switch_driver(model.components[p.ref]))
                ]
                if heavy_loads:
                    findings.append(
                        LinterFinding(
                            severity="P0" if blocking else "P1",
                            gate="G4_NETLIST_LINTER",
                            code="NET_STRAPPING_CONFLICT",
                            message=(
                                f"Boot/strapping pin {pin.ref}.{pname} on net '{net_name}' "
                                f"directly drives heavy/inductive load(s): {', '.join(heavy_loads)}."
                            ),
                            standard="D15 / MCU Strapping & Fail-Safe Boot",
                            blocking=blocking,
                            location=f"{pin.ref}.{pname}",
                        )
                    )

    # 3. CAN bus integrity (CANH / CANL)
    can_nets = [n for n in model.nets if re.search(r"CAN[_]?(H|L|HIGH|LOW)\b", n.upper())]
    if can_nets:
        can_refs = {p.ref for n in can_nets for p in model.nets[n]}
        has_xcvr = any(
            any(tok in model.components[r].value.upper() for tok in _CAN_XCVR_TOKENS)
            for r in can_refs
            if r in model.components
        )
        has_term = any(
            r.upper().startswith("R") and "120" in model.components[r].value
            for r in can_refs
            if r in model.components
        )
        if not has_xcvr:
            findings.append(
                LinterFinding(
                    severity="P1",
                    gate="G4_NETLIST_LINTER",
                    code="NET_CAN_NO_TRANSCEIVER",
                    message=f"CAN nets ({', '.join(sorted(can_nets))}) have no detected CAN transceiver.",
                    standard="D15 / ISO 11898-2 CAN Bus Integrity",
                    blocking=False,
                    location=", ".join(sorted(can_nets)),
                )
            )
        if not has_term:
            can_term_cfg = (op_spec or {}).get("can_termination") if isinstance(op_spec, dict) else None
            ext_mode = (
                isinstance(can_term_cfg, dict)
                and str(can_term_cfg.get("mode", "")).strip().lower() == "external"
            )
            ext_reason = (
                str(can_term_cfg.get("reason", "")).strip()
                if isinstance(can_term_cfg, dict)
                else ""
            )
            if ext_mode and len(ext_reason) >= 8:
                findings.append(
                    LinterFinding(
                        severity="P2",
                        gate="G4_NETLIST_LINTER",
                        code="NET_CAN_EXTERNAL_TERM_DECLARED",
                        message=(
                            f"Terminacao externa declarada — verificar extremos do barramento "
                            f"({', '.join(sorted(can_nets))}): {ext_reason}"
                        ),
                        standard="D15 / ISO 11898-2 CAN Bus Integrity (External Termination)",
                        blocking=False,
                        location=", ".join(sorted(can_nets)),
                    )
                )
            else:
                findings.append(
                    LinterFinding(
                        severity="P1",
                        gate="G4_NETLIST_LINTER",
                        code="NET_CAN_NO_120R_TERM",
                        message=f"CAN nets ({', '.join(sorted(can_nets))}) missing 120 Ohm termination resistor.",
                        standard="D15 / ISO 11898-2 CAN Bus Integrity",
                        blocking=False,
                        location=", ".join(sorted(can_nets)),
                    )
                )

    # 4. I2C pull-up check (SDA / SCL)
    for net_name, pins in model.nets.items():
        if re.search(r"(?:^|_)I2C\d*_(?:SDA|SCL)\b|(?:^|_)(?:SDA|SCL)$", net_name.upper()):
            has_pullup = any(p.ref.upper().startswith("R") for p in pins)
            if not has_pullup:
                findings.append(
                    LinterFinding(
                        severity="P0" if blocking else "P1",
                        gate="G4_NETLIST_LINTER",
                        code="NET_I2C_MISSING_PULLUP",
                        message=f"I2C bus net '{net_name}' has no pull-up resistor detected.",
                        standard="D15 / I2C Bus Integrity",
                        blocking=blocking,
                        location=net_name,
                    )
                )

    # 5. Inductive loads without flyback diode / TVS
    for net_name, pins in model.nets.items():
        comps = [model.components[p.ref] for p in pins if p.ref in model.components]
        has_ind = any(_is_inductive_load(c) for c in comps)
        has_drv = any(_is_switch_driver(c) for c in comps)
        has_clamp = any(
            c.ref.upper().startswith(("D", "TVS")) or "TVS" in c.value.upper() or "DIODE" in c.value.upper()
            for c in comps
        )
        if has_ind and has_drv and not has_clamp:
            findings.append(
                LinterFinding(
                    severity="P0" if blocking else "P1",
                    gate="G4_NETLIST_LINTER",
                    code="NET_INDUCTIVE_NO_FLYBACK",
                    message=(
                        f"Inductive load switched on net '{net_name}' without flyback diode or TVS clamp."
                    ),
                    standard="D15 / Inductive Load Flyback Protection",
                    blocking=blocking,
                    location=net_name,
                )
            )

    # 6. Decoupling capacitor check for active ICs
    for ref, comp in model.components.items():
        if not ref.upper().startswith("U"):
            continue
        ic_power_nets = [
            n
            for n, pins in model.nets.items()
            if _infer_net_voltage_v(n) is not None and any(p.ref == ref for p in pins)
        ]
        if not ic_power_nets:
            continue
        has_dec = any(
            any(p.ref.upper().startswith("C") for p in model.nets[n])
            for n in ic_power_nets
        )
        if not has_dec:
            findings.append(
                LinterFinding(
                    severity="P1",
                    gate="G4_NETLIST_LINTER",
                    code="NET_MISSING_DECOUPLING",
                    message=f"Active IC '{ref}' ({comp.value}) has no decoupling capacitor on power net(s) {ic_power_nets}.",
                    standard="D14/D15 / Power Rail Decoupling",
                    blocking=False,
                    location=ref,
                )
            )

    return findings
