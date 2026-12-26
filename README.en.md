# M.M.A. KiCad Power Engine

[![License](https://img.shields.io/badge/License-Apache_2.0-134E21.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-F5CC00.svg)](#quick-start)
[![KiCad](https://img.shields.io/badge/KiCad-10.0-134E21.svg)](#architecture)
[![CI](https://img.shields.io/badge/Tests-pytest-134E21.svg)](.github/workflows/ci_pytest.yml)

> **Versão em Português:** [README.md](README.md)

Deterministic open-source automation engine for industrial **4-layer, `2 oz` heavy-copper power PCBs** in **KiCad 10**, built by **M.M.A. Maquinas Agricolas** (Passo Fundo/RS, Brazil) for agricultural and industrial electronics.

---

## Key Capabilities

- **Anti-Zombie FreeRouting Runner (`freerouting_safe.py`)**: Uses `subprocess.Popen` with process-tree termination (`taskkill /F /T /PID` on Windows, `os.killpg` on Linux) on timeouts, exceptions, and `finally`.
- **Native DSN NetClass Preservation (`dsn_patcher.py`)**: Protects internal planes `In1.Cu`/`In2.Cu` as `(type power)` and preserves `Power_HV`/`Power_LV` clearances via single-pin stubs (`__pstub_*`).
- **Heavy-Copper Backbone (`heavy_copper.py`)**: Clusters orphan high-current pads (`Y <= 25 mm`), segregates `local_clearance` per domain (`GND`, `Power_LV`, `Power_HV`), bridges duplicate non-GND SMD pads, and builds chained `locked` `B.Cu` backbones.
- **Safe Plane Fanout (`plane_fanout.py`)**: Pre-route `locked` fanout vias respecting `RuleArea` keepouts and `ISLAND_REMOVAL_MODE_ALWAYS`.
- **Zero-Tolerance Gate (`kicad_gate.py`)**: Binary `PASS/FAIL` gate requiring `ERC 0/0`, `DRC 0`, and `unconnected 0` via `kicad-cli`.
- **3D Renders & Manufacturing (`render_3d.py`, `manufacturing/`)**: Automated `.STEP` + `1920x1080` raytraced renders, plus ready-to-use **KiKit** (`2x2` panel) and **KiBot** (JLCPCB/PCBWay Gerbers, Drill, BOM, CPL, iBOM) configs.

---

## Demo 4L `2 oz` Board (`examples/demo_power_4l_2oz/`)

| Isometric | Top (`F.Cu`) | Bottom (`B.Cu`) |
| :---: | :---: | :---: |
| ![Demo Iso](docs/assets/demo_iso.png) | ![Demo Top](docs/assets/demo_top.png) | ![Demo Bottom](docs/assets/demo_bottom.png) |

---

## Quick Start

```bash
pip install -e ".[dev]"
pytest
mma-pcb gate examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb
```

## License

Apache-2.0 — see [LICENSE](LICENSE).
