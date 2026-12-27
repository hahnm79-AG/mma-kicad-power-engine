# Prontidão GitHub — `mma-kicad-power-engine` v2.0.0

## Resumo de Release v2.0.0
- **Versão:** `2.0.0` (`pyproject.toml` + `src/mma_pcb_engine/__init__.py`)
- **Gates integrados (G1 a G7):**
  - `G1`: KiCad ERC/DRC/Parity *fail-closed* (`kicad_gate.py`, auto-descoberta `C:\Program Files\KiCad\*\bin\kicad-cli.exe`)
  - `G2`: IPC-2152 térmico/cobre pesado (`ipc2152.py`)
  - `G3`: BOM & placeholders proibidos (`auditor.py`)
  - `G4`: Netlist Linter Tier-1 (`netlist_linter.py`)
  - `G5`: DFX / Yield Classe 3 (`dfx_yield_gate.py`)
  - `G6`: EMC / ESD / Isolamento (`emc_esd_gate.py`)
  - `G7`: Derating NASA EEE-INST-002 + PVT ADC (`derating_engine.py`)
  - Contrato HW/FW determinístico com `SHA-256` (`hw_contract.py`)
- **Empacotamento Wheel/GitHub:**
  - Dependência automática declarada via AST: `pyyaml>=6.0` (`requires-python >= 3.10`).
  - Perfis YAML embutidos no pacote (`src/mma_pcb_engine/profiles/*.yaml`) carregados via `importlib.resources`.
  - Ponto de entrada `python -m mma_pcb_engine` (`__main__.py`) + comando `mma-pcb doctor`.
- **Testes & Qualidade:** `pytest -v` (32 testes, incluindo 5 mutantes PR #1 + 6 mutantes PR #2), `ruff check .` (0 erros), `auditoria_projeto.ps1` (`GO FOR LAUNCH`).

## Como publicar com segurança
Revise `git status` e execute em 1 clique:
```powershell
powershell -ExecutionPolicy Bypass -File .\SUBIR_GITHUB_V2.ps1
```
