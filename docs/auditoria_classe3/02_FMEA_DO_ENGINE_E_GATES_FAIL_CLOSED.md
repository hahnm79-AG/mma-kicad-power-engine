# 02 — FMEA do Próprio Engine e Especificação de Hard Gates *Fail-Closed*

**Objetivo:** Identificar matematicamente como bugs, omissões e decisões *fail-open* dentro do código Python do `mma_kicad_power_engine` podem **fabricar ou aprovar um defeito silencioso de hardware**, e especificar a arquitetura de **Hard Gates determinísticos (*fail-closed*)** obrigatórios para Classe 3.

---

## 1. Tabela FMEA dos Modos de Falha do `mma_kicad_power_engine`

Escala: **S** (Severidade 1–10), **O** (Ocorrência 1–10), **D** (Dificuldade de Detecção 1–10; 10 = invisível), **RPN = S × O × D**.

| ID | Módulo / Linha | Modo de Falha do Software | Efeito no Hardware Final | S | O | D | RPN | Ação Corretiva *Fail-Closed* |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **ENG-01** | `kicad_gate.py:85-98` | Invoca `kicad-cli pcb drc` sem `--refill-zones` e sem `--schematic-parity`. | Zonas desatualizadas ou divergência esquemático↔PCB aprovadas com `0/0/0/0`. | 10 | 8 | 10 | **800** | Tornar `--refill-zones --schematic-parity --severity-all` obrigatórios; abortar se `.kicad_sch` não existir. |
| **ENG-02** | `kicad_gate.py:48-56` | `_count_drc_json` conta apenas `severity == "error"`, ignorando `warning` e `exclusions`. | Warnings críticos (serigrafia em pad, courtyard overlap, regra violada silenciada) passam no gate. | 9 | 8 | 9 | **648** | Contabilizar `errors`, `warnings` e `exclusions` separadamente; exigir `0` em todos para Classe 3 (ou lista de waivers assinada com SHA-256). |
| **ENG-03** | `kicad_gate.py:105-124` | Se `sch` for `None`, não existir ou `erc.json` falhar, mantém `erc_errors = 0` e retorna `PASS`. | Esquemático com curto VCC-GND ou pinos flutuantes aprovado como `ERC 0/0`. | 10 | 7 | 9 | **630** | Proibir `PASS` sem `erc.json` válido e `returncode == 0` do `kicad-cli`; erro `EXIT_MISSING_SCHEMATIC = 11`. |
| **ENG-04** | `heavy_copper.py:100-169` | `build_chained_bcu_backbone` gera segmentos `1.20 mm` sem checagem de colisão nem IPC-2152. | Curto-circuito em `B.Cu` ou fusão térmica de trilha de alta corrente (>10 A). | 10 | 7 | 8 | **560** | Integrar solver IPC-2152 (largura dinâmica por corrente/$\Delta T$/oz) + checagem geométrica contra obstáculos reais da PCB. |
| **ENG-05** | `run_fab_pipeline.py:30-35` | `shutil.which(exe) is None` imprime `[INFO]` e retorna `exit code 0`. | CI/CD publica release sem Gerbers, sem Drill e sem BOM. | 9 | 6 | 9 | **486** | Falhar imediatamente (`EXIT_MISSING_TOOL = 12`) se `kikit`, `kibot` ou `kicad-cli` ausentes; validar artefatos gerados. |
| **ENG-06** | `heavy_copper.py:12-17` | `Power_HV = 0.52 mm` hardcoded como piso universal de alta tensão. | Arco elétrico / falha de isolamento em >60 V, 230 VAC ou aviação em altitude. | 10 | 6 | 8 | **480** | Substituir por tabela IPC-2221B / IEC 60601-1 parametrizada por tensão de pico, grau de poluição e altitude. |
| **ENG-07** | `dsn_patcher.py:78-96` | Regex `\(class\s+<name>\b` injeta stubs sem parser real de S-expression. | Corrupção silenciosa do `.dsn` ou falha em aplicar NetClass quando há aspas/subclasses. | 8 | 5 | 8 | **320** | Substituir regex por parser S-expression AST determinístico + verificação pós-patch. |
| **ENG-08** | `plane_fanout.py:42-71` | `plan_safe_plane_fanout` só verifica `RectRuleArea`, ignorando pads, trilhas, bordas e corrente. | Via de fanout colocada sobre outro pad/trilha ou subdimensionada para corrente do plano. | 8 | 6 | 6 | **288** | Validar folga contra todas as primitivas da camada + dimensionamento de array de vias por corrente. |
| **ENG-09** | `run_fab_pipeline.py:21` | `kibot` recebe `pcb_path` (placa unitária) em vez de `panel_pcb` quando panelização é solicitada. | Fábrica recebe Gerbers fora do painel 2x2 configurado no KiKit. | 7 | 7 | 6 | **294** | Separar explicitamente exportação unitária vs. painel e registrar hash SHA-256 de ambos no manifesto. |
| **ENG-10** | `cli.py:72-76` | `mma-pcb run` não executa o pipeline de layout/roteamento, apenas lê memória e chama `gate`. | Falsa sensação de execução completa de pipeline; bypass de etapas de verificação. | 7 | 6 | 7 | **294** | Orquestrar explicitamente todos os estágios do pipeline com log de evidência por estágio e status *fail-closed*. |

