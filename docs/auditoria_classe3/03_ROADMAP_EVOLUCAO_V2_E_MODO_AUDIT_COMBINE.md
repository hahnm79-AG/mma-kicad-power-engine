# 03 — Roadmap de Evolução v2.0 (Classe 3) e Modo Auditoria Externa (`Combine_RetroFit`)

**Objetivo:** Definir o plano de engenharia em 3 ondas para transformar o `mma_kicad_power_engine` em um motor de verificação e geração Classe 3, detalhar o modo `--audit-existing-board` para auditoria imediata das 5 placas do `Combine_RetroFit`, e estabelecer *mutation testing* de PCB como critério inegociável de aceitação.

---

## 1. Plano de Implementação em Ondas

### Onda P0 — Blindagem Anti-Falso-Pass & Fundação *Fail-Closed* (Prioridade Máxima — PR #1)
1. **Endurecimento do `kicad_gate.py`:**
   - Adicionar `--refill-zones` e `--schematic-parity` obrigatórios no `kicad-cli pcb drc`.
   - Contabilizar `errors`, `warnings`, `unconnected` e `exclusions` separadamente.
   - Exigir `.kicad_sch` obrigatório (falhar com `EXIT_ERC_OR_MISSING_SCH_FAIL = 11` se omitido/ausente) e verificar `returncode` de ambos os subprocessos.
2. **Endurecimento do `manufacturing/run_fab_pipeline.py`:**
   - Eliminar *fail-open* (retornar `EXIT_TOOL_OR_ENV_MISSING = 20` se `kikit`/`kibot`/`kicad-cli` estiver ausente).
   - Adicionar validador pós-exportação de Gerbers/Excellon (presença de todas as camadas do stackup + `Edge.Cuts` + terminador `M02*`/`M30`).
3. **Motor de Perfis de Missão (`mission_profiles.py`):**
   - Implementar os 4 perfis selecionáveis (`PROFILE_INDUSTRIAL_CLASS2`, `PROFILE_AGRO_AUTOMOTIVE_CLASS3`, `PROFILE_AEROSPACE_AVIONICS_DAL_A`, `PROFILE_MEDICAL_LIFE_SUPPORT`).
4. **LVS Independente + Derating (`EEE-INST-002`) + Isolamento (`IPC-2221B` / `IEC 60601-1`):**
   - Parser S-expression real (substituindo regex em `dsn_patcher.py`) para ler `.kicad_pcb` e netlist `.xml`/`.net`.
   - Verificador de derating por BOM/atributos e bloqueio de `VALIDAR_LCSC`/EOL/Y5V/tântalo sem limitação.

### Onda P1 — Física (`IPC-2152` / `ngspice`) & Modo `--audit-existing-board` (`Combine_RetroFit`)
1. **Solver `IPC-2152` & Integridade de Potência (`power_integrity.py`):**
   - Cálculo dinâmico de largura de trilha (externa/interna), queda de tensão (IR drop), array de vias e proteção de trilhas **Kelvin Sense**.
2. **Verificador DFM Classe 3 (`dfm_class3.py`):**
   - Anel anular ($\ge 50\,\mu\text{m}$ ext / $\ge 25\,\mu\text{m}$ int, zero breakout), aspect ratio $\le 8:1$, distância de MLCCs a furos M3/bordas ($\ge 4\,\text{mm}$), *solder mask slivers*, fiduciais e serigrafia fora de pads.
3. **CLI `--audit-existing-board` (Modo Somente-Leitura):**
   - Ingestão de projetos KiCad prontos sem modificar nenhum arquivo original.
   - Emissão de dossiê comparativo (`PROFILE_AGRO_AUTOMOTIVE_CLASS3` vs `PROFILE_AEROSPACE_AVIONICS_DAL_A`) com severidade **P0 / P1 / P2**.
4. **Integração `ngspice`:**
   - Simulação automatizada de *load dump* (ISO 16750-2), *inrush* e margem térmica de reguladores.

### Onda P2 — Malha Fechada EM/Térmica, Geração do Zero & Contrato Hardware-Firmware
1. **SI/EMC em Malha Fechada (`si_emc.py`):**
   - Detecção geométrica de *split-plane crossing* em planos de referência.
   - Ponte declarativa para `antmicro/gerber2ems` + `openEMS` (extração de $Z_0$, $S_{11}$, $S_{21}$).
