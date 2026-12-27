# 04 — Camada de Engenharia Tier-1 (Apple / NVIDIA / Tesla — DfX, PDN, SI/EMC, PVT e NPI)

**Escopo:** Elevar o `mma_kicad_power_engine` v2.0 além da conformidade Aeroespacial/Médica (sobrevivência, derating e isolamento) incorporando os **6 Domínios Tier-1 (Domínios 13 a 18)** focados em zero falhas silenciosas, integridade elétrica AC/EMC, rendimento fabril $> 99{,}5\%$ (DfX) e governança NPI (`Proto → EVT → DVT → PVT → MP`).

---

## Domínio 13 — Governança NPI em Portões (`--stage [proto|evt|dvt|pvt]`)

Em vez de um único modo rígido que trava protótipos iniciais ou um modo frouxo que deixa defeitos vazarem para produção, o engine adota uma **Matriz de Liberação Progressiva**:

| Gate / Domínio | `proto` (Bancada) | `evt` (Engenharia) | `dvt` (Qualificação) | `pvt` (Produção / MP) |
| :--- | :---: | :---: | :---: | :---: |
| **G1: ERC/DRC (`--refill-zones --schematic-parity`)** | **BLOCK** | **BLOCK** | **BLOCK** | **BLOCK** |
| **G2: LVS Independente & Polaridades** | **BLOCK** | **BLOCK** | **BLOCK** | **BLOCK** |
| **G3: Derating & WCCA (`EEE-INST-002`)** | WARN | **BLOCK** | **BLOCK** | **BLOCK** |
| **G4: Isolamento, Creepage & Altitude** | **BLOCK** | **BLOCK** | **BLOCK** | **BLOCK** |
| **G5: Potência `IPC-2152` & Kelvin Sense** | WARN | **BLOCK** | **BLOCK** | **BLOCK** |
| **D14: PDN AC & Loop de Desacoplamento** | INFO | WARN | **BLOCK** | **BLOCK** |
| **D15: Netlist Linter (Back-power, Strapping, Buses)** | **BLOCK** | **BLOCK** | **BLOCK** | **BLOCK** |
| **D16: DfX Yield > 99,5% (MLCC, Tombstoning, VIPPO)** | INFO | WARN | **BLOCK** | **BLOCK** |
| **D17: EMC, ESD Zero-Stub & Via Stitching** | WARN | **BLOCK** | **BLOCK** | **BLOCK** |
| **D18: Análise de Cantos PVT (`-40°C..+105°C`)** | INFO | WARN | **BLOCK** | **BLOCK** |
| **BOM Congelada, MPN Real, Zero `VALIDAR_LCSC`, ECO** | INFO | WARN | **BLOCK** | **BLOCK** + Hash DHF |

---

## Domínio 14 — Integridade de Energia AC (PDN) & Desacoplamento Cirúrgico

### 14.1 Impedância Alvo da PDN ($Z_{\text{target}}$)
Para cada rail de alimentação (ex.: `3V3_MCU`, `5V_CAN`, `1V2_CORE`), o motor calcula:
$$Z_{\text{target}} = \frac{V_{\text{rail}} \cdot \text{ripple\_max\_pct}}{\Delta I_{\text{transiente}}}$$
Exemplo: `3.3 V` com ripple máximo de $3\%$ ($99\,\text{mV}$) e degrau de corrente $\Delta I = 0.5\,\text{A} \implies Z_{\text{target}} = 0.198\,\Omega$.

### 14.2 Validação Geométrica de Desacoplamento & Indutância de Loop
O parser de `.kicad_pcb` audita cada CI de potência/MCU:
1. **Distância de Loop:** soma do comprimento de trilha `pino VCC → pad C_dec → via GND` deve ser $\le 3{,}0\,\text{mm}$ (DVT/PVT) para capacitores de alta frequência (`100 nF` / `10 nF`).
2. **Ordenação Física:** o capacitor de menor capacitância/menor encapsulamento (`0402`/`0603`) deve estar fisicamente mais próximo do pino de alimentação do que o capacitor *bulk* (`10 µF`/`100 µF`).
3. **Detecção de *Swiss-Cheese Planes*:** identifica fileiras de vias cujas antipads se sobrepõem criando fendas maiores que $3\times$ a largura da trilha de retorno adjacente, bloqueando estrangulamento de planos GND/PWR.
4. **Segregação de Vias GND:** proíbe que vias de retorno de chaves de potência (`PGND` / MOSFETs / Buck SW) compartilhem a mesma via ou ilha estreita de retorno com referência analógica (`AGND` / ADC / Shunt).

---

## Domínio 15 — Netlist Linter Inteligente (Checklist Elétrico Estilo Apple)

Análise estática sobre o grafo elétrico (`.kicad_sch` + netlist + atributos de pinos) para caçar falhas invisíveis ao ERC padrão do KiCad:

