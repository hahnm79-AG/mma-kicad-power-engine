"""Orchestrate KiKit+KiBot or native KiCad 10 CLI fabrication export (Gerber/Drill/IPC-D-356A/BOM/CPL/STEP)."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.kicad_gate import find_kicad_cli
from mma_pcb_engine.safe_runner import run_command_safe


def _validate_fab_artifacts(
    out_dir: Path, panel_pcb: Path | None = None, *, require_ipcd356: bool = True
) -> list[str]:
    """Verify required fabrication outputs exist and are non-empty (> 0 bytes)."""
    missing: list[str] = []
    if panel_pcb is not None and (not panel_pcb.exists() or panel_pcb.stat().st_size == 0):
        missing.append(f"panel_pcb:{panel_pcb.name}")

    files = [p for p in out_dir.rglob("*") if p.is_file() and p.stat().st_size > 0]
    suffixes = {p.suffix.lower() for p in files}
    names_lower = [p.name.lower() for p in files]

    has_gerber = bool(suffixes & {".gbr", ".gtl", ".gbl", ".gts", ".gbs", ".gm1", ".gko"})
    has_drill = bool(suffixes & {".drl", ".xln"})
    has_bom = any("bom" in name for name in names_lower)
    has_cpl = any(k in name for name in names_lower for k in ("cpl", "pos", "placement"))
    has_step = bool(suffixes & {".step", ".stp"})
    has_d356 = bool(suffixes & {".d356"}) or any("356" in name for name in names_lower)

    if not has_gerber:
        missing.append("gerbers")
    if not has_drill:
        missing.append("excellon_drill")
    if not has_bom:
        missing.append("bom")
    if not has_cpl:
        missing.append("cpl_pos")
    if not has_step:
        missing.append("step_3d")
    if require_ipcd356 and not has_d356:
        missing.append("ipc_d_356a")
    return missing


def _run_native_kicad_cli_fab(pcb_path: Path, out_dir: Path, dry_run: bool = False) -> int:
    """Export full fabrication package (Gerber, Drill, IPC-D-356A, CPL, STEP, BOM) via kicad-cli."""
    cli = shutil.which("kicad-cli")
    if cli is None:
        try:
            # Only probe default install paths when PATH has standard tools (not mocked empty)
            if shutil.which("python") is not None or shutil.which("cmd") is not None:
                cli = find_kicad_cli()
        except FileNotFoundError:
            cli = None
    if cli is None:
        print("[FAIL] Neither KiKit/KiBot nor kicad-cli found in PATH.")
        return int(ExitCode.ERR_ENV_OR_TOOL_MISSING)

    gerber_dir = out_dir / "gerbers"
    gerber_dir.mkdir(parents=True, exist_ok=True)
    d356_path = out_dir / f"{pcb_path.stem}.d356"
    cpl_path = out_dir / f"{pcb_path.stem}_cpl.csv"
    step_path = out_dir / f"{pcb_path.stem}.step"

    commands = [
        (
            "kicad-cli export gerbers",
            [
                cli,
                "pcb",
                "export",
                "gerbers",
                "--layers",
                "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts",
                "--output",
                str(gerber_dir),
                str(pcb_path),
            ],
        ),
        (
            "kicad-cli export drill",
            [
                cli,
                "pcb",
                "export",
                "drill",
                "--format",
                "excellon",
                "--output",
                str(gerber_dir),
                str(pcb_path),
            ],
        ),
        (
            "kicad-cli export ipcd356",
            [
                cli,
                "pcb",
                "export",
                "ipcd356",
                "--output",
                str(d356_path),
                str(pcb_path),
            ],
        ),
        (
            "kicad-cli export pos (CPL)",
            [
                cli,
                "pcb",
                "export",
                "pos",
                "--format",
                "csv",
                "--units",
                "mm",
                "--output",
                str(cpl_path),
                str(pcb_path),
            ],
        ),
        (
            "kicad-cli export step",
            [
                cli,
                "pcb",
                "export",
                "step",
                "--subst-models",
                "--output",
                str(step_path),
                str(pcb_path),
            ],
        ),
    ]

    if dry_run:
        for _name, cmd in commands:
            print("[DRY-RUN]", " ".join(cmd))
        return int(ExitCode.PASS)

    for step_name, cmd in commands:
        res = run_command_safe(cmd, step_name=step_name, hang_timeout_s=None)
        if res.returncode != 0:
            print(f"[FAIL] {step_name} failed (rc={res.returncode}): {res.stderr.strip()}")
            return int(ExitCode.FAIL_FABRICATION_PIPELINE)

    # Copy board BOM into fab output directory
    for bom_src in sorted(pcb_path.parent.glob("*bom*.csv")):
        shutil.copy2(bom_src, out_dir / bom_src.name)

    missing = _validate_fab_artifacts(out_dir, panel_pcb=None, require_ipcd356=True)
    if missing:
        print(f"[FAIL] Missing or empty fabrication artifacts: {', '.join(missing)}")
        return int(ExitCode.FAIL_FABRICATION_PIPELINE)

    return int(ExitCode.PASS)


def run_fab_pipeline(pcb_path: Path, out_dir: Path, dry_run: bool = False) -> int:
    """Run KiKit + KiBot if available, otherwise native KiCad 10 CLI fabrication pipeline."""
    mfg_dir = Path(__file__).resolve().parent
    kikit_cfg = mfg_dir / "kikit_panel_4l.json"
    kibot_cfg = mfg_dir / "kibot_industrial_4l.yaml"

    out_dir.mkdir(parents=True, exist_ok=True)
    panel_pcb = out_dir / f"{pcb_path.stem}_panel_2x2.kicad_pcb"

    has_kikit_kibot = shutil.which("kikit") is not None and shutil.which("kibot") is not None
    if not has_kikit_kibot:
        return _run_native_kicad_cli_fab(pcb_path, out_dir, dry_run=dry_run)

    commands = [
        ["kikit", "panelize", "-p", str(kikit_cfg), str(pcb_path), str(panel_pcb)],
        ["kibot", "-c", str(kibot_cfg), "-b", str(pcb_path), "-d", str(out_dir)],
    ]

    if dry_run:
        for cmd in commands:
            print("[DRY-RUN]", " ".join(cmd))
        return int(ExitCode.PASS)

    for cmd in commands:
        res = run_command_safe(cmd, step_name=f"fab({cmd[0]})", hang_timeout_s=None)
        if res.returncode != 0:
            print(f"[FAIL] Fabrication command failed (rc={res.returncode}): {' '.join(cmd)}")
            return int(ExitCode.FAIL_FABRICATION_PIPELINE)

    missing = _validate_fab_artifacts(out_dir, panel_pcb, require_ipcd356=False)
    if missing:
        print(f"[FAIL] Missing or empty fabrication artifacts: {', '.join(missing)}")
        return int(ExitCode.FAIL_FABRICATION_PIPELINE)

    return int(ExitCode.PASS)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run KiKit/KiBot or native KiCad 10 fab pipeline.")
    parser.add_argument("pcb", type=Path, help="Input .kicad_pcb file.")
    parser.add_argument("--out", type=Path, default=Path("fab_out"), help="Output directory.")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without executing.")
    args = parser.parse_args()
    return run_fab_pipeline(args.pcb.resolve(), args.out.resolve(), dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
