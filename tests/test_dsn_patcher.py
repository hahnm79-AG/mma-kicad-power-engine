"""Tests for Specctra DSN plane protection and NetClass pin-stub preservation."""

from pathlib import Path

from mma_pcb_engine.dsn_patcher import (
    inject_netclass_pin_stubs,
    patch_dsn_file,
    protect_internal_planes,
)

SAMPLE_DSN = """(pcb demo_power_4l_2oz
  (structure
    (layer F.Cu (type signal))
    (layer In1.Cu (type signal))
    (layer In2.Cu (type signal))
    (layer B.Cu (type signal))
  )
  (network
    (net GND (pins U1-1 J1-2))
    (net +24V_IN (pins J1-1 K1-30))
    (class Power_HV +24V_IN)
    (class Power_LV +5V)
  )
)
"""


def test_protect_internal_planes() -> None:
    patched, layers = protect_internal_planes(SAMPLE_DSN)
    assert layers == ["In1.Cu", "In2.Cu"]
    assert "(layer In1.Cu (type power))" in patched
    assert "(layer In2.Cu (type power))" in patched
    assert "(layer F.Cu (type signal))" in patched


def test_inject_netclass_pin_stubs() -> None:
    patched, count, classes = inject_netclass_pin_stubs(
        SAMPLE_DSN,
        {"Power_HV": ["K1-30", "J1-1"], "Power_LV": ["U2-3"]},
    )
    assert count == 3
    assert set(classes) == {"Power_HV", "Power_LV"}
    assert "(net __pstub_1 (pins K1-30))" in patched
    assert "(class Power_HV __pstub_1 __pstub_2 +24V_IN)" in patched
    assert "(class Power_LV __pstub_3 +5V)" in patched


def test_patch_dsn_file_roundtrip(tmp_path: Path) -> None:
    dsn = tmp_path / "board.dsn"
    dsn.write_text(SAMPLE_DSN, encoding="utf-8")
    report = patch_dsn_file(
        dsn,
        excluded_pins_by_class={"Power_HV": ["K1-30"]},
    )
    assert report.planes_protected == ("In1.Cu", "In2.Cu")
    assert report.stubs_created == 1
    assert report.classes_updated == ("Power_HV",)
    content = dsn.read_text(encoding="utf-8")
    assert "(layer In2.Cu (type power))" in content
    assert "__pstub_1" in content