2. **Co-Design Mecânico 3D & DFT:**
   - Checagem de colisão `.STEP` contra invólucro IP65/IP67 + verificação automática de Test Points (rails, CAN, SWD/UART) e geração de plano de *Bring-Up*.
3. **Contrato Mestre Hardware-Firmware (`hardware_pin_contract.json`):**
   - Exportação determinística com SHA-256 de pinagem, tensões lógicas, pull-ups/downs e interfaces para auditoria cruzada do firmware.

---

## 2. Estrutura de Diretórios Proposta para a v2.0

```text
src/mma_pcb_engine/
├── __init__.py
├── cli.py                       # Subcomandos: run, gate, audit, render, fab, contract
├── exit_codes.py                # Códigos determinísticos 0, 10..20
├── profiles/
│   ├── schema.py                # Dataclasses tipadas com unidades físicas
│   ├── industrial_class2.yaml
│   ├── agro_automotive_class3.yaml
│   ├── aerospace_dal_a.yaml
│   └── medical_life_support.yaml
├── parsers/
│   ├── sexp_ast.py              # Parser S-expression real (zero regex frágil)
│   ├── kicad_pcb_reader.py      # Extração de pads, trilhas, vias, zonas, furos, stackup
│   └── kicad_sch_netlist.py     # Extração de netlist, BOM, MPN, polaridades
├── gates/
│   ├── g1_kicad_cli.py          # ERC + DRC (--refill-zones --schematic-parity --severity-all)
│   ├── g2_lvs_independent.py    # Grafo de cobre vs netlist + polaridades
│   ├── g3_derating_wcca.py      # NASA EEE-INST-002 / ECSS + bloqueio peças proibidas
│   ├── g4_isolation_ipc2221.py  # Domínios de tensão, creepage/clearance, altitude, moats
│   ├── g5_power_ipc2152.py      # Largura/ΔT/IR drop/vias + proteção Kelvin Sense
│   ├── g6_dfm_class3.py         # IPC-6012 Class 3 (anel anular, aspect ratio, MLCC stress)
│   ├── g7_si_emc_spice.py       # Split-plane crossing + ngspice + openEMS bridge
│   ├── g8_supply_chain_bom.py   # MPN real, zero VALIDAR_LCSC, segunda fonte, hash DHF
│   └── g9_gerber_verify.py      # Verificação independente de Gerbers + Excellon M02*/M30
├── audit/
│   ├── external_auditor.py      # Motor --audit-existing-board (read-only)
│   └── report_emitter.py        # Gera JSON + Markdown P0/P1/P2 + comparativo de perfis
├── contracts/
│   └── hw_fw_contract.py        # Gerador/validador de hardware_pin_contract.json (SHA-256)
└── routing/
    ├── dsn_patcher.py           # Migrado para sexp_ast.py
    ├── freerouting_safe.py      # Mantido (ponto forte da v1.0)
    ├── heavy_copper.py          # Integrado ao IPC-2152 + obstáculos reais
    └── plane_fanout.py          # Integrado a todas as primitivas da PCB
```

---

## 3. Modo Auditoria Externa (`--audit-existing-board`) para o `Combine_RetroFit`

### 3.1 Comando Alvo (100% Somente-Leitura)
```bash
mma-pcb audit \
  --board-dir "C:\Projetos\Combine_RetroFit\hardware\pcb1_ccu" \
  --profile PROFILE_AGRO_AUTOMOTIVE_CLASS3 \
  --compare-profile PROFILE_AEROSPACE_AVIONICS_DAL_A \
  --export-hw-contract "out/pcb1_ccu/hardware_pin_contract.json" \
  --out "out/pcb1_ccu/audit_report.md"
```
Aplicável em lote às 5 placas do `Combine_RetroFit`: `pcb1_ccu`, `pcb1b_armrest`, `pcb2_ssu`, `pcb3a_pmu`, `pcb3b_pmu`.

### 3.2 Classificação de Vulnerabilidades Ocultas (P0 / P1 / P2)
- **P0 (Risco de Queima / Falha em Campo — Bloqueador Imediato):** Trilha/via abaixo do IPC-2152 ($\Delta T > 30\,^\circ\text{C}$), falha LVS/paridade, ausência de proteção *load dump* (ISO 16750-2) em 12V/24V, violação de clearance/creepage, capacitor abaixo de 2x de margem de tensão, `VALIDAR_LCSC` ou MPN inexistente.
- **P1 (Confiabilidade de Médio Prazo):** MLCC próximo a furo de fixação/borda (< 4 mm), anel anular < 50 µm, trilha CAN/SPI cruzando fenda de plano, ausência de *teardrops* em vias de potência, ausência de Test Points em rails críticas.
- **P2 (Excelência Industrial / DAL-A):** Segunda fonte na BOM, cobertura de *conformal coating*, margem térmica para altitude/temperatura estendida, simulação EM `openEMS`.

