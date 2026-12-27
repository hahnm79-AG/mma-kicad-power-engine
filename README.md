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

O `mma-kicad-power-engine` (`v1.0.0`) resolve esses 4 gargalos com regras determinísticas, **9 Gates Fail-Closed (G1–G9)** e compatibilidade Windows/Linux:

- **G1 (ERC/DRC/LVS):** KiCad `--severity-all --refill-zones --schematic-parity` + **LVS independente para SKiDL/code-first** (`.net` vs `.kicad_pcb` com 100% de paridade de pinos/nets).
- **G2 (BOM/Supply Chain):** Bloqueio de placeholders (`VALIDAR_LCSC`, `TBD`) e campos obrigatórios de MPN/Footprint.
- **G3 (Física IPC-2152):** Verificação determinística de largura de trilha vs corrente e $\Delta T$ em cobre pesado (`2 oz`).
- **G4 (Netlist Linter):** Detecção de back-powering (12 V → 3,3 V), pinos flutuantes e conflitos de domínio.
- **G5 (Apple/Tier-1 DfX):** Estresse mecânico em MLCCs perto de bordas/furos M3, bloqueio VIPPO (IPC-4761 Type VII), anel anular Classe 3 e fiduciais.
- **G6 (EMC/ESD/Isolamento):** ESD Zero-Stub, via stitching de retorno e moats de isolação galvânica.
- **G7 (Derating NASA EEE-INST-002):** Derating de tensão/potência/temperatura por perfil de missão (`agro_automotive_class3`, `industrial_class2`, `aerospace_dal_a`, `medical_iec60601`).
- **G8 (PVT/SPICE 8 Cantos):** Análise de 8 cantos PVT com auto-detecção de `ngspice`/`LTspice` e fallback analítico fail-closed.
- **G9 (SI/Impedância/EM):** Impedância diferencial (Hammerstad-Jensen / IPC-2141 para CAN 120 Ω / USB 90 Ω), length skew e gancho opcional `gerber2ems`/`openEMS`.
- **Codegen C/C++ (`mma-pcb codegen-c`):** Gera `board_pins_generated.h` + `MMA_VERIFY_HW_CONTRACT_HASH` (`static_assert` SHA-256).
- **Placa do Zero (`mma-pcb build-from-spec`):** Gera `.net` + `.kicad_pcb` a partir de YAML declarativo com auto-auditoria G1–G9.
- **Diagnóstico (`mma-pcb doctor`):** Verifica `.venv`, `PyYAML` (automático via wheel), perfis YAML embutidos e binários EDA.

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

## Início Rápido (Instalação Limpa via `.venv` + `pip`)

O `pip` instala automaticamente todas as dependências Python (`pyyaml>=6.0`) e os perfis YAML embutidos (`profiles/*.yaml`):

```powershell
# 1. Criar ambiente virtual isolado (recomendado)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar direto do GitHub (ou modo editável local: pip install -e ".[dev]")
pip install git+https://github.com/MMA-Maquinas-Agricolas/mma-kicad-power-engine.git

# 3. Diagnosticar ambiente, perfis YAML e binários externos
python -m mma_pcb_engine doctor
```

> **Dependências automáticas vs. binários externos:**
> - **Automático via `pip`:** `PyYAML>=6.0` e todos os perfis de missão (`agro_automotive_class3`, `industrial_class2`, `aerospace_dal_a`, `medical_iec60601`).
> - **Binário externo obrigatório para ERC/DRC/Render (Gate G1):** **KiCad 8/9/10** (`kicad-cli`, descoberto automaticamente em `C:\Program Files\KiCad\*\bin\kicad-cli.exe` no Windows ou via `PATH`).
> - **Binários opcionais (apenas subcomando `fab`):** `kikit` e `kibot`.

### Comandos CLI (`mma-pcb` ou `python -m mma_pcb_engine`)

```bash
# 1. Diagnóstico do ambiente (imune a erro de PATH no Windows)
python -m mma_pcb_engine doctor

# 2. Auditoria Classe 3 somente-leitura (Gates G1 a G7 + contrato HW/FW SHA-256)
python -m mma_pcb_engine audit --board-dir ./minha_placa --profile agro_automotive_class3 --stage dvt --out-dir ./audit_out

# 3. Rodar portão binário ERC/DRC zero-tolerância
mma-pcb gate examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb

# 4. Exportar STEP + 3 vistas 1920x1080
mma-pcb render examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb --out docs/assets

# 5. Gerar pacote de fabricação (KiKit + KiBot)
mma-pcb fab examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb --out fab_out
```

---

## Licença

Distribuído sob a licença **Apache-2.0**. Consulte [LICENSE](LICENSE).
