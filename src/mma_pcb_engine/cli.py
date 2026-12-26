"""Command-line interface for mma-kicad-power-engine (`mma-pcb`)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from mma_pcb_engine import __version__
from mma_pcb_engine.kicad_gate import run_kicad_gate
from mma_pcb_engine.memory_telemetry import suggest_profile_from_memory
from mma_pcb_engine.render_3d import export_step_and_renders


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mma-pcb",
        description="M.M.A. KiCad Power Engine — 4L 2oz industrial PCB automation CLI.",
    )
    parser.add_argument("--version", action="version", version=f"mma-pcb {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run full validation + profile pipeline on a .kicad_pcb.")
    p_run.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_run.add_argument("--copper-oz", type=float, default=2.0, help="Copper weight in oz.")
    p_run.add_argument("--memory", type=Path, default=Path("memory/lessons_seed.jsonl"))
    p_run.add_argument("--sch", type=Path, default=None, help="Optional .kicad_sch for ERC.")

    p_gate = sub.add_parser("gate", help="Run zero-tolerance ERC/DRC binary gate.")
    p_gate.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_gate.add_argument("--sch", type=Path, default=None, help="Optional .kicad_sch for ERC.")

    p_render = sub.add_parser("render", help="Export .STEP + 3 high-res 1920x1080 PNG renders.")
    p_render.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_render.add_argument("--out", type=Path, default=Path("docs/assets"))
    p_render.add_argument("--prefix", type=str, default="demo")

    p_fab = sub.add_parser("fab", help="Run KiKit/KiBot manufacturing export pipeline.")
    p_fab.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_fab.add_argument("--out", type=Path, default=Path("fab_out"))
    p_fab.add_argument("--dry-run", action="store_true", help="Print planned fab commands only.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "gate":
        report = run_kicad_gate(args.pcb, sch_path=args.sch)
        print(report.summary)
        return 0 if report.passed else 2

    if args.command == "render":
        bundle = export_step_and_renders(args.pcb, args.out, prefix=args.prefix)
        print(
            json.dumps(
                {
                    "step": str(bundle.step_path),
                    "iso": str(bundle.iso_top_png),
                    "top": str(bundle.top_png),
                    "bottom": str(bundle.bottom_png),
                },
                indent=2,
            )
        )
        return 0

    if args.command == "run":
        profile = suggest_profile_from_memory(args.memory, copper_oz=args.copper_oz)
        report = run_kicad_gate(args.pcb, sch_path=args.sch)
        print(json.dumps({"profile": profile, "gate": report.summary}, indent=2))
        return 0 if report.passed else 2

    if args.command == "fab":
        fab_script = Path(__file__).resolve().parents[2] / "manufacturing" / "run_fab_pipeline.py"
        cmd = [sys.executable, str(fab_script), str(args.pcb), "--out", str(args.out)]
        if args.dry_run:
            cmd.append("--dry-run")
        res = subprocess.run(cmd, check=False)
        return res.returncode

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