### 3.3 Contrato Mestre Hardware-Firmware (`hardware_pin_contract.json`)
```json
{
  "schema_version": "2.0.0",
  "board_name": "pcb1_ccu",
  "git_commit": "<sha>",
  "pcb_sha256": "<sha256_kicad_pcb>",
  "sch_sha256": "<sha256_kicad_sch>",
  "contract_sha256": "<sha256_canonical_payload>",
  "mcu": {
    "ref": "U1",
    "mpn": "ESP32-S3-WROOM-1-N16R8",
    "logic_v": 3.3,
    "strapping_pins_verified": true
  },
  "interfaces": [
    {
      "bus": "CAN1",
      "protocol": "ISO11898-2",
      "pins": {"tx": "GPIO4", "rx": "GPIO5"},
      "transceiver_ref": "U2",
      "termination_ohm": 120,
      "esd_protected": true
    }
  ],
  "pins": [
    {
      "mcu_pin": "GPIO12",
      "net": "RELAY_MAIN_CTRL",
      "direction": "OUTPUT",
      "logic_v": 3.3,
      "pull": "EXTERNAL_PULLDOWN_10K",
      "fail_safe_state": "LOW_DEENERGIZED",
      "max_current_ma": 5.0
    }
  ]
}
```

---

## 4. Critérios Objetivos de Aceitação — *Mutation Testing* de PCB no `pytest`

Para impedir qualquer regressão *fail-open*, a suíte `pytest` da v2.0 DEVE incluir uma bateria de **placas mutantes propositalmente defeituosas** (`tests/fixtures/mutants/`). O engine **É OBRIGADO A REPROVAR** cada mutante com o código de saída exato:

| Mutante Injetado (`pytest`) | Defeito Físico/Elétrico Plantado | Exit Code Obrigatório |
| :--- | :--- | :---: |
| `mutant_01_missing_sch.kicad_pcb` | PCB válida sem arquivo `.kicad_sch` correspondente. | `11` (`EXIT_ERC_OR_MISSING_SCH_FAIL`) |
| `mutant_02_drc_warning_only.kicad_pcb` | PCB com 0 erros DRC, mas 1 `warning` (serigrafia sobre pad). | `12` (`EXIT_DRC_OR_PARITY_FAIL`) |
| `mutant_03_lvs_swapped_pin.kicad_pcb` | 2 pinos trocados entre `.kicad_sch` e `.kicad_pcb`. | `13` (`EXIT_LVS_MISMATCH`) |
| `mutant_04_mlcc_16v_on_24v.kicad_pcb` | Capacitor MLCC 16 V em rede `+24V_IN` (violação de derating). | `14` (`EXIT_DERATING_WCCA_FAIL`) |
| `mutant_05_hv_clearance_052mm.kicad_pcb` | Domínio 250 VAC (2x MOPP) com folga de apenas `0.52 mm`. | `15` (`EXIT_ISOLATION_CREEPAGE_FAIL`) |
| `mutant_06_30a_on_2mm_trace.kicad_pcb` | Rede de 30 A em trilha `2.2 mm` 2 oz (igual ao demo atual!). | `16` (`EXIT_POWER_THERMAL_IPC2152_FAIL`) |
| `mutant_07_kelvin_merged.kicad_pcb` | Trilha `KELVIN_SENSE` fundida ao barramento de força antes do shunt. | `16` (`EXIT_POWER_THERMAL_IPC2152_FAIL`) |
| `mutant_08_can_split_plane.kicad_pcb` | Par `CAN_H`/`CAN_L` cruzando fenda de 2 mm no plano `In1.Cu`. | `17` (`EXIT_SI_EMC_SPICE_FAIL`) |
| `mutant_09_mlcc_near_m3_hole.kicad_pcb` | MLCC 1206 a `1.5 mm` de furo de fixação M3 (risco de trinca). | `18` (`EXIT_DFM_CLASS3_OR_GERBER_FAIL`) |
| `mutant_10_validar_lcsc_bom.kicad_pcb` | Componente com `LCSC = VALIDAR_LCSC` na BOM de release. | `19` (`EXIT_SUPPLY_CHAIN_OR_BOM_FAIL`) |

