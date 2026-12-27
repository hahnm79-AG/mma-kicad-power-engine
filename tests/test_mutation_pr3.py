"""PR #3 Mutation tests: SKiDL LVS, 8-Corner PVT/SPICE, Diff-Pair SI/Impedance, and HW-FW Codegen."""

from __future__ import annotations

import json
from pathlib import Path

from mma_pcb_engine.em_si_gate import run_em_si_gate
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.hw_contract import export_hardware_pin_contract
from mma_pcb_engine.hw_contract_codegen import generate_c_header_from_contract
from mma_pcb_engine.kicad_gate import run_kicad_gate
from mma_pcb_engine.profile_loader import load_profile
from mma_pcb_engine.spice_pvt_engine import run_spice_pvt_gate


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
