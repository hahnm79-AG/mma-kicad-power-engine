# 01 — Radiografia Técnica e Scorecard dos 12 Domínios de Missão Crítica (`mma_kicad_power_engine` v1.0.0)

**Classificação do Documento:** Auditoria Independente de Engenharia de Hardware — Padrão Classe 3 (DO-254 DAL-A / IPC-6012 Class 3 & FS / IEC 60601-1 / ISO 26262 ASIL-D)  
**Repositório Auditado:** `mma-kicad-power-engine` (`v1.0.0`, 8 módulos em `src/mma_pcb_engine/`, ~880 LOC)  
**Veredito Executivo:** **REPROVADO PARA MISSÃO CRÍTICA (Nota Geral: 1.4 / 10.0)**. O repositório atual é uma coleção útil de *helpers* de automação para KiCad 10 + FreeRouting (foco em 4 camadas 2 oz), mas **não é um motor de engenharia de hardware nem um árbitro confiável de conformidade**. Pior: possui falhas *fail-open* que emitem `PASS (0/0/0/0)` em placas com defeitos térmicos, elétricos e de paridade catastróficos.

---

## 1. Inventário Real e Radiografia da Arquitetura Atual

### 1.1 Mapa de Arquivos e Funções Reais vs. Prometidas

| Caminho do Arquivo | Responsabilidade Real no Código | Tipo de Verificação | Acoplamento / Lacuna Crítica |
| :--- | :--- | :--- | :--- |
| `src/mma_pcb_engine/cli.py` (L1-91) | CLI `mma-pcb` com subcomandos `run`, `gate`, `render`, `fab`. | Orquestração parcial | `mma-pcb run` (L72-76) **não executa** `dsn_patcher`, `freerouting_safe`, `heavy_copper` nem `plane_fanout` — apenas lê JSONL e roda `run_kicad_gate()`. |
| `src/mma_pcb_engine/kicad_gate.py` (L1-153) | Wrapper de `kicad-cli pcb drc` e `kicad-cli sch erc`. | Verificação externa parcial (com falhas *fail-open*) | Omite `--refill-zones` e `--schematic-parity` (L85-98); ignora `warning` no DRC (L50-54); ignora `returncode` do subprocesso (L99, L121); retorna `ERC 0/0` se `--sch` for omitido ou inexistente (L105). |
| `src/mma_pcb_engine/dsn_patcher.py` (L1-127) | Patch regex em arquivos Specctra `.dsn` para `(type power)` e pin-stubs `__pstub_N`. | Heurística / Regex | Hardcoded para `("In1.Cu", "In2.Cu")` (L29, L108). Regex `\(class\s+<name>\b` (L90-93) não faz parse real de S-expression (frágil a aspas/quebras). |
| `src/mma_pcb_engine/freerouting_safe.py` (L1-154) | Execução headless de `freerouting.jar` com `taskkill /F /T` (Win) ou `os.killpg` (Linux). | Higiene de processo (bem implementado) | Não valida integridade do `.ses` gerado (apenas `st_size > 0`, L148); não audita se FreeRouting violou regras após importação. |
| `src/mma_pcb_engine/heavy_copper.py` (L1-170) | Helpers em memória: `cluster_pads_by_y`, `find_duplicate_non_gnd_smd_bridges`, `build_chained_bcu_backbone`, `segregate_local_clearance_mm`. | Heurística geométrica pura (em memória) | **Sem integração com `.kicad_pcb`**. `build_chained_bcu_backbone` (L100-169) traça segmentos `1.20 mm` em `B.Cu` **sem nenhuma checagem de colisão** com pads, vias, trilhas ou furos! Hardcoded para `Power_HV = 0.52 mm` (L15). |
| `src/mma_pcb_engine/plane_fanout.py` (L1-83) | `plan_safe_plane_fanout` (4 pontos cardeais) e `zone_fill_policy`. | Heurística geométrica rasa | Só checa `RectRuleArea` retangular (L11-24). Não verifica colisão com pads, trilhas, borda da placa, nem capacidade de corrente da via (`0.60/0.30 mm` hardcoded, L34-35). |
| `src/mma_pcb_engine/render_3d.py` (L1-96) | Exporta `.step` e 3 PNGs `1920x1080` via `kicad-cli`. | Exportação visual | Zero validação de colisão 3D, altura máxima ou modelos 3D ausentes (`--subst-models` mascara falta de STEP). |
| `src/mma_pcb_engine/memory_telemetry.py` (L1-96) | Log JSONL e média simples de `passes`/`timeout_s`. | Telemetria básica | `IPC_HARD_FLOOR` (L11-17) tem valores divergentes de `heavy_copper.py:12-17` (`0.50` vs `0.52 mm`). |
| `manufacturing/run_fab_pipeline.py` (L1-51) | Chama `kikit` e `kibot`. | Orquestração com *fail-open* silencioso | Se `kikit` ou `kibot` não estiver no PATH (L31-33), imprime `[INFO]` e retorna `0` (SUCESSO) sem gerar nenhum arquivo! Roda `kibot` na placa avulsa, não no painel (L21). |
| `manufacturing/kibot_industrial_4l.yaml` (L1-78) | Config KiBot para Gerbers, Excellon, CPL, BOM, iBOM, STEP, Render. | Declarativo (incompleto) | Hardcoded para 4 camadas (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`). Sem `run_erc`, sem verificação de Gerbers, sem filtro de MPN/DNP/LCSC. |
| `examples/demo_power_4l_2oz/generate_demo_board.py` (L1-179) | Gera placa sintética `100x80 mm` em S-expression. | Demo didático | **Prova viva de falso positivo:** trilha `LOAD_30A` tem apenas `2.2 mm` (L152) para 30 A (derreteria a placa); MCU sem alimentação/desacoplamento; sem transceptor CAN (`U2` existe no `layout_plan.json:19` mas sumiu da PCB!). |

### 1.2 Pipeline Atual vs. Pipeline Esperado de Engenharia

```
[HOJE — v1.0.0]
  .kicad_pcb pronto ──► kicad_gate.py (sem --refill-zones, sem --schematic-parity, ignora warnings)
                    ──► render_3d.py (STEP + PNGs)
                    ──► run_fab_pipeline.py (retorna 0 mesmo sem KiBot/KiKit instalados!)
  (Módulos heavy_copper, plane_fanout, dsn_patcher, freerouting_safe existem isolados, não encadeados no CLI)

[AUSENTE COMPLETAMENTE]
  Requisitos/Unidades ──► Esquemático/Netlist ──► WCCA/Derating ──► Placement ──►
  Roteamento com Física (IPC-2152 / SI / Isolamento) ──► LVS Independente ──►
  SPICE/EM ──► DFM Classe 3 ──► Contrato HW-FW ──► Dossiê de Release Determinístico
```

### 1.3 Onde o Engine "Julga a Si Mesmo" (Violação da Regra do Árbitro Independente)
1. **Testes Unitários Sem Árbitro Externo (`tests/*.py` + `.github/workflows/ci_pytest.yml`):** O CI roda apenas 11 testes unitários em Python puro com strings mockadas (`SAMPLE_DSN`, `PadPoint` sintético). O `kicad-cli` **nunca é executado no CI**.
2. **Gate Auto-Indulgente (`kicad_gate.py:50-54, 85-124`):** O gate omite `--schematic-parity` e `--refill-zones`, descarta `warnings` do DRC e assume `ERC = 0/0` quando o esquemático não é fornecido.
3. **Fabricação Auto-Aprovada (`manufacturing/run_fab_pipeline.py:31-35`):** Retorna código `0` quando as ferramentas de fabricação sequer estão instaladas, e não audita os arquivos Gerber/Excellon resultantes (presença de camadas, M02*/M30, slivers, anel anular).

