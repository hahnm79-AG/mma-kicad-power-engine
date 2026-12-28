# M.M.A. KiCad Power Engine (`v1.0.0`)

Free, open-source **Fail-Closed validation engine (G1–G10)** and 1-command manufacturing export pipeline for **industrial & automotive/agricultural 4-layer, 2 oz heavy-copper power PCBs (up to 70 A) in KiCad 10**.

> **Safety Guarantee:** The default `--audit-only` mode is **100% read-only** (never modifies any board file). Anti-Silent-Zero policy: no gate can ever return `PASS` with `items_checked == 0`.

---

## The 10 Fail-Closed Gates (G1–G10)

| Gate | What it validates | Standards / References |
|---|---|---|
| **G1 — ERC / DRC / LVS** | ERC, DRC (`--severity-all --refill-zones`), schematic/netlist↔PCB parity | KiCad 10 CLI, IPC-6012 Class 3 |
| **G2 — BOM & Supply Chain** | Forbidden placeholders (`TBD`, `TODO`, `VALIDAR_LCSC`), MPN, footprint, value | NASA-STD-8739 |
| **G3 — IPC-2152 Physics** | Trace width × current × ΔT (2 oz copper, ΔT ≤ 20 °C, Tamb 85 °C) | IPC-2152 |
| **G4 — Netlist Linter** | HV→MCU back-powering, CAN 120 Ω termination (internal or declared external), I2C pull-ups | ISO 11898-2, Hartley, Ott |
| **G5 — DfX Yield & Mechanical** | MLCC ≥ 3.0 mm from edges/M3 holes, fiducials, VIPPO, Class 3 annular ring (50/25 µm) | IPC-6012 Class 3, IPC-7351, IPC-4761 |
| **G6 — EMC / ESD / Isolation** | ESD stub ≤ 1.5 mm (flow-through), GND return vias ≤ 1.5 mm, clearance/creepage | Henry Ott, Rick Hartley, IPC-2221B, ISO 16750-2 |
| **G7 — Derating & PVT** | MLCC (≤ 50%), electrolytic (≤ 65%), MOSFET Vds, Tj ≤ 105 °C, forbidden dielectrics | NASA EEE-INST-002, AEC-Q200 |
| **G8 — SPICE / PVT 8-Corners** | 8-corner PVT (voltage, temperature, tolerance) on ADC dividers & MOSFETs | NASA WCA, LTspice / ngspice |
| **G9 — SI / Diff Impedance** | Differential impedance for CAN (120 Ω), USB (90 Ω), ETH (100 Ω) and skew | IPC-2141, Bogatin, Johnson |
| **G10 — Independent CAM LVS** | Copper zone fill check (`filled_polygon`) + independent IPC-D-356A LVS | Valor NPI / CAM350 (Zero Self-Grading) |

### Explicit Gate Statuses
- **`PASS`**: `items_checked > 0` and zero blocking findings.
- **`FAIL`**: actionable defect with exact location, measured vs. limit, and corrective action.
- **`UNEVALUABLE`**: missing input (`current_map.json` / `op_spec.json`) or external tool — never passes blindly.

---

## Quickstart (Windows PowerShell & Linux)

```bash
git clone https://github.com/mma-agro/mma-kicad-power-engine.git
cd mma-kicad-power-engine
python -m venv .venv
# Windows: .\.venv\Scripts\pip.exe install -e ".[dev]"
# Linux:   source .venv/bin/activate && pip install -e ".[dev]"

mma-pcb doctor
mma-pcb audit --audit-only --board-dir examples/demo_power_4l_2oz --out-dir reports/audit_demo
mma-pcb audit --audit-only --with-tier1 --board-dir examples/demo_power_4l_2oz --out-dir reports/audit_demo
mma-pcb audit --fix-safe   --board-dir examples/demo_power_4l_2oz --out-dir reports/fix_demo
mma-pcb fab examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb --out reports/fab_demo
```

Optional Tier-1 flags (zero heavy external dependencies required):
- `--with-thermal`: pure-Python 2D finite-difference electrothermal & IR-drop report (`thermal_2d_report.md`/`.json`);
- `--with-pof`: Physics of Failure (Engelmaier / IPC-9701 + ISO 16750-3 vibration screen, `pof_reliability_report.md`/`.json`);
- `--with-tier1`: enables `--with-thermal`, `--with-pof`, and OpenEMS 3D EM bridge (optional on Linux/WSL2; returns honest `UNEVALUABLE` when not installed).

## Contributing
Test it on your KiCad 10 board and open an Issue with your `mma-pcb doctor` output!