---

## 2. Especificação Técnica dos Hard Gates (Bloqueadores de Release)

Todo release do `mma_kicad_power_engine` v2.0 DEVE passar por uma cadeia sequencial de **10 Hard Gates *Fail-Closed***. Qualquer falha interrompe a emissão do certificado de release e retorna um código de saída determinístico.

### 2.1 Tabela de Códigos de Saída Determinísticos (`ExitCode`)

| Código | Constante Python | Significado |
| :---: | :--- | :--- |
| `0` | `EXIT_PASS` | 100% dos Hard Gates aprovados para o Perfil de Missão selecionado. |
| `10` | `EXIT_SCHEMA_OR_CONTRACT_FAIL` | Spec declarativa inválida ou violação do `hardware_pin_contract.json`. |
| `11` | `EXIT_ERC_OR_MISSING_SCH_FAIL` | Esquemático ausente ou `ERC > 0` (erros ou warnings). |
| `12` | `EXIT_DRC_OR_PARITY_FAIL` | `DRC > 0` (erros/warnings/unconnected/exclusions não autorizadas) ou falha `--schematic-parity`. |
| `13` | `EXIT_LVS_MISMATCH` | Divergência independente entre netlist do esquemático e grafo de cobre da PCB (incluindo polaridades). |
| `14` | `EXIT_DERATING_WCCA_FAIL` | Violação de derating (`EEE-INST-002` / `ECSS`) ou componente proibido (tântalo s/ limitação, Y5V, EOL). |
| `15` | `EXIT_ISOLATION_CREEPAGE_FAIL` | Violação de clearance/creepage/altitude/moat (IPC-2221B / IEC 60601-1). |
| `16` | `EXIT_POWER_THERMAL_IPC2152_FAIL` | Trilha ou via abaixo da largura/quantidade IPC-2152, IR drop excessivo ou fusão de Kelvin Sense. |
| `17` | `EXIT_SI_EMC_SPICE_FAIL` | Split-plane crossing, par diferencial fora de tolerância ou falha de simulação `ngspice`/`openEMS`. |
| `18` | `EXIT_DFM_CLASS3_OR_GERBER_FAIL` | Violação IPC-6012 Class 3 (anel anular, aspect ratio, slivers, MLCC stress) ou Gerber/Drill incompleto. |
| `19` | `EXIT_SUPPLY_CHAIN_OR_BOM_FAIL` | MPN ausente, `VALIDAR_LCSC` pendente, peça EOL ou ausência de segunda fonte (quando exigida). |
| `20` | `EXIT_TOOL_OR_ENV_MISSING` | Ferramenta externa obrigatória (`kicad-cli`, `ngspice`, `kibot`, `openEMS`) ausente ou falhou. |

