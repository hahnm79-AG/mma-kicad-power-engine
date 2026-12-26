# Playbook PCB Industrial (KiCad 10 · 4 Camadas `1 oz` / `2 oz` Alta Corrente)

> Guia tecnico open-source de engenharia de layout de potencia para o `mma-kicad-power-engine`.

## 1. Stackup & Pisos Rigidos IPC/DFM
- **4 Camadas:** `F.Cu` (sinais + SMD) / `In1.Cu` (plano GND) / `In2.Cu` (planos de potencia `24 V` / `70 A`, `+5V`, `+3V3`) / `B.Cu` (sinais + espinha dorsal de alta corrente).
- **Piso rigido (nunca relaxar):** `Power_HV >= 0.50 mm` (zona `>= 0.52 mm`), `Power_LV >= 0.25 mm`, `Default >= 0.20 mm`, trilhas `>= 0.20 mm` (sinal) e `>= 0.25 mm` (potencia).
- **Segregacao de `local_clearance` em planos:** `GND = 0.22 mm`, `Power_LV = 0.26 mm`, `Power_HV >= 0.52 mm`, com `ISLAND_REMOVAL_MODE_ALWAYS` e `min_thickness = 0.15 mm`.

## 2. Pipeline Deterministico em 3 Estagios
1. **Estagio 1 — Placement + Pre-Rota Fail-Fast:**
   - Pre-rotear blocos criticos (Buck, barramento CAN, cristal, uniao de pads SMD duplicados nao-GND como aba termica + pino 2 DPAK/TO-252).
   - Aplicar zonas de cobre pesado (`2 oz`) com clusterizacao `Y <= 25 mm` e espinha dorsal encadeada `1.20 mm locked` em `B.Cu` respeitando `edge_margin_mm`.
   - Rodar DRC pre-rota: abortar imediatamente se houver violacoes.
2. **Estagio 2 — Patch DSN + FreeRouting Anti-Zumbi + Zonas:**
   - **Fanout pre-rota:** criar vias `locked` respeitando `RuleArea`. Proibido stitching cego pos-rota.
   - **Planos internos blindados:** converter `In1.Cu` e `In2.Cu` para `(type power)` no `.dsn` em placas `2 oz`.
   - **NetClass nativa por pino-stub:** criar stubs de 1 pino (`__pstub_N`) na respectiva `(class ...)` para preservar clearance nativo sem keepouts artificiais.
   - **Higiene de processo:** executar FreeRouting via `subprocess.Popen` com `taskkill /F /T /PID` (Windows) ou `os.killpg` (Linux) em `TimeoutExpired`, excecoes e `finally`.
3. **Estagio 3 — Portao Binario Zero-Tolerancia:**
   - Veredito aceito somente com **`ERC 0/0`, `DRC 0`, `unconnected 0` (`PASS 0/0/0/0`)**.

## 3. Fabricacao Automatizada (KiKit + KiBot)
- **KiKit:** panelizacao `2x2` com rails `5 mm`, fiduciais, furos tooling e mouse-bites.
- **KiBot:** exportacao declarativa de Gerbers (JLCPCB/PCBWay), Excellon Drill, CPL, BOM, Interactive HTML BOM, `.STEP` e renders 3D.
