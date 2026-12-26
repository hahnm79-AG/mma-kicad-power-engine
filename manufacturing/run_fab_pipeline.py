"""Orchestrate KiKit (2x2 panel) + KiBot (Gerbers/Drill/CPL/BOM/iBOM/STEP/3D)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def run_fab_pipeline(pcb_path: Path, out_dir: Path, dry_run: bool = False) -> int:
    mfg_dir = Path(__file__).resolve().parent
    kikit_cfg = mfg_dir / "kikit_panel_4l.json"
    kibot_cfg = mfg_dir / "kibot_industrial_4l.yaml"

    out_dir.mkdir(parents=True, exist_ok=True)
    panel_pcb = out_dir / f"{pcb_path.stem}_panel_2x2.kicad_pcb"

    commands = [
        ["kikit", "panelize", "-p", str(kikit_cfg), str(pcb_path), str(panel_pcb)],
        ["kibot", "-c", str(kibot_cfg), "-b", str(pcb_path), "-d", str(out_dir)],
    ]

    if dry_run:
        for cmd in commands:
            print("[DRY-RUN]", " ".join(cmd))
        return 0

    for cmd in commands:
        exe = cmd[0]
        if shutil.which(exe) is None:
            print(f"[INFO] '{exe}' not installed in PATH. Planned command: {' '.join(cmd)}")
            continue
        res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            return res.returncode
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run KiKit + KiBot fabrication pipeline.")
    parser.add_argument("pcb", type=Path, help="Input .kicad_pcb file.")
    parser.add_argument("--out", type=Path, default=Path("fab_out"), help="Output directory.")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without executing.")
    args = parser.parse_args()
    return run_fab_pipeline(args.pcb.resolve(), args.out.resolve(), dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