1. **Back-Powering & Vazamento entre Domínios de Tensão:**
   - Mapeia o domínio de tensão de cada pino (`3V3`, `5V`, `12V_IGN`, `24V_BAT`, `ALWAYS_ON`).
   - **Bloqueio:** qualquer rede conectando diretamente um output de domínio superior ($> V_{DD} + 0{,}3\,\text{V}$) a um input de domínio inferior sem divisor resistivo, *level shifter* ou isolamento; ou domínio `ALWAYS_ON` conectado a domínio comutável sem buffer/isolamento (evita alimentação fantasma via diodo de ESD interno do MCU).
2. **Conflito de Strapping / Boot Pins:**
   - Base de regras por família de MCU (ESP32/S3/C3: `GPIO0`, `GPIO2`, `GPIO45`, `GPIO46`, `EN`; STM32: `BOOT0`, `NRST`).
   - **Bloqueio:** periférico ou pull-up/pull-down externo puxando pino de boot para estado inválido de inicialização ou conflitando com nível lógico de Flash/PSRAM.
3. **Integridade de Barramentos & Cargas Indutivas:**
   - **I2C:** calcula $R_{p,\min} = \frac{V_{DD} - V_{OL,\max}}{I_{OL}}$ e $R_{p,\max} = \frac{t_r}{0{,}8473 \cdot C_{\text{bus}}}$, exigindo pull-ups presentes e dentro da faixa.
   - **CAN / USB / Diferenciais:** verifica presença de terminação $120\,\Omega$ (ou jumper previsto) em CAN, consistência de polaridade (`CAN_H↔CAN_H`, `D+↔D+`) e casamento de par diferencial.
   - **Cargas Indutivas (Relés / Solenoides / Válvulas):** exige diodo de roda-livre (*flyback*), TVS ou circuito *snubber* conectado ao nó de chaveamento.
4. **Sequenciamento de Alimentação & Reset:**
   - Verifica presença de circuito supervisor de tensão (*brown-out*), RC ou supervisor dedicado no pino `RESET/EN`, e watchdog externo (obrigatório em `AGRO_AUTOMOTIVE_CLASS3` / `AEROSPACE_DAL_A`).

---

## Domínio 16 — DfX de Alto Rendimento Fabril (DFM / DFA / DFT > 99,5% Yield)

Checagens determinísticas sobre `.kicad_pcb` e Gerbers:

1. **Estresse Mecânico em MLCCs (Anti-Trinca / Curto em Campo):**
   - Bloqueia capacitores cerâmicos $\ge 0805$ a menos de $4{,}0\,\text{mm}$ de bordas de placa, *V-score*, *mouse-bites* ou furos de fixação M3/M4.
   - Alerta/bloqueia orientação perpendicular à linha de maior flexão mecânica junto a conectores pesados ou parafusos.
2. **Soldabilidade, Reflow & Balanceamento de Cobre:**
   - **Solder Mask Dams:** mínimo $\ge 0{,}10\,\text{mm}$ ($100\,\mu\text{m}$) entre pads adjacentes de CIs *fine-pitch* (previne pontes de solda).
   - **Anti-Tombstoning (0402/0603):** razão de largura das trilhas conectadas aos 2 pads de um passivo pequeno $\le 2{,}5\times$, e exigência de *thermal relief* quando conectado a planos de cobre pesado (`2 oz`).
   - **Balanceamento de Cobre:** diferença de densidade de cobre entre camadas simétricas (`F.Cu` vs `B.Cu`, `In1.Cu` vs `In2.Cu`) $\le 15\%$ (previne empenamento no reflow).
   - **Via-in-Pad:** qualquer via dentro de pad SMD exige flag explícita `VIPPO` (filled & capped) no manifesto de fabricação; caso contrário = `FAIL`.
   - **Acesso Pick-and-Place / Retrabalho:** distância mínima entre componentes altos ($h > 8\,\text{mm}$, ex.: eletrolíticos/relés) e SMDs pequenos adjacentes $\ge 2{,}0\,\text{mm}$.
3. **Cobertura de Inspeção e Teste (AOI / ICT / FCT):**
   - Exige Test Points acessíveis ($\varnothing \ge 0{,}8\,\text{mm}$, espaçamento $\ge 1{,}27\,\text{mm}$) em 100% das rails de alimentação, sinais de boot/debug (`SWD/JTAG/UART/USB`) e barramentos (`CAN/RS485`).
   - Exige 2 fiduciais locais para qualquer CI com *pitch* $\le 0{,}5\,\text{mm}$.

---

## Domínio 17 — EMC, Blindagem & Roteamento Cirúrgico de Proteção (ESD / Surto / EMI)

