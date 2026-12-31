"""PR #3 Mutation tests: SKiDL LVS, 8-Corner PVT/SPICE, Diff-Pair SI/Impedance, and HW-FW Codegen."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import ClassVar

import pytest

from mma_pcb_engine.em_si_gate import run_em_si_gate
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.hw_contract import export_hardware_pin_contract
from mma_pcb_engine.hw_contract_codegen import generate_c_header_from_contract
from mma_pcb_engine.kicad_gate import run_kicad_gate
from mma_pcb_engine.profile_loader import load_profile
from mma_pcb_engine.spice_pvt_engine import run_spice_pvt_gate


@pytest.mark.skipif(
    shutil.which("kicad-cli") is None,
    reason="LVS gate requires kicad-cli in PATH (absent on this runner)",
)
def test_mutant_skidl_lvs_pin_mismatch(tmp_path: Path) -> None:
    """Sabotaged pin/net mismatch between .net and .kicad_pcb MUST fail with FAIL_DRC_OR_PARITY."""
    net_file = tmp_path / "board.net"
    pcb_file = tmp_path / "board.kicad_pcb"

    net_file.write_text(
        '(export (version "E")\n'
        "  (components\n"
        '    (comp (ref "U1") (value "ESP32-S3"))\n'
        '    (comp (ref "R1") (value "10k"))\n'
        "  )\n"
        "  (nets\n"
        '    (net (code "1") (name "CAN_TX")\n'
        '      (node (ref "U1") (pin "1"))\n'
        '      (node (ref "R1") (pin "1"))\n'
        "    )\n"
        "  )\n"
        ")\n",
        encoding="utf-8",
    )

    # Sabotage: U1 pin 1 is wired to GND instead of CAN_TX on the PCB
    pcb_file.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "CAN_TX")\n'
        '  (net 2 "GND")\n'
        '  (footprint "Test:U1" (layer "F.Cu") (at 20 20)\n'
        '    (property "Reference" "U1")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 2 "GND"))\n'
        "  )\n"
        '  (footprint "Test:R1" (layer "F.Cu") (at 30 20)\n'
        '    (property "Reference" "R1")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "CAN_TX"))\n'
        "  )\n"
        ")\n",
        encoding="utf-8",
    )

    rep = run_kicad_gate(pcb_file, sch_path=None, net_path=net_file, stage="dvt")
    assert rep.passed is False
    assert rep.lvs_mode is True
    assert rep.lvs_mismatches >= 1
    assert rep.exit_code == ExitCode.FAIL_DRC_OR_PARITY


def test_mutant_spice_pvt_adc_overvoltage() -> None:
    """ADC divider that passes at nominal 12V but exceeds VDD+0.3V at 36V + 5% tol MUST fail G8."""
    profile = load_profile("agro_automotive_class3")
    op_spec = {
        "adc_dividers": [
            {
                "name": "VSENSE_BATT",
                "v_in_min_v": 9.0,
                "v_in_max_v": 36.0,
                "r_top_ohm": 10000.0,
                "r_bot_ohm": 2200.0,  # At 12V -> 2.16V (looks OK), at 36V -> 6.49V >> 3.6V!
                "vdd_adc_v": 3.3,
                "res_tol_pct": 5.0,
            }
        ]
    }
    summary = run_spice_pvt_gate(profile, stage="dvt", op_spec=op_spec)
    assert summary.corners_evaluated == 8
    assert any(f.code == "PVT_ADC_OVERVOLTAGE" and f.blocking for f in summary.findings)


# Synthetic fixtures only — no proprietary part numbers or net names.
_HS_DUAL_SW = {
    "ref": "HS-DUAL-A_CH",
    "mpn": "HS-DUAL-A",
    "i_rms_a": 6.0,
    "rds_on_25c_ohm": 0.032,
    "rds_tempco_per_c": 0.005,
    "r_theta_ja_c_per_w": 30.0,
    "tj_max_c": 125.0,
    "current_nets": ["LOADNET0"],
}


def test_g8_skips_power_switch_absent_from_netlist() -> None:
    """A switch not on this board MUST NOT be thermally evaluated (no false positive).

    A board whose high-side is a different device must not inherit a thermal overload
    from a switch that a shared/stale op_spec lists but the netlist does not contain.
    """
    profile = load_profile("agro_automotive_class3")
    present = {"U7": "PFET-HS-GEN", "Q1": "NFET-REVPOL-GEN"}  # HS-DUAL-A not on this board
    summary = run_spice_pvt_gate(
        profile,
        stage="dvt",
        op_spec={"power_switches": [_HS_DUAL_SW]},
        present_components=present,
    )
    assert not any(f.code == "PVT_MOSFET_THERMAL_OVERLOAD" for f in summary.findings)


def test_g8_uses_real_current_from_current_map() -> None:
    """A hardcoded worst-case current overloads the switch; the real current from current_map keeps Tj in range."""
    profile = load_profile("agro_automotive_class3")
    present = {"U10": "HS-DUAL-A"}  # the part IS on this board

    hot = run_spice_pvt_gate(
        profile,
        stage="dvt",
        op_spec={"power_switches": [_HS_DUAL_SW]},
        present_components=present,
    )
    assert any(f.code == "PVT_MOSFET_THERMAL_OVERLOAD" for f in hot.findings)

    ok = run_spice_pvt_gate(
        profile,
        stage="dvt",
        op_spec={"power_switches": [_HS_DUAL_SW]},
        present_components=present,
        current_map={"LOADNET0": 4.5},
    )
    assert not any(f.code == "PVT_MOSFET_THERMAL_OVERLOAD" for f in ok.findings)


def test_mutant_diff_pair_skew_and_impedance(tmp_path: Path) -> None:
    """CAN diff pair with excessive length skew and wide impedance mismatch MUST fail G9."""
    profile = load_profile("agro_automotive_class3")
    pcb = tmp_path / "can_bad.kicad_pcb"
    # CANH length = 50mm, CANL length = 20mm (skew = 30mm > 10mm); width = 2.0mm (Zdiff << 120 Ohm)
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 1 "CANH")\n'
        '  (net 2 "CANL")\n'
        '  (segment (start 0 0) (end 50 0) (width 2.0) (layer "F.Cu") (net 1))\n'
        '  (segment (start 0 2.5) (end 20 2.5) (width 2.0) (layer "F.Cu") (net 2))\n'
        ")\n",
        encoding="utf-8",
    )
    summary = run_em_si_gate(pcb, profile, stage="dvt")
    codes = {f.code for f in summary.findings if f.blocking}
    assert "SI_DIFF_PAIR_SKEW" in codes
    assert "SI_DIFF_IMPEDANCE_OUT_OF_RANGE" in codes


def test_mutant_hw_contract_hash_tamper(tmp_path: Path) -> None:
    """Changing 1 pin in .net MUST change contract_sha256 and MMA_HW_CONTRACT_SHA256 in header."""
    net_a = tmp_path / "a.net"
    net_b = tmp_path / "b.net"
    net_a.write_text(
        '(export (version "E")\n'
        '  (components (comp (ref "U1") (value "ESP32-S3")))\n'
        '  (nets (net (code "1") (name "GPIO4_CAN_TX") (node (ref "U1") (pin "4"))))\n'
        ")\n",
        encoding="utf-8",
    )
    net_b.write_text(
        '(export (version "E")\n'
        '  (components (comp (ref "U1") (value "ESP32-S3")))\n'
        '  (nets (net (code "1") (name "GPIO5_CAN_TX") (node (ref "U1") (pin "5"))))\n'
        ")\n",
        encoding="utf-8",
    )

    c_a = tmp_path / "contract_a.json"
    c_b = tmp_path / "contract_b.json"
    export_hardware_pin_contract(tmp_path, c_a, net_path=net_a)
    export_hardware_pin_contract(tmp_path, c_b, net_path=net_b)

    h_a = tmp_path / "board_a.h"
    h_b = tmp_path / "board_b.h"
    res_a = generate_c_header_from_contract(c_a, h_a, target="esp32")
    res_b = generate_c_header_from_contract(c_b, h_b, target="esp32")

    assert res_a.contract_sha256 != res_b.contract_sha256
    assert res_a.contract_sha256 in h_a.read_text(encoding="utf-8")
    assert "MMA_VERIFY_HW_CONTRACT_HASH" in h_a.read_text(encoding="utf-8")
    assert Path(res_a.sha256_path).exists()
    assert json.loads(c_a.read_text(encoding="utf-8"))["contract_sha256"] == res_a.contract_sha256


# ---------------------------------------------------------------------------
# Anti-Silent-Zero coverage tests (engine v1.0.0 hardening)
# ---------------------------------------------------------------------------

_KICAD10_BOARD = """(kicad_pcb
\t(version 20260206)
\t(generator "pcbnew")
\t(generator_version "10.0")
\t(net "")
\t(net "GND")
\t(net "LOADNET0")
\t(footprint "Resistor_SMD:R_0805_2012Metric"
\t\t(at 20 20)
\t\t(property "Reference" "R1")
\t\t(property "Value" "120R")
\t\t(pad "1" smd roundrect
\t\t\t(at -1 0)
\t\t\t(size 1.0 1.4)
\t\t\t(layers "F.Cu" "F.Paste" "F.Mask")
\t\t\t(net "LOADNET0")
\t\t)
\t\t(pad "2" smd roundrect
\t\t\t(at 1 0)
\t\t\t(size 1.0 1.4)
\t\t\t(layers "F.Cu" "F.Paste" "F.Mask")
\t\t\t(net "GND")
\t\t)
\t)
\t(segment
\t\t(start 10 10)
\t\t(end 30 10)
\t\t(width 0.6)
\t\t(layer "F.Cu")
\t\t(net "LOADNET0")
\t)
\t(segment
\t\t(start 10 12)
\t\t(end 30 12)
\t\t(width 0.6)
\t\t(layer "F.Cu")
\t\t(net "GND")
\t)
)
"""


def test_kicad10_named_nets_produce_real_coverage(tmp_path: Path) -> None:
    """(a) A KiCad 10 SKiDL board MUST yield items_checked > 0, never a silent zero.

    KiCad 10 dropped the numeric net ordinal: `(net "GND")` replaced `(net 12 "GND")`.
    Parsers keyed on the old syntax read zero segments and zero pads, then reported
    `0 violations` as if the board were clean.
    """
    from mma_pcb_engine.ipc2152 import extract_pcb_net_min_widths_mm
    from mma_pcb_engine.netlist_linter import parse_kicad_pcb_to_netlist

    pcb = tmp_path / "k10.kicad_pcb"
    pcb.write_text(_KICAD10_BOARD, encoding="utf-8")

    widths = extract_pcb_net_min_widths_mm(pcb)
    assert widths, "KiCad 10 segments must be parsed, not silently skipped"
    assert "LOADNET0" in widths
    assert widths["LOADNET0"][0] == pytest.approx(0.6)

    model = parse_kicad_pcb_to_netlist(pcb)
    assert model.components, "footprints must parse"
    assert model.nets, "KiCad 10 pad nets must parse, not silently resolve to zero nets"
    assert {p.ref for p in model.nets["LOADNET0"]} == {"R1"}


def test_blind_spot_is_reported_when_a_mandatory_gate_inspects_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(b) A mandatory gate that inspects 0 items MUST raise AUDIT_BLIND_SPOT (P0).

    A gate returning no findings because its parser found nothing is a coverage
    failure, and must never be presented to the user as a clean pass.
    """
    from mma_pcb_engine import auditor as auditor_mod

    pcb = tmp_path / "k10.kicad_pcb"
    pcb.write_text(_KICAD10_BOARD, encoding="utf-8")

    # Force Gate G4 to inspect nothing, exactly as a broken parser would.
    monkeypatch.setattr(
        auditor_mod,
        "lint_netlist",
        lambda *a, **k: [],
    )
    monkeypatch.setattr(
        auditor_mod,
        "parse_kicad_pcb_to_netlist",
        lambda *a, **k: _EmptyNetlist(),
    )

    result = auditor_mod.run_board_audit(
        tmp_path,
        profile_name="agro_automotive_class3",
        stage="dvt",
        out_dir=tmp_path / "out",
        current_map={"LOADNET0": 10.0},
    )

    blind = [f for f in result.findings if f.code == "AUDIT_BLIND_SPOT"]
    assert blind, "a mandatory gate with items_checked == 0 must be flagged"
    assert all(f.severity == "P0" and f.blocking for f in blind)
    assert any(f.gate == "G4_NETLIST_LINTER" for f in blind)
    assert result.verdict == "NO-GO"
    assert result.gate_coverage["G3_PHYSICS_IPC2152"]["items_checked"] > 0


class _EmptyNetlist:
    """Stand-in for a netlist parser that silently returns nothing."""

    components: ClassVar[dict] = {}
    nets: ClassVar[dict] = {}