---

## 2. Scorecard Rigoroso — Benchmark SOTA nos 12 Domínios de Missão Crítica

| # | Domínio de Missão Crítica | Nota (0–10) | Referência SOTA | Estado Atual (Evidência em Código) | Lacunas Críticas (*Flight-Blockers*) |
| :---: | :--- | :---: | :--- | :--- | :--- |
| **1** | **Captura Declarativa de Requisitos & Contrato Tipado** | **0.5** | `atopile`, `JITX` | Apenas `examples/demo_power_4l_2oz/layout_plan.json` (25 linhas sem schema, sem unidades físicas, sem equações). | Sem linguagem/contrato tipado (V, A, W, °C, Ω, MHz); sem `hardware_pin_contract.json` com SHA-256 para paridade HW-FW. |
| **2** | **LVS Real & Paridade de Netlist** | **1.0** | `kicad-cli --schematic-parity`, LVS independente | `kicad_gate.py:85-100` roda DRC básico sem `--schematic-parity` e sem `--refill-zones`. | Não prova paridade esquemático↔cobre; não verifica polaridade de diodos/MOSFETs/eletrolíticos; ERC opcional silencioso. |
| **3** | **Motor de Derating & WCCA (`EEE-INST-002` / `ECSS`)** | **0.0** | `JITX` checks, SPICE WCCA | Inexistente no repositório. | Zero cálculo de tensão de pico, corrente RMS, potência dissipada, $T_j$, ripple ou DC-bias em MLCC; não bloqueia tântalo/Y5V/EOL. |
| **4** | **Isolamento Galvânico, Creepage & Clearance** | **1.5** | `IPC-2221B`, `IEC 60601-1` | `heavy_copper.py:12-17` fixa `Power_HV = 0.52 mm`. `plane_fanout.py:76` repete o mapa. | 0.52 mm é letal para >60V / 230VAC / 2x MOPP (8 mm). Sem domínios de tensão, grau de poluição, altitude ou proteção de moats/slots fresados. |
| **5** | **Integridade de Potência, Térmica & Corrente Pesada** | **2.0** | `IPC-2152`, `kicad-tools` | `heavy_copper.py:100-169` cria espinha `1.20 mm` em `B.Cu` e pontes SMD duplicadas (L68-97). | Largura `1.20 mm` fixa (não calcula IPC-2152, IR drop, $\Delta T$ nem array de vias); demo usa `2.2 mm` para 30 A (`generate_demo_board.py:152`); zero proteção de trilhas Kelvin Sense. |
| **6** | **Integridade de Sinal (SI) & EMC/EMI em Malha Fechada** | **1.0** | `JITX`, `gerber2ems` + `openEMS`, `ngspice` | `dsn_patcher.py:27-43` protege planos `In1.Cu`/`In2.Cu` como `(type power)` no FreeRouting. | Zero detecção de trilhas cruzando fendas (*split planes*); zero checagem de pares diferenciais (CAN/USB/Ethernet), impedância, indutância de desacoplamento, SPICE ou EM. |
| **7** | **Manufaturabilidade & Confiabilidade Classe 3 (`IPC-6012FS`)** | **1.5** | `KiBot`, `IPC-6012 Class 3` | `manufacturing/kikit_panel_4l.json` define fiduciais/tooling de painel; `kibot_industrial_4l.yaml` exporta Gerbers/Excellon. | Zero validação de anel anular ($\ge 50\,\mu\text{m}$ ext / $\ge 25\,\mu\text{m}$ int), aspect ratio, *acid traps*, *solder mask slivers*, *tombstoning*, serigrafia sobre pads, *conformal coating* ou distância de MLCCs a furos/bordas. |
| **8** | **DFMEA / FMEDA Automatizado & Falha-Segura** | **0.0** | `ISO 26262`, `ISO 14971` | Inexistente no repositório (apenas um TVS ilustrativo no demo). | Não audita estado seguro na perda de energia, inversão de polaridade, *load dump* (ISO 16750-2), ESD, falha de MOSFET/relé colado ou watchdog de hardware. |
| **9** | **Testabilidade (DFT) & Produção em Escala** | **0.5** | `KiBot` iBOM + ICT/FP | `kibot_industrial_4l.yaml:60-64` gera iBOM HTML. | Zero verificação de Test Points para rails/CAN/SWD/UART; zero cobertura Flying Probe/ICT; sem gerador de plano de *Bring-Up*. |
| **10** | **Co-Design Mecânico, Vibração & 3D** | **1.5** | `KiCad STEP` + CAD kernel | `render_3d.py:23-95` exporta `.step` e 3 renders PNG. | Zero checagem de colisão 3D com invólucro IP65/IP67, altura máxima, keepout de cabeça de parafuso/arruela ou conectores com trava. |
| **11** | **Governança, Rastreabilidade & Supply Chain (BOM)** | **2.0** | `KiBot`, `atopile` lock | `memory_telemetry.py` grava JSONL; `kibot_industrial_4l.yaml:53-58` exporta BOM CSV. | Sem hash determinístico de entrada→saída; zero validação de MPN real, datasheet, estoque, segunda fonte ou bloqueio de `VALIDAR_LCSC`; sem Design History File (DHF). |
| **12** | **Perfis de Missão Configuráveis (`Mission Profile Engine`)** | **1.0** | Arquitetura multi-perfil | `memory_telemetry.py:67-96` varia apenas `passes`/`timeout_s` por `copper_oz`. | Hardcoded para 4L 2 oz industrial. Impossível alternar entre `INDUSTRIAL_CLASS2`, `AGRO_AUTOMOTIVE_CLASS3`, `AEROSPACE_AVIONICS_DAL_A` e `MEDICAL_LIFE_SUPPORT`. |