---

### 2.2 Fórmulas e Thresholds por Perfil de Missão

#### Gate G1 — ERC, DRC & Paridade Nativa (`kicad-cli`)
```python
# Comando obrigatório (fail-closed: check=True ou verificação explícita de returncode)
[
    kicad_cli, "pcb", "drc",
    "--format", "json",
    "--severity-all",
    "--refill-zones",
    "--schematic-parity",
    "--output", str(drc_json),
    str(pcb_path),
]
```
- **Condição de PASS:** `erc_errors == 0`, `erc_warnings == 0`, `drc_errors == 0`, `drc_warnings == 0`, `drc_unconnected == 0`, `drc_exclusions == 0` (exceto waivers assinados em `waivers.json` com justificativa técnica e aprovação).

#### Gate G2 — LVS Independente (Netlist ↔ Cobre)
- Extrai netlist do `.kicad_sch` (`kicad-cli sch export netlist`) e compara contra o grafo real de pads/trilhas/vias/zonas do `.kicad_pcb`.
- Verifica 100% dos nós, pinos, atributos de polaridade (diodos A/K, MOSFETs G/D/S, capacitores polarizados +/-, optoacopladores) e ausência de componentes órfãos.

#### Gate G3 — Derating & WCCA (`NASA EEE-INST-002` / `ECSS-Q-ST-30-11C`)

| Componente / Parâmetro | `INDUSTRIAL_CLASS2` | `AGRO_AUTOMOTIVE_CLASS3` | `AEROSPACE_AVIONICS_DAL_A` | `MEDICAL_LIFE_SUPPORT` |
| :--- | :---: | :---: | :---: | :---: |
| **Capacitor Cerâmico (MLCC) — $V_{op} / V_{rated}$** | $\le 0.75$ | $\le 0.50$ | $\le 0.50$ (C0G/X7R apenas) | $\le 0.50$ |
| **Capacitor Eletrolítico — $V_{op} / V_{rated}$** | $\le 0.80$ | $\le 0.65$ | Proibido (ou solid polymer $\le 0.50$) | $\le 0.60$ |
| **Resistor — $P_{diss} / P_{rated}$** | $\le 0.70$ | $\le 0.50$ | $\le 0.50$ | $\le 0.50$ |
| **MOSFET / Diodo — $V_{DS,pk} / V_{BR}$** | $\le 0.80$ | $\le 0.65$ | $\le 0.60$ | $\le 0.65$ |
| **Temperatura de Junção Máx. ($T_j$)** | $\le 115\,^\circ\text{C}$ | $\le 105\,^\circ\text{C}$ ($T_{amb}=85\,^\circ\text{C}$) | $\le 100\,^\circ\text{C}$ ($T_{j,max} - 40\,^\circ\text{C}$) | $\le 95\,^\circ\text{C}$ |
| **Dielétricos Proibidos** | Y5V | Y5V, Z5U | Y5V, Z5U, X5R, Tântalo MnO2 s/ limitação | Y5V, Z5U, Tântalo s/ limitação |

Equação de verificação térmica obrigatória para cada semicondutor/resistor:
$$T_j = T_{amb,\max} + P_{diss,\text{worst-case}} \cdot R_{\theta JA,\text{efetivo}} \le T_{j,\text{limite\_perfil}}$$

#### Gate G4 — Isolamento Galvânico, Creepage & Clearance (`IPC-2221B` / `IEC 60601-1` / Altitude)
- Fator de correção de altitude para clearance em aviação/espaço (IEC 60664-1 Tabela A.2):
  - Até 2.000 m: $K_{alt} = 1.00$
  - 5.000 m: $K_{alt} = 1.48$
  - 10.000 m (33.000 ft): $K_{alt} = 2.67$
  - 15.000 m (50.000 ft): $K_{alt} = 5.00$
- **Regra de Barreira:** Nenhuma trilha, via, zona ou serigrafia condutiva pode invadir a zona de exclusão (*moat*) entre `voltage_domains` isolados (ex.: 2x MOPP = $\ge 8.0\,\text{mm}$ creepage / $\ge 5.0\,\text{mm}$ clearance para 250 VAC).

