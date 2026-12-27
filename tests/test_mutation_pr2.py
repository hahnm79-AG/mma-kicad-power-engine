"""PR #2 Anti-False-Pass Mutation Testing Suite (Gates G4, G5, G6, G7)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from mma_pcb_engine.auditor import run_board_audit
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.kicad_gate import evaluate_gate_counts


def _passing_g1(pcb: Path, sch: Path, stage: str = "dvt"):
    return evaluate_gate_counts(
        pcb_path=str(pcb),
        sch_path=str(sch),
        erc_errors=0,
        erc_warnings=0,
        erc_exclusions=0,
        drc_errors=0,
        drc_warnings=0,
        drc_unconnected=0,
        drc_exclusions=0,
        stage=stage,
    )


def test_mutant_mlcc_near_mounting_hole(tmp_path: Path) -> None:
    """Mutant PR2-1: MLCC 0805 at 1.0 mm from M3 hole MUST fail with FAIL_DFX_YIELD_MECHANICAL."""
    pcb = tmp_path / "mlcc_stress.kicad_pcb"
    sch = tmp_path / "mlcc_stress.kicad_sch"
    # M3 hole at (10, 10) with drill 3.2 mm (radius 1.6 mm); MLCC 0805 at (12.6, 10) -> 1.0 mm edge dist
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (footprint "MountingHole:MountingHole_3.2mm_M3" (at 10 10)\n'
        '    (property "Reference" "H1")\n'
        '    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2))\n'
        '  )\n'
        '  (footprint "Capacitor_SMD:C_0805_2012Metric" (at 12.6 10)\n'
        '    (property "Reference" "C1")\n'
        '    (property "Value" "100nF 50V")\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")

    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=_passing_g1(pcb, sch, "dvt")):
        res = run_board_audit(tmp_path, profile_name="agro_automotive_class3", stage="dvt", out_dir=tmp_path / "out")

    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_DFX_YIELD_MECHANICAL
    assert any(f.code == "DFX_MLCC_STRESS_HOLE" and f.severity == "P0" for f in res.findings)


def test_mutant_back_powering_12v_to_3v3(tmp_path: Path) -> None:
    """Mutant PR2-2: 12V net tied directly to 3.3V MCU pin MUST fail with FAIL_NETLIST_LINTER."""
    pcb = tmp_path / "backpower.kicad_pcb"
    sch = tmp_path / "backpower.kicad_sch"
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "+12V_IGN")\n'
        '  (footprint "RF_Module:ESP32-S3-WROOM-1" (at 50 50)\n'
        '    (property "Reference" "U1")\n'
        '    (property "Value" "ESP32-S3-WROOM-1")\n'
        '    (pad "4" smd rect (at 0 0) (size 1 1) (net 1 "+12V_IGN"))\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")

    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=_passing_g1(pcb, sch, "evt")):
        res = run_board_audit(tmp_path, profile_name="agro_automotive_class3", stage="evt", out_dir=tmp_path / "out")

    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_NETLIST_LINTER
    assert any(f.code == "NET_BACK_POWERING" and f.severity == "P0" for f in res.findings)


def test_mutant_esd_long_stub_or_missing(tmp_path: Path) -> None:
    """Mutant PR2-3: TVS with 8.0 mm stub on CAN connector MUST fail with FAIL_EMC_ESD_ISOLATION."""
    pcb = tmp_path / "esd_stub.kicad_pcb"
    sch = tmp_path / "esd_stub.kicad_sch"
    # Connector J1 at (10, 10), IC U2 at (40, 10), TVS D1 at (20, 18) -> 8.0 mm perpendicular stub
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "CANH")\n'
        '  (footprint "Connector:JST_XH_2" (at 10 10)\n'
        '    (property "Reference" "J1")\n'
        '    (property "Value" "CAN_CONN")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (net 1 "CANH"))\n'
        '  )\n'
        '  (footprint "Diode_SMD:D_SOD-323" (at 20 18)\n'
        '    (property "Reference" "D1")\n'
        '    (property "Value" "PESD2CAN_TVS")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (net 1 "CANH"))\n'
        '  )\n'
        '  (footprint "Package_SO:SOIC-8" (at 40 10)\n'
        '    (property "Reference" "U2")\n'
        '    (property "Value" "TJA1051T")\n'
        '    (pad "7" smd rect (at 0 0) (size 1 1) (net 1 "CANH"))\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")

    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=_passing_g1(pcb, sch, "evt")):
        res = run_board_audit(tmp_path, profile_name="agro_automotive_class3", stage="evt", out_dir=tmp_path / "out")

    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_EMC_ESD_ISOLATION
    assert any(f.code == "EMC_ESD_STUB_VIOLATION" and f.severity == "P0" for f in res.findings)


def test_mutant_missing_return_via_stitching(tmp_path: Path) -> None:
    """Mutant PR2-4: CANH layer-transition via with no GND via within 10 mm MUST fail in dvt."""
    pcb = tmp_path / "no_stitch.kicad_pcb"
    sch = tmp_path / "no_stitch.kicad_sch"
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "CANH")\n'
        '  (net 2 "GND")\n'
        '  (via (at 20 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))\n'
        '  (via (at 40 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))\n'
        ')\n',
        encoding="utf-8",
    )
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")

    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=_passing_g1(pcb, sch, "dvt")):
        res = run_board_audit(tmp_path, profile_name="agro_automotive_class3", stage="dvt", out_dir=tmp_path / "out")

    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_EMC_ESD_ISOLATION
    assert any(f.code == "EMC_MISSING_RETURN_VIA" and f.severity == "P0" for f in res.findings)


def test_mutant_trace_crossing_isolation_moat(tmp_path: Path) -> None:
    """Mutant PR2-5: Trace crossing galvanic isolation keepout moat MUST fail with FAIL_EMC_ESD_ISOLATION."""
    pcb = tmp_path / "moat_cross.kicad_pcb"
    sch = tmp_path / "moat_cross.kicad_sch"
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "HV_SIGNAL")\n'
        '  (zone (net 0) (layer "F.Cu")\n'
        '    (keepout (tracks not_allowed) (vias not_allowed) (copperpour not_allowed))\n'
        '    (polygon (pts (xy 25 0) (xy 30 0) (xy 30 50) (xy 25 50)))\n'
        '  )\n'
        '  (segment (start 10 25) (end 45 25) (width 0.3) (layer "F.Cu") (net 1))\n'
        ')\n',
        encoding="utf-8",
    )
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")

    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=_passing_g1(pcb, sch, "evt")):
        res = run_board_audit(tmp_path, profile_name="agro_automotive_class3", stage="evt", out_dir=tmp_path / "out")

    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_EMC_ESD_ISOLATION
    assert any(f.code == "EMC_ISOLATION_MOAT_CROSSING" and f.severity == "P0" for f in res.findings)


def test_mutant_capacitor_derating_violation(tmp_path: Path) -> None:
    """Mutant PR2-6: 16V capacitor on 12V/16V continuous (36V load dump) MUST fail with FAIL_DERATING_PVT."""
    pcb = tmp_path / "cap_derate.kicad_pcb"
    sch = tmp_path / "cap_derate.kicad_sch"
    bom = tmp_path / "board_bom.csv"
    pcb.write_text('(kicad_pcb (version 20240108) (net 0 ""))\n', encoding="utf-8")
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")
    bom.write_text(
        "Reference,Value,Footprint,MPN,Net\n"
        "C10,10uF 16V X7R MLCC,C_0805,CL21B106KOQNNNE,+12V_BUS\n",
        encoding="utf-8",
    )

    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=_passing_g1(pcb, sch, "evt")):
        res = run_board_audit(
            tmp_path,
            profile_name="agro_automotive_class3",
            stage="evt",
            out_dir=tmp_path / "out",
            op_spec={
                "capacitors": [
                    {
                        "ref": "C10",
                        "description": "10uF 16V X7R MLCC",
                        "v_rated": 16.0,
                        "v_op_max": 16.0,
                    }
                ]
            },
        )

    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_DERATING_PVT
    assert any(f.code == "DERATING_CAP_VOLTAGE" and f.severity == "P0" for f in res.findings)
