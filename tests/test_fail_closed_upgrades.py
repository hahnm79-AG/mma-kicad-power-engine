"""Tests for Fail-Closed Engine Upgrades (FreeRouting hardening, G10 CAM LVS, G8 Q(x))."""

from pathlib import Path

from mma_pcb_engine.cam_lvs_gate import (
    check_copper_zones_filled,
    parse_ipcd356_nets,
    run_cam_lvs_gate,
)
from mma_pcb_engine.dsn_patcher import inject_padstack_attach_off
from mma_pcb_engine.router_orchestrator import (
    build_tracemaker_command,
    detect_available_routers,
    hardened_freerouting_args,
)
from mma_pcb_engine.spice_pvt_engine import (
    check_spice_log_convergence,
    load_mlcc_dcbias_catalog,
    mlcc_effective_capacitance_uf,
)

SAMPLE_DSN_PADSTACK = """(pcb demo
  (library
    (padstack "Via[0-3]_650:300_um"
      (shape (circle F.Cu 650))
      (attach on)
    )
    (padstack "SMD_0805"
      (shape (rect F.Cu -500 -500 500 500))
      (attach on)
    )
  )
)
"""

SAMPLE_IPC356 = """P  JOB   DEMO
327VBAT              U1    -1   X+010000Y+020000
327VBAT              C1    -1   X+011000Y+020000
327GND               U1    -2   X+010000Y+018000
327GND               C1    -2   X+011000Y+018000
999
"""


def test_inject_padstack_attach_off_only_touches_vias() -> None:
    patched, count = inject_padstack_attach_off(SAMPLE_DSN_PADSTACK)
    assert count == 1
    assert '(padstack "Via[0-3]_650:300_um"' in patched
    assert "(attach off)" in patched
    # SMD padstack must remain untouched
    assert '(padstack "SMD_0805"\n      (shape (rect F.Cu -500 -500 500 500))\n      (attach on)' in patched


def test_router_orchestrator_hardened_flags() -> None:
    args = hardened_freerouting_args()
    assert "--gui.enabled=false" in args
    assert "--router.automatic_neckdown=false" in args
    assert "--router.copperToEdgeClearanceUm=500" in args

    tm = build_tracemaker_command("board.kicad_pcb", output_path="out.kicad_pcb")
    assert "--keep-vias-off-pads" in tm

    caps = detect_available_routers()
    assert caps.preferred_router in ("tracemaker", "fastroute", "kicad_routing_tools", "freerouting")


def test_cam_lvs_gate_pass_fail_and_unevaluable(tmp_path: Path) -> None:
    ipc = tmp_path / "board.d356"
    ipc.write_text(SAMPLE_IPC356, encoding="utf-8")

    parsed = parse_ipcd356_nets(ipc)
    assert set(parsed.keys()) == {"VBAT", "GND"}

    # PASS case
    sch_ok = {
        "VBAT": {("U1", "-1"), ("C1", "-1")},
        "GND": {("U1", "-2"), ("C1", "-2")},
    }
    rep_ok = run_cam_lvs_gate(ipc, sch_ok)
    assert rep_ok.status == "PASS"
    assert len(rep_ok.findings) == 0

    # FAIL case (missing pin)
    sch_bad = {
        "VBAT": {("U1", "-1"), ("C1", "-1"), ("R1", "-1")},
    }
    rep_bad = run_cam_lvs_gate(ipc, sch_bad)
    assert rep_bad.status == "FAIL"
    assert any(f.code == "CAM_LVS_MISSING_PIN" for f in rep_bad.findings)

    # UNEVALUABLE case (anti-silent-zero)
    empty_ipc = tmp_path / "empty.d356"
    empty_ipc.write_text("P  JOB EMPTY\n999\n", encoding="utf-8")
    rep_empty = run_cam_lvs_gate(empty_ipc, sch_ok)
    assert rep_empty.status == "UNEVALUABLE"
    assert any(f.code == "CAM_LVS_UNEVALUABLE" for f in rep_empty.findings)


def test_check_copper_zones_filled_catches_unfilled_zone(tmp_path: Path) -> None:
    pcb = tmp_path / "unfilled.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb\n  (zone (net 1) (net_name "GND") (layer "In1.Cu") (polygon (pts (xy 0 0))))\n)\n',
        encoding="utf-8",
    )
    findings = check_copper_zones_filled(pcb)
    assert len(findings) == 1
    assert findings[0].code == "CAM_UNFILLED_COPPER_ZONE"


def test_mlcc_hyperbolic_dc_bias_and_spice_convergence_guard() -> None:
    cat = load_mlcc_dcbias_catalog()
    assert "CL31B106KBHNNNE" in cat
    p = cat["CL31B106KBHNNNE"]
    c_0v = mlcc_effective_capacitance_uf(
        0.0, c0_uf=p["c0_uf"], c_sat_uf=p["c_sat_uf"], v_th_v=p["v_th_v"], v_tra_v=p["v_tra_v"]
    )
    c_24v = mlcc_effective_capacitance_uf(
        24.0, c0_uf=p["c0_uf"], c_sat_uf=p["c_sat_uf"], v_th_v=p["v_th_v"], v_tra_v=p["v_tra_v"]
    )
    assert c_0v > c_24v > 0.0

    ok, err = check_spice_log_convergence("v(out) = 2.65\n")
    assert ok and err is None

    ok_bad, err_bad = check_spice_log_convergence("doAnalyses: TRAN: Timestep too small\n")
    assert not ok_bad
    assert err_bad == "timestep too small"