#### Gate G5 — Integridade de Potência & Térmica (`IPC-2152`)
Fórmula de seção transversal mínima (aproximação conservadora IPC-2221/2152 ajustada para camadas internas/externas):
$$I = k \cdot (\Delta T)^{0.44} \cdot A^{0.725} \implies W_{\min} = \frac{(I / (k \cdot \Delta T^{0.44}))^{1/0.725}}{t_{\text{cobre}}}$$
- **Camada externa:** $k = 0.048$; **Camada interna:** $k = 0.024$ (metade da capacidade térmica).
- **Queda de tensão (IR Drop):** $\Delta V = I \cdot \rho_{Cu}(T) \cdot \frac{L}{W \cdot t} \le \Delta V_{\max,\text{perfil}}$ (típico $\le 1\%$ a $2\%$ da rail).
- **Proteção Kelvin Sense:** Verificar no grafo de cobre que redes marcadas `kelvin_sense: true` conectam-se **exclusivamente** ao pad do resistor shunt/sensor e ao pino do amplificador/ADC, com zero junções intermediárias na trilha de força.

#### Gate G6 — Manufaturabilidade Classe 3 (`IPC-6012 Class 3 / FS`)

| Parâmetro DFM | `INDUSTRIAL_CLASS2` | `AGRO_AUTOMOTIVE_CLASS3` | `AEROSPACE_AVIONICS_DAL_A` | `MEDICAL_LIFE_SUPPORT` |
| :--- | :---: | :---: | :---: | :---: |
| **Anel Anular Externo Mín.** | $0.05\,\text{mm}$ (permite breakout $90^\circ$) | $\ge 0.05\,\text{mm}$ (**0° breakout**) | $\ge 0.05\,\text{mm}$ (**0° breakout** + teardrops) | $\ge 0.05\,\text{mm}$ (**0° breakout**) |
| **Anel Anular Interno Mín.** | $0.025\,\text{mm}$ | $\ge 0.025\,\text{mm}$ (**0° breakout**) | $\ge 0.025\,\text{mm}$ (**0° breakout**) | $\ge 0.025\,\text{mm}$ (**0° breakout**) |
| **Aspect Ratio Máx. (espessura/broca)** | $\le 10:1$ | $\le 8:1$ | $\le 8:1$ | $\le 8:1$ |
| **Distância MLCC ($\ge 0805$) a furo M3/borda** | $\ge 2.0\,\text{mm}$ | $\ge 4.0\,\text{mm}$ (orientação paralela) | $\ge 5.0\,\text{mm}$ (soft-termination) | $\ge 4.0\,\text{mm}$ |
| **Solder Mask Sliver Mín.** | $\ge 0.08\,\text{mm}$ | $\ge 0.10\,\text{mm}$ | $\ge 0.10\,\text{mm}$ | $\ge 0.10\,\text{mm}$ |
| **Verificação Gerber/Excellon** | Opcional | Obrigatória (camadas + M02*/M30) | Obrigatória + hash SHA-256 | Obrigatória + hash SHA-256 |

#### Gate G7 — SI/EMC, SPICE (`ngspice`) & EM (`openEMS`)
- **Split-Plane Crossing:** Projeção 2D de toda trilha de rede crítica (`CAN`, `USB`, `SPI`, `ETH`, `CLK`, `PWM_FAST`) contra os polígonos preenchidos do plano de referência adjacente; qualquer cruzamento de fenda = `FAIL (EXIT_SI_EMC_SPICE_FAIL)`.
- **SPICE (`ngspice`):** Simulação transiente de *load dump* (ISO 16750-2 pulso 5a/5b), *inrush* e estabilidade de Buck/LDO antes da liberação.
- **EM (`gerber2ems` + `openEMS`):** Extração de impedância $Z_0$ e parâmetros S ($S_{11}, S_{21}$) para pares diferenciais e trilhas de alta velocidade em perfis Classe 3/DAL-A.