1. **Regra ESD Zero-Stub (Roteamento "Flow-Through"):**
   - Para toda rede que entra/sai por conector externo (`J*`), o componente de proteção (TVS / ESD / Varistor) deve estar fisicamente **entre** o pino do conector e o CI protegido, com *stub* lateral $\le 1{,}5\,\text{mm}$ e via direta ao plano de terra/chassis a $\le 1{,}5\,\text{mm}$ do pad de retorno do TVS.
2. **Continuidade de Retorno & Via Stitching:**
   - Toda trilha de sinal rápido ou diferencial (`CAN`, `USB`, `SPI`, `ETH`, `CLK`, `PWM_FAST`) que transita de camada (ex.: `F.Cu → B.Cu`) exige uma via de costura (*stitching via*) conectando os planos de referência adjacentes a uma distância $\le 2{,}0\,\text{mm}$ da via de sinal.
3. **Contenção de EMI:**
   - Bloqueio absoluto de trilhas de clock, nó de chaveamento (`SW` de Buck/Boost) ou pares diferenciais correndo a menos de $1{,}5\,\text{mm}$ da borda da placa (`Edge.Cuts`) ou cruzando fendas (*split planes*).
   - Verificação de *via fence* (espaçamento $\le \lambda_{\min}/20$, típico $\le 5\,\text{mm}$ em industrial/agro) ao longo das bordas da placa e sob *shield cans*.

---

## Domínio 18 — Análise de Cantos PVT (*Process, Voltage, Temperature*)

Para circuitos críticos (divisores de ADC, feedback de reguladores Buck/LDO, comparadores de sobrecorrente/sobretensão e drivers de MOSFET), o motor executa varredura automática nos **8 a 16 cantos extremos**:
- **Tensão ($V$):** $V_{\text{cold-crank}} = 9{,}0\,\text{V}$ (ou $V_{\min}$ do perfil) até $V_{\text{load-dump}} = 36{,}0\,\text{V}$ / $40{,}0\,\text{V}$ (ISO 16750-2).
- **Temperatura ($T$):** $-40\,^\circ\text{C}$ a $+105\,^\circ\text{C}$ (Agro/Auto) ou $+125\,^\circ\text{C}$ (Aero/Motor).
- **Processo / Envelhecimento ($P$):** tolerância de resistores ($\pm 1\% / \pm 5\%$ + TCR), queda efetiva de capacitância de MLCCs por **DC Bias** (típico $-30\%$ a $-60\%$ em X7R/X5R na tensão de trabalho) e envelhecimento de 10 anos.
- **Critério de Bloqueio:** gera a **Margem Mínima em %** para cada requisito (ex.: $V_{\text{ADC}} \le 3{,}3\,\text{V}$, $V_{GS} \ge V_{GS,\text{on}}$ em $-40\,^\circ\text{C}$ e $9\,\text{V}$). Qualquer canto com margem $< 0\%$ = **`FAIL (EXIT_PVT_CORNER_FAIL)`**.

---

## Mapeamento de Retorno Imediato para as 5 Placas do `Combine_RetroFit`

| Domínio Tier-1 | Impacto Direto em `pcb1_ccu`, `pcb1b_armrest`, `pcb2_ssu`, `pcb3a_pmu`, `pcb3b_pmu` | Prioridade |
| :--- | :--- | :---: |
| **D15 — Netlist Linter** | Detecta *back-powering* entre barramento 12V/24V e ESP32 3,3V, conflitos de strapping pins do ESP32, falta de flyback em relés/solenoides e terminação CAN. | **ALTÍSSIMA (PR #2)** |
| **D16 — DfX (MLCC Stress)** | Colheitadeira tem vibração severa: bloqueia MLCCs $\ge 0805$ perto de furos M3/bordas antes de trincarem em curto no campo. | **ALTÍSSIMA (PR #2)** |
| **D17 — ESD Zero-Stub & Via Stitching** | Protege conectores de chicote agrícola contra ESD/surto e evita queda de barramento CAN por ruído de PWM/chaveamento. | **ALTÍSSIMA (PR #2)** |
| **D13 — Governança NPI** | Permite rodar `Combine_RetroFit` em `--stage dvt` (bloqueando campo/confiabilidade) e depois `pvt` (congelando BOM/Gerbers). | **ALTA (PR #1)** |
| **D14 — PDN & Desacoplamento** | Garante estabilidade do MCU e transceptores CAN durante transientes de acionamento de cargas pesadas nas PMUs (`pcb3a`/`pcb3b`). | **ALTA (PR #2)** |
| **D18 — Cantos PVT (9V–36V)** | Prova matematicamente que divisores de leitura de bateria, Buck e drivers de MOSFET funcionam tanto na partida a frio (`9 V`, `-10°C`) quanto no *load dump* (`36 V`, `+85°C`). | **ALTA (PR #3)** |
