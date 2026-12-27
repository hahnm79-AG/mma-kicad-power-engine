"""Anti-false-pass mutation testing suite and unit tests for Wave P0 gates."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

from mma_pcb_engine.auditor import audit_bom_supply_chain, run_board_audit
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.hw_contract import build_hardware_pin_contract
from mma_pcb_engine.ipc2152 import (
    audit_ipc2152_pcb,
    estimate_temp_rise_c,
    min_trace_width_mm,
)
from mma_pcb_engine.kicad_gate import (
    evaluate_gate_counts,
    parse_drc_json,
    run_kicad_gate,
)
from mma_pcb_engine.profile_loader import (
    ProfileValidationError,
    load_profile,
    validate_stage,
)


def _load_fab_module():
    fab_path = Path(__file__).resolve().parents[1] / "manufacturing" / "run_fab_pipeline.py"
    spec = importlib.util.spec_from_file_location("run_fab_pipeline", fab_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_mutant_missing_schematic(tmp_path: Path) -> None:
    """Mutant 1: PCB without .kicad_sch MUST fail with FAIL_ERC_OR_MISSING_SCH."""
    pcb = tmp_path / "orphan_board.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20240108) (net 0 ""))\n', encoding="utf-8")

    report = run_kicad_gate(pcb, sch_path=None, stage="evt")
    assert report.passed is False
    assert report.missing_schematic is True
    assert report.exit_code == ExitCode.FAIL_ERC_OR_MISSING_SCH


@pytest.mark.parametrize("stage", ["evt", "dvt", "pvt"])
def test_mutant_drc_warning_only(stage: str) -> None:
    """Mutant 2: DRC with 0 errors and 1 warning MUST fail in evt/dvt/pvt."""
    drc_payload = {
        "violations": [
            {
                "type": "silk_over_copper",
                "severity": "warning",
                "description": "Silkscreen clipped by solder mask",
            }
        ],
        "unconnected_items": [],
        "exclusions": [],
    }
    drc_err, drc_warn, drc_unconn, drc_excl = parse_drc_json(drc_payload)
    assert drc_err == 0
    assert drc_warn == 1

    report = evaluate_gate_counts(
        pcb_path="mutant.kicad_pcb",
        sch_path="mutant.kicad_sch",
        erc_errors=0,
        erc_warnings=0,
        erc_exclusions=0,
        drc_errors=drc_err,
        drc_warnings=drc_warn,
        drc_unconnected=drc_unconn,
        drc_exclusions=drc_excl,
        stage=stage,
    )
    assert report.passed is False
    assert report.exit_code == ExitCode.FAIL_DRC_OR_PARITY


def test_mutant_validar_lcsc_bom(tmp_path: Path) -> None:
    """Mutant 3: BOM containing VALIDAR_LCSC MUST fail with FAIL_BOM_SUPPLY_CHAIN."""
    bom_csv = tmp_path / "board_bom.csv"
    bom_csv.write_text(
        "Reference,Value,Footprint,MPN,LCSC\n"
        "C1,100nF,C_0805,CL21B104KBCNNNC,VALIDAR_LCSC\n",
        encoding="utf-8",
    )
    profile = load_profile("agro_automotive_class3")
    policy = profile.policy_for_stage("evt")
    findings = audit_bom_supply_chain(tmp_path, profile, blocking=policy.bom_block_placeholders)

    assert len(findings) >= 1
    assert any(f.severity == "P0" and f.blocking and "VALIDAR_LCSC" in f.message for f in findings)

    # Also verify full audit returns FAIL_BOM_SUPPLY_CHAIN when G1 passes
    pcb = tmp_path / "board.kicad_pcb"
    sch = tmp_path / "board.kicad_sch"
    pcb.write_text('(kicad_pcb (version 20240108) (net 0 ""))\n', encoding="utf-8")
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")
    fake_g1 = evaluate_gate_counts(
        pcb_path=str(pcb),
        sch_path=str(sch),
        erc_errors=0,
        erc_warnings=0,
        erc_exclusions=0,
        drc_errors=0,
        drc_warnings=0,
        drc_unconnected=0,
        drc_exclusions=0,
        stage="evt",
    )
    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=fake_g1):
        res = run_board_audit(tmp_path, profile_name="agro_automotive_class3", stage="evt", out_dir=tmp_path / "out")
    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_BOM_SUPPLY_CHAIN


def test_mutant_missing_fab_tool(tmp_path: Path) -> None:
    """Mutant 4: Fab pipeline without kikit/kibot in PATH MUST fail with ERR_ENV_OR_TOOL_MISSING."""
    fab_mod = _load_fab_module()
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n", encoding="utf-8")

    with patch("shutil.which", return_value=None):
        rc = fab_mod.run_fab_pipeline(pcb, tmp_path / "fab_out", dry_run=False)
    assert rc == int(ExitCode.ERR_ENV_OR_TOOL_MISSING)
    assert rc != 0


def test_mutant_under_width_30a_trace(tmp_path: Path) -> None:
    """Mutant 5: 30 A on 2.2 mm (2 oz) trace MUST fail with FAIL_PHYSICS_IPC2152."""
    pcb = tmp_path / "power_board.kicad_pcb"
    sch = tmp_path / "power_board.kicad_sch"
    pcb.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "+24V_IN")\n'
        '  (segment (start 10 10) (end 50 10) (width 2.2) (layer "F.Cu") (net 1))\n'
        ')\n',
        encoding="utf-8",
    )
    sch.write_text('(kicad_sch (version 20231120))\n', encoding="utf-8")

    checks = audit_ipc2152_pcb(pcb, {"+24V_IN": 30.0}, max_temp_rise_c=20.0, default_copper_oz=2.0)
    assert len(checks) == 1
    chk = checks[0]
    assert chk.passed is False
    assert chk.estimated_temp_rise_c > 20.0
    assert chk.min_required_width_mm > 2.2
    assert min_trace_width_mm(30.0, 20.0, 2.0, False) > 10.0
    assert estimate_temp_rise_c(30.0, 2.2, 2.0, False) > 100.0

    fake_g1 = evaluate_gate_counts(
        pcb_path=str(pcb),
        sch_path=str(sch),
        erc_errors=0,
        erc_warnings=0,
        erc_exclusions=0,
        drc_errors=0,
        drc_warnings=0,
        drc_unconnected=0,
        drc_exclusions=0,
        stage="evt",
    )
    with patch("mma_pcb_engine.auditor.run_kicad_gate", return_value=fake_g1):
        res = run_board_audit(
            tmp_path,
            profile_name="agro_automotive_class3",
            stage="evt",
            out_dir=tmp_path / "out",
            current_map={"+24V_IN": 30.0},
        )
    assert res.verdict == "NO-GO"
    assert res.exit_code == ExitCode.FAIL_PHYSICS_IPC2152


@pytest.mark.parametrize(
    "profile_name",
    [
        "agro_automotive_class3",
        "industrial_class2",
        "aerospace_dal_a",
        "medical_iec60601",
    ],
)
def test_profile_loader_valid_profiles(profile_name: str) -> None:
    """All 4 bundled YAML mission profiles must load and validate cleanly."""
    prof = load_profile(profile_name)
    assert prof.profile_id == profile_name
    for st in ("proto", "evt", "dvt", "pvt"):
        assert prof.policy_for_stage(st).stage == st


def test_profile_loader_corrupted_fails_closed(tmp_path: Path) -> None:
    """Corrupted or incomplete YAML profile MUST raise ProfileValidationError."""
    bad = tmp_path / "bad_profile.yaml"
    bad.write_text("profile_id: broken\nipc_class: 99\n", encoding="utf-8")
    with pytest.raises(ProfileValidationError):
        load_profile(bad)

    with pytest.raises(ProfileValidationError):
        validate_stage("invalid_stage")


def test_hw_contract_deterministic_sha256(tmp_path: Path) -> None:
    """Hardware-firmware contract SHA-256 must be 100% deterministic across calls."""
    sch = tmp_path / "ecu.kicad_sch"
    pcb = tmp_path / "ecu.kicad_pcb"
    sch.write_text(
        '(kicad_sch (version 20231120) (title_block (rev "2.1"))\n'
        '  (symbol (property "Reference" "U1") (property "Value" "ESP32-S3-WROOM-1"))\n'
        '  (symbol (property "Reference" "J1") (property "Value" "Conn_01x04"))\n'
        '  (global_label "CAN_TX")\n'
        '  (global_label "+24V_IN")\n'
        ')\n',
        encoding="utf-8",
    )
    pcb.write_text(
        '(kicad_pcb (version 20240108) (net 1 "+24V_IN") (net 2 "GND") (net 3 "CAN_TX"))\n',
        encoding="utf-8",
    )

    c1 = build_hardware_pin_contract(tmp_path, pcb_path=pcb, sch_path=sch)
    c2 = build_hardware_pin_contract(tmp_path, pcb_path=pcb, sch_path=sch)
    assert c1["contract_sha256"] == c2["contract_sha256"]
    assert len(c1["contract_sha256"]) == 64
    assert c1["revision"] == "2.1"
    assert len(c1["mcus"]) == 1
    assert len(c1["connectors"]) == 1
    assert "+24V_IN" in c1["power_rails"]
