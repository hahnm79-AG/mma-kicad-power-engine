# Instrucoes do Repositorio — mma-kicad-power-engine (Motor 1)
- **Handoff (inicio):** Leia `ESTADO_ATUAL.md` e `C:\projetos\docs\TIME_MMA\HANDOFF_ATIVO.md`.
- **Handoff (fim):** Atualize `ESTADO_ATUAL.md` (<= 40 linhas) e `HANDOFF_ATIVO.md` (<= 10 linhas).
- **Regras:** Zero tolerancia ERC/DRC (0/0/0/0), sem loop contra limite fisico/termico, respeitar sintaxe KiCad 10 e licoes L01–L07 (`docs\TIME_MMA\LESSONS_LEARNED.md`).
- **Portao:** Rodar `.venv\Scripts\python.exe -m pytest` e `gate_hardware_kicad.ps1` antes de entregas.
