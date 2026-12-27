"""Tests for inject_smd_via_keepouts, plan_smd_dogbone_fanout, and return_via_stitcher."""

from pathlib import Path

from mma_pcb_engine.dsn_patcher import (
    inject_smd_via_keepouts,
    patch_dsn_file,
    plan_smd_dogbone_fanout,
)
from mma_pcb_engine.emc_esd_gate import run_emc_esd_gate
from mma_pcb_engine.profile_loader import load_profile
from mma_pcb_engine.return_via_stitcher import stitch_return_vias

SAMPLE_PCB = """(kicad_pcb (version 20240108) (generator pcbnew)
  (net 0 "")
  (net 1 "GND")
  (net 2 "CAN1_H")
  (net 3 "SPI_CLK")
  (gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts"))
  (footprint "Package_QFN:QFN-16_EP"
    (at 20 15)
    (property "Reference" "U1")
    (property "Value" "CAN_IC")
    (pad "1" smd rect (at -2.0 -1.0) (size 0.8 0.4) (layers "F.Cu" "F.Mask") (net 2 "CAN1_H"))
    (pad "2" smd rect (at -2.0 1.0) (size 0.8 0.4) (layers "F.Cu" "F.Mask") (net 3 "SPI_CLK"))
    (pad "EP" smd rect (at 0.0 0.0) (size 3.0 3.0) (layers "F.Cu" "F.Mask") (net 1 "GND"))
  )
  (segment (start 18.0 14.0) (end 12.0 14.0) (width 0.25) (layer "F.Cu") (net 2))
  (via (at 12.0 14.0) (size 0.65) (drill 0.30) (layers "F.Cu" "B.Cu") (net 2))
  (via (at 12.0 20.0) (size 0.65) (drill 0.30) (layers "F.Cu" "B.Cu") (net 3))
)
"""

SAMPLE_DSN = """(pcb test_board
  (resolution um 10)
  (structure
    (layer F.Cu (type signal))
    (layer In1.Cu (type signal))
    (layer In2.Cu (type signal))
    (layer B.Cu (type signal))
  )
  (network
    (net GND (pins U1-EP))
    (net CAN1_H (pins U1-1))
  )
)
"""


def test_inject_smd_via_keepouts_exempts_thermal_pad(tmp_path: Path) -> None:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(SAMPLE_PCB, encoding="utf-8")

    patched, count = inject_smd_via_keepouts(SAMPLE_DSN, pcb)
    # 2 signal SMD pads get keepouts; EP thermal pad is exempt
    assert count == 2
    assert patched.count("(keepout (type via)") == 2


def test_patch_dsn_file_with_pcb_path(tmp_path: Path) -> None:
    pcb = tmp_path / "board.kicad_pcb"
    dsn = tmp_path / "board.dsn"
    pcb.write_text(SAMPLE_PCB, encoding="utf-8")
    dsn.write_text(SAMPLE_DSN, encoding="utf-8")

    report = patch_dsn_file(dsn, pcb_path=pcb)
    assert report.via_at_smd == "off"
    assert report.smd_via_keepouts == 2
    content = dsn.read_text(encoding="utf-8")
    assert "(via_at_smd off)" in content
    assert "(keepout (type via)" in content


def test_plan_smd_dogbone_fanout_class3(tmp_path: Path) -> None:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(SAMPLE_PCB, encoding="utf-8")

    fanouts = plan_smd_dogbone_fanout(pcb, target_nets=["CAN1_H", "SPI_CLK"])
    assert len(fanouts) == 2
    for f in fanouts:
        assert f.via_size_mm >= 0.65
        assert (f.via_size_mm - f.via_drill_mm) / 2.0 >= 0.15


def test_return_via_stitcher_eliminates_emc_missing_return_via(tmp_path: Path) -> None:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(SAMPLE_PCB, encoding="utf-8")
    profile = load_profile("agro_automotive_class3")

    before = [
        f for f in run_emc_esd_gate(pcb, profile, stage="dvt") if f.code == "EMC_MISSING_RETURN_VIA"
    ]
    assert len(before) == 2

    report = stitch_return_vias(pcb, profile=profile, max_distance_mm=1.30)
    assert report.critical_vias_checked == 2
    assert report.stitched_count == 2
    assert report.unresolved_count == 0
    for sv in report.inserted_vias:
        assert sv.distance_mm <= 1.30
        assert sv.size_mm >= 0.65
        assert sv.drill_mm == 0.30

    after = [
        f for f in run_emc_esd_gate(pcb, profile, stage="dvt") if f.code == "EMC_MISSING_RETURN_VIA"
    ]
    assert len(after) == 0
