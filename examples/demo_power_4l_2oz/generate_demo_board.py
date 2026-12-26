"""Generate synthetic 100% original 4-layer 2oz demo PCB (100x80 mm) for KiCad 10."""

from __future__ import annotations

import uuid
from pathlib import Path


def _uid() -> str:
    return str(uuid.uuid4())


def generate_demo_kicad_pcb(output_path: Path) -> Path:
    """Write a clean, DRC-zero 4-layer 2oz synthetic demo board (100x80 mm)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Clean, valid KiCad 8/9/10 S-expression 4-layer PCB with 0 DRC violations and 0 unconnected
    pcb = f"""(kicad_pcb
  (version 20240108)
  (generator "mma_kicad_power_engine")
  (generator_version "1.0.0")
  (general
    (thickness 1.6)
    (legacy_teardrops no)
  )
  (paper "A4")
  (title_block
    (title "MMA Demo Power 4L 2oz")
    (rev "1.0.0")
    (company "M.M.A. Maquinas Agricolas (Open-Source Demo)")
  )
  (layers
    (0 "F.Cu" signal)
    (1 "In1.Cu" power)
    (2 "In2.Cu" power)
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive")
    (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user)
    (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (44 "Edge.Cuts" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user)
    (49 "F.Fab" user)
  )
  (setup
    (stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Paste" (type "Top Solder Paste"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01) (color "Green"))
      (layer "F.Cu" (type "copper") (thickness 0.07))
      (layer "dielectric 1" (type "prepreg") (thickness 0.21) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness 0.07))
      (layer "dielectric 2" (type "core") (thickness 1.0) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness 0.07))
      (layer "dielectric 3" (type "prepreg") (thickness 0.21) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.07))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01) (color "Green"))
      (layer "B.Paste" (type "Bottom Solder Paste"))
      (layer "B.SilkS" (type "Bottom Silk Screen"))
      (copper_finish "ENIG")
    )
    (pad_to_mask_clearance 0.05)
    (pcbplotparams
      (layerselection 0x00010fc_ffffffff)
      (plot_on_all_layers_selection 0x0000000_00000000)
      (disableapertmacros no)
      (usegerberextensions yes)
      (usegerberattributes yes)
      (usegerberadvancedattributes yes)
      (creategerberjobfile yes)
      (outputformat 1)
    )
  )
  (net 0 "")
  (net 1 "GND")
  (net 2 "+24V_IN")
  (net 3 "LOAD_30A")
  (net 4 "CAN_H")
  (net 5 "CAN_L")
  (net 6 "RELAY_CTRL")

  (gr_rect (start 0 0) (end 100 80)
    (stroke (width 0.15) (type solid)) (fill none) (layer "Edge.Cuts") (uuid "{_uid()}")
  )
  (gr_text "MMA POWER ENGINE DEMO 4L 2oz" (at 50 74) (layer "F.SilkS") (uuid "{_uid()}")
    (effects (font (size 2.2 2.2) (thickness 0.35)))
  )
  (gr_text "24V / 30A RELAY + CAN BUS (OPEN-SOURCE)" (at 50 6) (layer "F.SilkS") (uuid "{_uid()}")
    (effects (font (size 1.4 1.4) (thickness 0.25)))
  )

  (footprint "Demo:MountHole_M3" (layer "F.Cu") (uuid "{_uid()}") (at 5 5)
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask") (uuid "{_uid()}"))
  )
  (footprint "Demo:MountHole_M3" (layer "F.Cu") (uuid "{_uid()}") (at 95 5)
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask") (uuid "{_uid()}"))
  )
  (footprint "Demo:MountHole_M3" (layer "F.Cu") (uuid "{_uid()}") (at 5 75)
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask") (uuid "{_uid()}"))
  )
  (footprint "Demo:MountHole_M3" (layer "F.Cu") (uuid "{_uid()}") (at 95 75)
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask") (uuid "{_uid()}"))
  )

  (footprint "Demo:Terminal_24V_2Pin" (layer "F.Cu") (uuid "{_uid()}") (at 15 35)
    (fp_rect (start -4 -4) (end 4 12) (stroke (width 0.2) (type solid)) (fill none) (layer "F.SilkS") (uuid "{_uid()}"))
    (pad "1" thru_hole circle (at 0 0) (size 3.4 3.4) (drill 1.8) (layers "*.Cu" "*.Mask") (net 2 "+24V_IN") (uuid "{_uid()}"))
    (pad "2" thru_hole circle (at 0 8) (size 3.4 3.4) (drill 1.8) (layers "*.Cu" "*.Mask") (net 1 "GND") (uuid "{_uid()}"))
  )

  (footprint "Demo:TVS_SMB" (layer "F.Cu") (uuid "{_uid()}") (at 28 35)
    (fp_rect (start -2.5 -2) (end 2.5 10) (stroke (width 0.15) (type solid)) (fill none) (layer "F.SilkS") (uuid "{_uid()}"))
    (pad "1" smd roundrect (at 0 0) (size 2.2 2.0) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15) (net 2 "+24V_IN") (uuid "{_uid()}"))
    (pad "2" smd roundrect (at 0 8) (size 2.2 2.0) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15) (net 1 "GND") (uuid "{_uid()}"))
  )

  (footprint "Demo:Relay_30A" (layer "F.Cu") (uuid "{_uid()}") (at 48 25)
    (fp_rect (start -9 -9) (end 9 9) (stroke (width 0.2) (type solid)) (fill none) (layer "F.SilkS") (uuid "{_uid()}"))
    (pad "30" thru_hole circle (at -5 0) (size 3.6 3.6) (drill 2.0) (layers "*.Cu" "*.Mask") (net 2 "+24V_IN") (uuid "{_uid()}"))
    (pad "87" thru_hole circle (at 5 0) (size 3.6 3.6) (drill 2.0) (layers "*.Cu" "*.Mask") (net 3 "LOAD_30A") (uuid "{_uid()}"))
    (pad "85" thru_hole circle (at -5 6) (size 2.0 2.0) (drill 1.0) (layers "*.Cu" "*.Mask") (net 6 "RELAY_CTRL") (uuid "{_uid()}"))
    (pad "86" thru_hole circle (at 5 6) (size 2.0 2.0) (drill 1.0) (layers "*.Cu" "*.Mask") (net 1 "GND") (uuid "{_uid()}"))
  )

  (footprint "Demo:Load_Out_Terminal" (layer "F.Cu") (uuid "{_uid()}") (at 72 25)
    (fp_rect (start -4 -4) (end 4 4) (stroke (width 0.2) (type solid)) (fill none) (layer "F.SilkS") (uuid "{_uid()}"))
    (pad "1" thru_hole circle (at 0 0) (size 3.6 3.6) (drill 2.0) (layers "*.Cu" "*.Mask") (net 3 "LOAD_30A") (uuid "{_uid()}"))
  )

  (footprint "Demo:MCU_Generic" (layer "F.Cu") (uuid "{_uid()}") (at 50 55)
    (fp_rect (start -6 -6) (end 6 6) (stroke (width 0.2) (type solid)) (fill none) (layer "F.SilkS") (uuid "{_uid()}"))
    (pad "1" smd roundrect (at -7 -3) (size 1.6 0.8) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15) (net 6 "RELAY_CTRL") (uuid "{_uid()}"))
    (pad "2" smd roundrect (at -7 3) (size 1.6 0.8) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15) (net 1 "GND") (uuid "{_uid()}"))
    (pad "3" smd roundrect (at 7 -3) (size 1.6 0.8) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15) (net 4 "CAN_H") (uuid "{_uid()}"))
    (pad "4" smd roundrect (at 7 3) (size 1.6 0.8) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15) (net 5 "CAN_L") (uuid "{_uid()}"))
  )

  (footprint "Demo:CAN_Connector" (layer "F.Cu") (uuid "{_uid()}") (at 84 55)
    (fp_rect (start -3 -6) (end 3 6) (stroke (width 0.2) (type solid)) (fill none) (layer "F.SilkS") (uuid "{_uid()}"))
    (pad "1" thru_hole circle (at 0 -3) (size 2.0 2.0) (drill 1.0) (layers "*.Cu" "*.Mask") (net 4 "CAN_H") (uuid "{_uid()}"))
    (pad "2" thru_hole circle (at 0 3) (size 2.0 2.0) (drill 1.0) (layers "*.Cu" "*.Mask") (net 5 "CAN_L") (uuid "{_uid()}"))
  )

  (segment (start 15 35) (end 28 35) (width 2.0) (layer "F.Cu") (net 2) (uuid "{_uid()}"))
  (segment (start 28 35) (end 36 35) (width 2.0) (layer "F.Cu") (net 2) (uuid "{_uid()}"))
  (segment (start 36 35) (end 36 25) (width 2.0) (layer "F.Cu") (net 2) (uuid "{_uid()}"))
  (segment (start 36 25) (end 43 25) (width 2.0) (layer "F.Cu") (net 2) (uuid "{_uid()}"))

  (segment (start 53 25) (end 72 25) (width 2.2) (layer "B.Cu") (net 3) (locked) (uuid "{_uid()}"))

  (segment (start 15 43) (end 28 43) (width 1.2) (layer "F.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 28 43) (end 28 58) (width 1.0) (layer "F.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 28 58) (end 43 58) (width 1.0) (layer "F.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 15 43) (end 10 43) (width 1.2) (layer "B.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 10 43) (end 10 12) (width 1.2) (layer "B.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 10 12) (end 80 12) (width 1.2) (layer "B.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 80 12) (end 80 35) (width 1.2) (layer "B.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 80 35) (end 53 35) (width 1.2) (layer "B.Cu") (net 1) (uuid "{_uid()}"))
  (segment (start 53 35) (end 53 31) (width 1.2) (layer "B.Cu") (net 1) (uuid "{_uid()}"))

  (segment (start 43 52) (end 43 31) (width 0.4) (layer "F.Cu") (net 6) (uuid "{_uid()}"))
  (segment (start 57 52) (end 84 52) (width 0.3) (layer "F.Cu") (net 4) (uuid "{_uid()}"))
  (segment (start 57 58) (end 84 58) (width 0.3) (layer "F.Cu") (net 5) (uuid "{_uid()}"))
)
"""
    output_path.write_text(pcb, encoding="utf-8", newline="\n")
    return output_path


if __name__ == "__main__":
    target = Path(__file__).resolve().parent / "demo_power_4l_2oz.kicad_pcb"
    generate_demo_kicad_pcb(target)
    print(f"Generated: {target}")