**Regra de Ouro do CI:** Se qualquer mutante retornar `0` (`PASS`), o build do `mma_kicad_power_engine` **QUEBRA IMEDIATAMENTE**.

---

## 5. Integração da Camada Tier-1 (Apple / NVIDIA / Tesla) — Divisão Cirúrgica por PR

Para evitar paralisia por excesso de escopo, a entrega da v2.0 (Domínios 1–12 + Domínios Tier-1 13–18 detalhados em [04_ENGENHARIA_TIER1_DFX_PDN_E_NPI.md](04_ENGENHARIA_TIER1_DFX_PDN_E_NPI.md)) é fatiada em **3 PRs cirúrgicos e independentes**:

### PR #1 — Onda P0: Anti-Falso-Pass + Governança NPI + Modo Audit Base (Pronto para Codar)
- **Hardening *Fail-Closed*:** `kicad_gate.py` (`--refill-zones --schematic-parity --severity-all`, contar `warnings`/`exclusions`, exigir `.kicad_sch` válido e `returncode == 0`) + `run_fab_pipeline.py` (falhar se ferramenta ausente) + limpeza dos 2 achados Ruff (`run_fab_pipeline.py:8`, `heavy_copper.py:87`).
- **Fundação v2.0:** `exit_codes.py`, `profiles/` (`AGRO_AUTOMOTIVE_CLASS3`, `AEROSPACE_AVIONICS_DAL_A`, `INDUSTRIAL_CLASS2`, `MEDICAL_LIFE_SUPPORT`) e suporte a `--stage [proto|evt|dvt|pvt]` (Domínio 13).
- **CLI `--audit-existing-board` (Somente-Leitura):** ingestão de projetos KiCad sem alterar arquivos originais, com G1 (ERC/DRC/Paridade), verificação de BOM/MPN (`VALIDAR_LCSC`) e emissão do relatório P0/P1/P2.
- **Mutation Testing Base:** 4 primeiros mutantes no `pytest` (`missing_sch`, `drc_warning_only`, `validar_lcsc_bom`, `missing_fab_tool`).

### PR #2 — Onda P1: Física (`IPC-2152`) + Tier-1 DfX / ESD / PDN / Netlist Linter
- **Parser S-Expression Real (`sexp_ast.py`):** leitura geométrica e elétrica completa de `.kicad_pcb` e `.kicad_sch`/netlist.
- **Física & Confiabilidade:** Solver `IPC-2152` (largura/$\Delta T$/IR drop/vias + proteção Kelvin Sense), LVS independente, Derating (`EEE-INST-002`) e Isolamento (`IPC-2221B` / `IEC 60601-1`).
- **Camada Tier-1 de Alto Impacto Imediato:**
  - **Domínio 15 (Netlist Linter):** *back-powering* 12V/3,3V, strapping pins ESP32/STM32, pull-ups I2C, terminação CAN 120 Ω, flyback em cargas indutivas.
  - **Domínio 16 (DfX):** estresse mecânico em MLCCs perto de furos M3/bordas, anel anular Classe 3, *solder mask dams*, *anti-tombstoning*, *via-in-pad* (VIPPO).
  - **Domínio 17 (EMC/ESD):** regra ESD Zero-Stub em conectores externos, *via stitching* de retorno em trocas de camada e *split-plane crossing*.
  - **Domínio 14 (PDN):** distância de loop de desacoplamento e detecção de *Swiss-cheese planes*.
- **Contrato Hardware-Firmware:** exportação determinística do `hardware_pin_contract.json` com SHA-256.

### PR #3 — Onda P2: Malha Fechada SPICE / PVT / EM & Geração do Zero
- **Domínio 18 (Cantos PVT):** varredura automática `-40°C..+105°C` e `9V..36V` (cold-crank a load dump) com DC-bias de MLCC e margem mínima em %.
- **Simulação em Malha Fechada:** integração automatizada `ngspice` (load dump ISO 16750-2, inrush) + ponte `antmicro/gerber2ems` / `openEMS` ($Z_0$, $S_{11}$, $S_{21}$).
- **Co-Design 3D & Geração do Zero:** colisão `.STEP` com invólucro IP65/IP67, plano automático de *Bring-Up* e geração declarativa completa a partir de spec tipada.

