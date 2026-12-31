"""Gate G10: Independent CAM LVS Arbiter (IPC-D-356A vs Schematic) & Zone-Fill Guard.

Zero self-grading: verifies final manufacturing test-point connectivity exported
via ``kicad-cli pcb export ipcd356`` against the canonical schematic/SKiDL netlist,
and verifies that every non-keepout copper zone in a ``.kicad_pcb`` contains a
``(filled_polygon ...)`` before any thermal or power-integrity solver executes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CamLvsFinding:
    """Structured finding emitted by Gate G10 (Independent CAM LVS)."""

    severity: str  # "P0" | "P1" | "P2"
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class CamLvsReport:
    """Fail-closed result of Gate G10."""

    status: str  # "PASS" | "FAIL" | "UNEVALUABLE"
    ipcd356_nets_parsed: int
    ipcd356_pins_parsed: int
    schematic_nets_parsed: int
    findings: tuple[CamLvsFinding, ...]


def parse_ipcd356_nets(ipcd356_path: str | Path) -> dict[str, set[tuple[str, str]]]:
    """Parse IPC-D-356A records (317/327/367) into ``{net_name: {(ref, pin), ...}}``.

    Follows IPC-D-356A fixed-column layout:
    - Cols 0..2: record type (317=through-hole, 327=SMT, 367=buried/blind)
    - Cols 3..16: signal/net name (14 chars, stripped)
    - Cols 20..25: reference designator (6 chars, stripped)
    - Cols 27..30: pin number (4 chars, stripped)
    """
    text = Path(ipcd356_path).read_text(encoding="utf-8", errors="replace")
    nets: dict[str, set[tuple[str, str]]] = {}

    for line in text.splitlines():
        if len(line) < 31:
            continue
        rec = line[0:3]
        if rec not in ("317", "327", "367"):
            continue
        net_name = line[3:17].strip()
        ref = line[20:26].strip()
        pin = line[27:31].strip()
        if not net_name or not ref or ref.upper() == "VIA":
            continue
        nets.setdefault(net_name, set()).add((ref, pin))

    return nets


def _find_zone_token(text: str, pos: int) -> int:
    """Index of the next real ``(zone`` s-expression token, or -1.

    FALSE-POSITIVE FIX: a plain ``text.find("(zone", pos)`` also matches
    ``(zone_connect N)``, which is a *pad* attribute, not a copper zone. Those
    blocks carry no ``(net_name ...)`` and no ``(filled_polygon ...)``, so each
    one was reported as an unfilled zone named ``zone_<idx>``. On the
    Combine_RetroFit boards that produced exactly 7 phantom P0 findings (3 on
    the CCU, 1 on each of the other four boards) while every real copper zone
    was in fact filled.

    A genuine zone token is ``(zone`` followed by whitespace; ``(zone_connect``
    is followed by ``_``. Matching on the token boundary keeps the check just
    as strict for real zones and removes only the phantoms.
    """
    n = len(text)
    while True:
        start = text.find("(zone", pos)
        if start == -1:
            return -1
        after = start + len("(zone")
        if after >= n or text[after].isspace():
            return start
        pos = after


def check_copper_zones_filled(pcb_path: str | Path) -> list[CamLvsFinding]:
    """Fail-closed check that every non-keepout copper zone has a ``filled_polygon``.

    Unfilled zones cause thermal and power-integrity solvers (e.g. KiTherm/FYPA)
    to simulate bare FR-4 instead of copper planes (observed +162 C error).
    """
    text = Path(pcb_path).read_text(encoding="utf-8", errors="replace")
    findings: list[CamLvsFinding] = []
    pos = 0
    n = len(text)
    zone_idx = 0

    while True:
        start = _find_zone_token(text, pos)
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
                    blk = text[start : idx + 1]
                    pos = idx + 1
                    break
            idx += 1
        else:
            break

        zone_idx += 1
        if "(keepout" in blk:
            continue
        net_m = re.search(r'\(net_name\s+"([^"]*)"\)', blk)
        net_name = net_m.group(1) if net_m else f"zone_{zone_idx}"
        if "(filled_polygon" not in blk:
            findings.append(
                CamLvsFinding(
                    severity="P0",
                    gate="G10_CAM_LVS_ARBITER",
                    code="CAM_UNFILLED_COPPER_ZONE",
                    message=(
                        f"Copper zone '{net_name}' (#{zone_idx}) has no (filled_polygon); "
                        "run kicad-cli --refill-zones before manufacturing or thermal/PI simulation."
                    ),
                    standard="Fail-Closed CAM / Thermal-PI Precondition",
                    blocking=True,
                    location=net_name,
                )
            )

    return findings


def run_cam_lvs_gate(
    ipcd356_path: str | Path,
    schematic_nets: dict[str, set[tuple[str, str]]],
) -> CamLvsReport:
    """Compare manufacturing IPC-D-356A connectivity against canonical schematic nets.

    Returns ``UNEVALUABLE`` (blocking) if either side parses 0 nets, preventing
    silent false-pass on format drift or empty exports.
    """
    cam_nets = parse_ipcd356_nets(ipcd356_path)
    cam_pins = sum(len(v) for v in cam_nets.values())
    findings: list[CamLvsFinding] = []

    if not cam_nets or not schematic_nets:
        findings.append(
            CamLvsFinding(
                severity="P0",
                gate="G10_CAM_LVS_ARBITER",
                code="CAM_LVS_UNEVALUABLE",
                message=(
                    f"Independent CAM LVS cannot evaluate: ipc356_nets={len(cam_nets)}, "
                    f"schematic_nets={len(schematic_nets)} (fail-closed anti-silent-zero)."
                ),
                standard="IPC-D-356A / Independent CAM LVS",
                blocking=True,
                location=str(ipcd356_path),
            )
        )
        return CamLvsReport(
            status="UNEVALUABLE",
            ipcd356_nets_parsed=len(cam_nets),
            ipcd356_pins_parsed=cam_pins,
            schematic_nets_parsed=len(schematic_nets),
            findings=tuple(findings),
        )

    # Pin-set comparison (immune to auto-generated net name drift)
    cam_pin_to_net: dict[tuple[str, str], str] = {}
    for net, pins in cam_nets.items():
        for pin in pins:
            cam_pin_to_net[pin] = net

    for sch_net, sch_pins in schematic_nets.items():
        if len(sch_pins) < 2:
            continue
        mapped_cam_nets = {cam_pin_to_net.get(p) for p in sch_pins}
        if None in mapped_cam_nets:
            missing = sorted(p for p in sch_pins if p not in cam_pin_to_net)
            findings.append(
                CamLvsFinding(
                    severity="P0",
                    gate="G10_CAM_LVS_ARBITER",
                    code="CAM_LVS_MISSING_PIN",
                    message=f"Schematic net '{sch_net}' has pin(s) missing in IPC-D-356A: {missing[:5]}.",
                    standard="IPC-D-356A / Independent CAM LVS",
                    blocking=True,
                    location=sch_net,
                )
            )
        elif len(mapped_cam_nets) > 1:
            findings.append(
                CamLvsFinding(
                    severity="P0",
                    gate="G10_CAM_LVS_ARBITER",
                    code="CAM_LVS_OPEN_NET",
                    message=(
                        f"Schematic net '{sch_net}' is split across multiple CAM nets "
                        f"{sorted(str(x) for x in mapped_cam_nets)}."
                    ),
                    standard="IPC-D-356A / Independent CAM LVS",
                    blocking=True,
                    location=sch_net,
                )
            )

    status = "FAIL" if findings else "PASS"
    return CamLvsReport(
        status=status,
        ipcd356_nets_parsed=len(cam_nets),
        ipcd356_pins_parsed=cam_pins,
        schematic_nets_parsed=len(schematic_nets),
        findings=tuple(findings),
    )
