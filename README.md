# M.M.A. KiCad Power Engine

[![License](https://img.shields.io/badge/License-Apache_2.0-134E21.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-F5CC00.svg)](#inicio-rapido)
[![KiCad](https://img.shields.io/badge/KiCad-10.0-134E21.svg)](#arquitetura)
[![CI](https://img.shields.io/badge/Tests-pytest-134E21.svg)](.github/workflows/ci_pytest.yml)

> **English version:** [README.en.md](README.en.md)

Motor determinístico open-source para automação de PCBs industriais de potência (**4 camadas, cobre pesado `2 oz`, até 70 A**) no **KiCad 10**, desenvolvido pela **M.M.A. Máquinas Agrícolas** (Passo Fundo/RS) para acelerar o ciclo entre layout, autoroteamento seguro, validação zero-defeito e fabricação (KiKit + KiBot).

---

## Por que este motor existe?

Projetar placas de potência 4 camadas (`2 oz`) com autoroteamento tradicional costuma falhar por 4 motivos clássicos:
1. **Processos `java.exe` zumbis** no Windows quando o FreeRouting estoura timeout.
2. **Fatiamento de planos internos (`In1.Cu` / `In2.Cu`)** por trilhas de sinal.
3. **Perda de NetClass (`Power_HV` / `Power_LV`)** quando pads de planos são removidos do ratsnest no `.dsn`.
4. **Ilhas de cobre e pads órfãos** em trilhas de alta corrente (`B.Cu` / `In2.Cu`).

O `mma-kicad-power-engine` resolve esses 4 gargalos com regras determinísticas e um **portão binário zero-tolerância (`ERC 0/0`, `DRC 0`, `unconnected 0`)**.

---

## Placa Demo Didática (`4L · 2 oz · 100×80 mm`)

Incluímos uma placa sintética 100% original em `examples/demo_power_4l_2oz/` (MCU + entrada 24 V + relé de carga 30 A + barramento CAN genérico) validada com `0` violações DRC:

| Vista Isométrica | Topo (`F.Cu`) | Base (`B.Cu`) |
| :---: | :---: | :---: |
| ![Demo Iso](docs/assets/demo_iso.png) | ![Demo Top](docs/assets/demo_top.png) | ![Demo Bottom](docs/assets/demo_bottom.png) |

---

## Arquitetura

- `freerouting_safe.py` — Runner anti-zumbi (`subprocess.Popen` + `taskkill /F /T /PID` no Windows / `os.killpg` no Linux).
- `dsn_patcher.py` — Preservação nativa de NetClass por pino-stub (`__pstub_*`) + proteção `(type power)` em `In1.Cu`/`In2.Cu`.
- `heavy_copper.py` — Clusterização `Y <= 25 mm`, segregação de `local_clearance` (`GND`, `Power_LV`, `Power_HV`), união de pads SMD duplicados e espinha dorsal encadeada `locked` em `B.Cu`.
- `plane_fanout.py` — Fanout `locked` respeitando `RuleArea` + `ISLAND_REMOVAL_MODE_ALWAYS`.
- `kicad_gate.py` — Portão binário `0/0/0/0` via `kicad-cli`.
- `render_3d.py` — Exportação `.STEP` + 3 vistas `1920×1080` (`iso_top`, `top`, `bottom`).
- `memory_telemetry.py` — Telemetria JSONL + perfil automático respeitando pisos rígidos IPC.
- `manufacturing/` — Integração declarativa **KiBot** (`kibot_industrial_4l.yaml`) + panelização **KiKit** (`kikit_panel_4l.json`, painel `2×2`).

---

## Início Rápido

```bash
pip install -e ".[dev]"
pytest
```

### Comandos CLI (`mma-pcb`)

```bash
# 1. Executar pipeline completo em uma placa
mma-pcb run examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb

# 2. Rodar portão binário ERC/DRC zero-tolerância
mma-pcb gate examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb

# 3. Exportar STEP + 3 vistas 1920x1080
mma-pcb render examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb --out docs/assets

# 4. Gerar pacote de fabricação (KiKit + KiBot)
mma-pcb fab examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb --out fab_out
```

---

## Licença

Distribuído sob a licença **Apache-2.0**. Consulte [LICENSE](LICENSE).
