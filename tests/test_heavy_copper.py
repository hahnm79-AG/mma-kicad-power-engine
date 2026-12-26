"""Tests for heavy-copper clustering, clearance segregation, and B.Cu backbone."""

from mma_pcb_engine.heavy_copper import (
    PadPoint,
    build_chained_bcu_backbone,
    cluster_pads_by_y,
    find_duplicate_non_gnd_smd_bridges,
    segregate_local_clearance_mm,
)
from mma_pcb_engine.plane_fanout import (
    ISLAND_REMOVAL_MODE_ALWAYS,
    RectRuleArea,
    plan_safe_plane_fanout,
    zone_fill_policy,
)


def test_segregate_local_clearance_respects_ipc_floor() -> None:
    assert segregate_local_clearance_mm("GND", 0.10) == 0.22
    assert segregate_local_clearance_mm("Power_LV", 0.15) == 0.26
    assert segregate_local_clearance_mm("Power_HV", 0.30) == 0.52
    assert segregate_local_clearance_mm("Power_HV", 0.65) == 0.65


def test_cluster_pads_by_y_splits_over_25mm() -> None:
    pads = [
        PadPoint("K1", "30", "+24V", 10.0, 10.0),
        PadPoint("K1", "87", "+24V", 20.0, 30.0),
        PadPoint("J1", "1", "+24V", 25.0, 70.0),
    ]
    clusters = cluster_pads_by_y(pads, max_y_delta_mm=25.0)
    assert len(clusters) == 2
    assert len(clusters[0]) == 2
    assert len(clusters[1]) == 1


def test_duplicate_non_gnd_smd_bridges() -> None:
    pads = [
        PadPoint("Q1", "2", "DRAIN", 40.0, 20.0, is_smd=True),
        PadPoint("Q1", "4", "DRAIN", 40.0, 24.0, is_smd=True),
        PadPoint("U1", "1", "GND", 10.0, 10.0, is_smd=True),
        PadPoint("U1", "2", "GND", 12.0, 10.0, is_smd=True),
    ]
    bridges = find_duplicate_non_gnd_smd_bridges(pads)
    assert len(bridges) == 1
    assert bridges[0].net == "DRAIN"
    assert bridges[0].locked is True


def test_chained_bcu_backbone_and_safe_fanout() -> None:
    pads = [
        PadPoint("K1", "30", "+24V", 10.0, 15.0),
        PadPoint("K2", "30", "+24V", 30.0, 25.0),
    ]
    segs = build_chained_bcu_backbone(pads, board_bbox_mm=(0.0, 0.0, 100.0, 80.0))
    assert len(segs) == 2
    assert all(s.layer == "B.Cu" and s.locked and s.width_mm == 1.20 for s in segs)

    keepout = RectRuleArea(10.0, 9.0, 13.0, 11.0, forbid_vias=True)
    via = plan_safe_plane_fanout((10.0, 10.0), "GND", rule_areas=[keepout])
    assert via is not None
    assert via.locked is True
    assert via.x_mm == 9.0  # +1.0 blocked by keepout, falls back to -1.0

    policy = zone_fill_policy("Power_HV")
    assert policy["local_clearance_mm"] == 0.52
    assert policy["island_removal_mode"] == ISLAND_REMOVAL_MODE_ALWAYS
