# M.M.A. KiCad Power Engine (`v1.0.0`)

Ferramenta **open-source gratuita** de auditoria, validação Fail-Closed (**G1–G10**) e exportação de fabricação em 1 comando para **PCBs industriais e automotivas/agrícolas de potência no KiCad 10** (4 camadas, cobre pesado 2 oz, até 70 A).

> **Garantia de Segurança:** o modo padrão `--audit-only` é **100% somente leitura** (nunca altera arquivos da sua placa). Nenhum gate pode retornar `PASS` com `items_checked == 0` (Anti-Zero-Silencioso).

---

## Os 10 Gates Fail-Closed (G1–G10)

| Gate | O que valida | Normas / Referências |
|---|---|---|
| **G1 — ERC / DRC / LVS** | ERC, DRC (`--severity-all --refill-zones`), paridade esquemático/netlist↔PCB | KiCad 10 CLI, IPC-6012 Classe 3 |
| **G2 — BOM & Supply Chain** | Marcadores proibidos (`TBD`, `TODO`, `VALIDAR_LCSC`), MPN, footprint e valor | NASA-STD-8739, BOM Lifecycle |
| **G3 — Física IPC-2152** | Largura de trilha × corrente × ΔT (2 oz, ΔT ≤ 20 °C, Tamb 85 °C) | IPC-2152 |
| **G4 — Netlist Linter** | Back-powering HV→MCU, terminação CAN 120 Ω (interna ou externa declarada), pull-ups I2C | ISO 11898-2, Hartley, Ott |
| **G5 — DfX Yield & Mecânica** | MLCC ≥ 3,0 mm de bordas/M3, fiduciais, VIPPO, anel anular Classe 3 (50/25 µm), aspect ratio | IPC-6012 Classe 3, IPC-7351, IPC-4761 |
| **G6 — EMC / ESD / Isolação** | Stub ESD ≤ 1,5 mm (flow-through), vias de retorno GND ≤ 1,5 mm, clearance/creepage | Henry Ott, Rick Hartley, IPC-2221B, ISO 16750-2 |
| **G7 — Derating & PVT** | Derating MLCC (≤ 50%), eletrolítico (≤ 65%), MOSFET Vds, Tj ≤ 105 °C, dielétricos proibidos | NASA EEE-INST-002, AEC-Q200 |
| **G8 — SPICE / PVT 8-Corners** | 8 corners PVT (tensão, temperatura, tolerância) em divisores ADC e MOSFETs | NASA WCA, LTspice / ngspice |
| **G9 — SI / Impedância Diferencial** | Impedância diferencial CAN (120 Ω), USB (90 Ω), ETH (100 Ω) e skew | IPC-2141, Eric Bogatin, Howard Johnson |
| **G10 — CAM LVS Independente** | Zonas de cobre preenchidas (`filled_polygon`) + LVS independente via IPC-D-356A | Valor NPI / CAM350 (Zero Self-Grading) |

### Entendendo os 3 Status
- **`PASS`**: gate executou com `items_checked > 0` e zero violações bloqueantes.
- **`FAIL`**: violação real encontrada com componente/rede/coordenada, valor medido vs. limite e ação corretiva.
- **`UNEVALUABLE`**: faltou arquivo, especificação (`current_map.json` / `op_spec.json`) ou ferramenta externa — o motor **nunca** aprova no escuro.

---

## Quickstart (Windows PowerShell e Linux)

### 1. Instalação
```bash
git clone https://github.com/mma-agro/mma-kicad-power-engine.git
cd mma-kicad-power-engine
python -m venv .venv
```

- **Windows (PowerShell):** `.\.venv\Scripts\pip.exe install -e ".[dev]"`
- **Linux / macOS:** `source .venv/bin/activate && pip install -e ".[dev]"`

### 2. Verificar Ambiente (`doctor`)
```bash
mma-pcb doctor
```

### 3. Auditar Placa Demo (Somente Leitura — `--audit-only`)
```bash
mma-pcb audit --audit-only --board-dir examples/demo_power_4l_2oz --out-dir reports/audit_demo
```

**Flags opcionais Tier-1 (sem dependências pesadas):**
- `--with-thermal`: gera mapa eletrotérmico 2D (diferenças finitas em Python puro) + IR-drop (`thermal_2d_report.md`/`.json`);
- `--with-pof`: gera triagem Physics of Failure (Engelmaier / IPC-9701 + vibração ISO 16750-3 para componentes pesados, `pof_reliability_report.md`/`.json`);
- `--with-tier1`: ativa `--with-thermal`, `--with-pof` e consulta a ponte EM 3D OpenEMS (opcional via Linux/WSL2; retorna `UNEVALUABLE` limpo se não instalado).

```bash
mma-pcb audit --audit-only --with-tier1 --board-dir examples/demo_power_4l_2oz --out-dir reports/audit_demo
```

### 4. Correção Assistida Transacional (`--fix-safe`)
Cria snapshot atômico, aplica apenas correções determinísticas válidas, re-audita imediatamente e executa **rollback automático** em caso de regressão ou ciclo (`LOOP_DETECTED`):
```bash
mma-pcb audit --fix-safe --board-dir examples/demo_power_4l_2oz --out-dir reports/fix_demo
```

### 5. Pacote Completo de Fabricação em 1 Comando
Exporta Gerbers (4 camadas + Máscara + Silk + Edge.Cuts), Excellon Drill, IPC-D-356A, BOM, CPL e STEP 3D (via KiKit/KiBot ou nativamente via `kicad-cli` 10):
```bash
mma-pcb fab examples/demo_power_4l_2oz/demo_power_4l_2oz.kicad_pcb --out reports/fab_demo
```

---

## Contribua e Teste na Sua Placa
Encontrou um bug, falso positivo ou quer sugerir um novo gate? Abra uma [Issue](.github/ISSUE_TEMPLATE/bug_report.yml) anexando a saída do `mma-pcb doctor`.
