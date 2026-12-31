"""Onda 2 tests: G4 external CAN termination, doctor hints, and Tier-1 experimental prototypes."""

from __future__ import annotations

import shutil
from pathlib import Path

from mma_pcb_engine.auditor import run_board_audit
from mma_pcb_engine.cli import run_doctor
from mma_pcb_engine.experimental_tier1 import (
    generate_pof_report,
    generate_thermal_2d_report,
    run_electrothermal_2d_pour,
    run_experimental_electrothermal,
    run_experimental_em_diff,
    run_experimental_pof,
)
from mma_pcb_engine.netlist_linter import (
    ComponentNode,
    NetlistModel,
    NetPin,
    lint_netlist,
)
from mma_pcb_engine.profile_loader import load_profile


def _can_model_without_term() -> NetlistModel:
    return NetlistModel(
        components={
            "U1": ComponentNode(ref="U1", value="TJA1051T", footprint="SOIC-8"),
            "J1": ComponentNode(ref="J1", value="CAN_CONN", footprint="Conn_01x02"),
        },
        nets={
            "CAN_H": [NetPin("U1", "7"), NetPin("J1", "1")],
            "CAN_L": [NetPin("U1", "6"), NetPin("J1", "2")],
        },
    )


def test_g4_can_external_termination_with_reason_is_auditable() -> None:
    profile = load_profile("agro_automotive_class3")
    model = _can_model_without_term()

    # Without declaration -> P1 NET_CAN_NO_120R_TERM
    f_no_decl = lint_netlist(model, profile, stage="evt", op_spec=None)
    assert any(f.code == "NET_CAN_NO_120R_TERM" and f.severity == "P1" for f in f_no_decl)

    # With empty reason -> still fail-closed P1 NET_CAN_NO_120R_TERM
    f_empty = lint_netlist(
        model, profile, stage="evt", op_spec={"can_termination": {"mode": "external", "reason": ""}}
    )
    assert any(f.code == "NET_CAN_NO_120R_TERM" and f.severity == "P1" for f in f_empty)

    # With valid reason -> auditable P2 NET_CAN_EXTERNAL_TERM_DECLARED (never hidden)
    f_valid = lint_netlist(
        model,
        profile,
        stage="evt",
        op_spec={
            "can_termination": {
                "mode": "external",
                "reason": "No intermediario ISO 11898-2; terminacao nos extremos CCU/SSU",
            }
        },
    )
    assert not any(f.code == "NET_CAN_NO_120R_TERM" for f in f_valid)
    assert any(f.code == "NET_CAN_EXTERNAL_TERM_DECLARED" and f.severity == "P2" for f in f_valid)


def test_doctor_reports_install_hints_and_profiles() -> None:
    report, code = run_doctor()
    assert code == 0
    assert report["status"] == "OK"
    ext = report["external_binaries"]
    assert isinstance(ext, dict)
    assert "install_hint_windows" in ext["kicad-cli"]
    assert "install_hint_linux" in ext["kicad-cli"]
    assert "java" not in ext  # FreeRouting removido do engine (2026-12-31)
    assert "kikit" in ext


def test_experimental_electrothermal_matches_ipc2152() -> None:
    res = run_experimental_electrothermal(current_a=5.0, width_mm=2.2, copper_oz=2.0)
    assert res.status == "PASS"
    assert res.relative_error_pct < 5.0
    assert res.ir_drop_mv > 0.0


def test_experimental_em_diff_returns_unevaluable_when_openems_absent() -> None:
    res = run_experimental_em_diff(target_z_diff_ohm=120.0)
    assert res.z_diff_ref_ohm > 50.0
    if res.solver == "openems_missing":
        assert res.status == "UNEVALUABLE"
        assert "openems" in res.install_hint.lower()


def test_experimental_pof_engelmaier_and_iso16750_vibration() -> None:
    small_res = run_experimental_pof(package_length_mm=2.0, delta_t_c=60.0, mass_g=0.05)
    assert small_res.cycles_to_failure_nf50 > 1000.0
    assert small_res.vibration_risk == "LOW"

    heavy_relay = run_experimental_pof(package_length_mm=25.0, delta_t_c=85.0, mass_g=35.0, g_rms=8.0)
    assert heavy_relay.vibration_risk.startswith("HIGH")


def test_g10_unfilled_zone_forces_fail_status_with_p0(tmp_path: Path) -> None:
    """Regression: an unfilled copper zone MUST force G10_CAM_LVS == FAIL (never PASS)."""
    demo_dir = Path(__file__).resolve().parent.parent / "examples" / "demo_power_4l_2oz"
    board_copy = tmp_path / "board_unfilled"
    shutil.copytree(demo_dir, board_copy)
    pcb = board_copy / "demo_power_4l_2oz.kicad_pcb"
    text = pcb.read_text(encoding="utf-8")
    unfilled_zone = (
        '\n  (zone (net 1) (net_name "GND") (layer "In1.Cu") (hatch edge 0.5)\n'
        "    (polygon (pts (xy 10 10) (xy 90 10) (xy 90 70) (xy 10 70)))\n"
        "  )\n)\n"
    )
    pcb.write_text(text.rstrip()[:-1] + unfilled_zone, encoding="utf-8")

    res = run_board_audit(board_copy, stage="evt", out_dir=tmp_path / "out_g10")
    assert res.verdict == "NO-GO"
    assert res.gate_statuses is not None
    assert res.gate_statuses["G10_CAM_LVS"] == "FAIL"
    g10_p0 = [f for f in res.findings if f.gate == "G10_CAM_LVS" and f.severity == "P0"]
    assert g10_p0
    assert "Pressionar B / Refill All Zones no KiCad" in g10_p0[0].acao_corretiva


def test_electrothermal_2d_pour_matches_analytical_ir_drop_and_ipc2152(tmp_path: Path) -> None:
    """Validate 2D FD copper pour solver against R = rho*L/A and IPC-2152."""
    r2d = run_electrothermal_2d_pour(current_a=30.0, length_mm=50.0, width_mm=15.0, copper_oz=2.0)
    assert r2d.status == "PASS"
    assert r2d.ir_drop_error_pct < 1.0
    assert r2d.dt_error_pct < 5.0
    assert r2d.max_current_density_a_mm2 > 0.0

    demo_dir = Path(__file__).resolve().parent.parent / "examples" / "demo_power_4l_2oz"
    t_rep = generate_thermal_2d_report(demo_dir, tmp_path / "tier1_out")
    p_rep = generate_pof_report(demo_dir, tmp_path / "tier1_out")
    assert Path(t_rep["json_path"]).exists()
    assert Path(t_rep["md_path"]).exists()
    assert t_rep["nets_analyzed"] > 0
    assert Path(p_rep["json_path"]).exists()
    assert Path(p_rep["md_path"]).exists()
    assert p_rep["components_screened"] > 0