**Nota Média Ponderada:** **1.4 / 10.0** *(Forte apenas em higiene de processo Windows/Linux do FreeRouting e na ideia de pin-stubs no DSN; embrionário ou ausente em física, verificação formal e segurança).*

---

## 3. "O Que Quebraria em um Avião ou Robô Cirúrgico Hoje Mesmo com `0/0/0/0` no KiCad"

Mesmo que uma placa passe pelo comando `mma-pcb gate` atual com **`PASS (ERC 0/0 | DRC 0 | UNCONNECTED 0)`**, os seguintes defeitos mortais passam **100% despercebidos**:

1. **Incêndio por Fusão de Trilha de Alta Corrente:** Na própria placa demo (`examples/demo_power_4l_2oz/generate_demo_board.py:152`), a rede `LOAD_30A` (30 A) usa uma trilha de `2.2 mm` em cobre `2 oz`. Pela norma IPC-2152, 30 A em `2.2 mm` (2 oz externo) gera elevação $\Delta T > 250\,^\circ\text{C}$, delaminando o FR-4 e incendiando a placa. O `kicad_gate.py` aprova com `0/0/0/0`.
2. **Arco Elétrico / Eletrocussão em Isolamento Galvânico:** `heavy_copper.py:15` define `Power_HV = 0.52 mm`. Em um robô cirúrgico (IEC 60601-1 2x MOPP, 250 VAC) ou barramento aeroespacial em altitude (35.000 ft, pressão reduzida), 0.52 mm sofre ruptura dielétrica imediata.
3. **Divergência Silenciosa Esquemático ↔ PCB (Falta de LVS):** Como `kicad_gate.py:85-98` não passa `--schematic-parity`, um pino trocado, um diodo invertido ou um componente inteiro deletado da PCB (como ocorreu com o transceptor CAN `U2` no próprio demo!) passa com `0/0/0/0`.
4. **Zonas de Cobre Desatualizadas (Shorts ou Circuitos Abertos Fantasmas):** Sem `--refill-zones` no `kicad_gate.py:85-98`, uma placa pode ser validada com zonas antigas em cache que não refletem as trilhas finais.
5. **ERC Completamente Ignorado Sem Erro:** Chamar `mma-pcb gate placa.kicad_pcb` sem `--sch` (ou com caminho inválido) faz `kicad_gate.py:105` pular o ERC silenciosamente e imprimir `PASS (ERC 0/0 ...)`.
6. **Warnings de DRC Mascarados:** `kicad_gate.py:50-54` filtra apenas `severity == "error"`, ignorando `warning` (ex.: serigrafia sobre pads, courtyard sobreposto, footprints sem modelo 3D, regras de zona).
7. **Queima de MLCCs por Flexão Mecânica / Vibração:** Capacitores cerâmicos próximos a furos M3 ou bordas de *mousebites* (`kikit_panel_4l.json:14-18`) trincam em curto sob vibração agrícola/aeroespacial, causando curto direto na barra de alimentação.
8. **Perda de Controle por Ruído EMI (Split Plane Crossing):** Trilhas de CAN, SPI ou PWM cruzando fendas em `In1.Cu`/`In2.Cu` irradiam EMI e perdem integridade de sinal, derrubando a comunicação de voo ou colheitadeira sem gerar nenhum erro de DRC padrão.
9. **Pacote de Fabricação Vazio Aprovado com Exit Code 0:** `manufacturing/run_fab_pipeline.py:31-35` retorna `0` se `kibot` ou `kikit` não estiverem instalados, permitindo que um pipeline de CI/CD aprove um release sem Gerbers.
10. **Derating Nulo e Componentes Proibidos:** Um capacitor de 16 V em barramento automotivo de 14.4 V (com *load dump* de 40 V) ou um regulador LDO dissipando 4 W em SOT-223 ($T_j > 200\,^\circ\text{C}$) passa com `0/0/0/0`.
