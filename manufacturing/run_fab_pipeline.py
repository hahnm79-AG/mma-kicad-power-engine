"""Orchestrate KiKit (2x2 panel) + KiBot (Gerbers/Drill/CPL/BOM/iBOM/STEP/3D) fail-closed."""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

from mma_pcb_engine.exit_codes import ExitCode


def _validate_fab_artifacts(out_dir: Path, panel_pcb: Path) -> list[str]:
    """Verify required fabrication outputs exist and are non-empty (> 0 bytes)."""
    missing: list[str] = []
    if not panel_pcb.exists() or panel_pcb.stat().st_size == 0:
        missing.append(f"panel_pcb:{panel_pcb.name}")

    files = [p for p in out_dir.rglob("*") if p.is_file() and p.stat().st_size > 0]
    suffixes = {p.suffix.lower() for p in files}
    names_lower = [p.name.lower() for p in files]

    has_gerber = bool(suffixes & {".gbr", ".gtl", ".gbl", ".gts", ".gbs", ".gm1", ".gko"})
    has_drill = bool(suffixes & {".drl", ".xln"})
    has_bom = any("bom" in name for name in names_lower)
    has_cpl = any(k in name for name in names_lower for k in ("cpl", "pos", "placement"))

    if not has_gerber:
        missing.append("gerbers")
    if not has_drill:
        missing.append("excellon_drill")
    if not has_bom:
        missing.append("bom")
    if not has_cpl:
        missing.append("cpl_pos")
    return missing


def run_fab_pipeline(pcb_path: Path, out_dir: Path, dry_run: bool = False) -> int:
    """Run KiKit + KiBot fabrication pipeline with strict fail-closed validation."""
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
        return int(ExitCode.PASS)

    for cmd in commands:
        exe = cmd[0]
        if shutil.which(exe) is None:
            print(f"[FAIL] Required fabrication tool '{exe}' not found in PATH.")
            return int(ExitCode.ERR_ENV_OR_TOOL_MISSING)

    for cmd in commands:
        res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            print(f"[FAIL] Fabrication command failed (rc={res.returncode}): {' '.join(cmd)}")
            return int(ExitCode.FAIL_FABRICATION_PIPELINE)

    missing = _validate_fab_artifacts(out_dir, panel_pcb)
    if missing:
        print(f"[FAIL] Missing or empty fabrication artifacts: {', '.join(missing)}")
        return int(ExitCode.FAIL_FABRICATION_PIPELINE)

    return int(ExitCode.PASS)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run KiKit + KiBot fabrication pipeline.")
    parser.add_argument("pcb", type=Path, help="Input .kicad_pcb file.")
    parser.add_argument("--out", type=Path, default=Path("fab_out"), help="Output directory.")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without executing.")
    args = parser.parse_args()
    return run_fab_pipeline(args.pcb.resolve(), args.out.resolve(), dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
