"""Command-line interface for mma-kicad-power-engine (`mma-pcb`)."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from mma_pcb_engine import __version__
from mma_pcb_engine.auditor import run_board_audit
from mma_pcb_engine.em_si_gate import detect_em_binary
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.fix_safe import run_fix_safe
from mma_pcb_engine.hw_contract_codegen import generate_c_header_from_contract
from mma_pcb_engine.kicad_gate import find_kicad_cli, run_kicad_gate
from mma_pcb_engine.memory_telemetry import suggest_profile_from_memory
from mma_pcb_engine.profile_loader import (
    ProfileValidationError,
    list_available_profiles,
    load_profile,
)
from mma_pcb_engine.render_3d import export_step_and_renders
from mma_pcb_engine.spec_to_board import build_board_from_spec
from mma_pcb_engine.spice_pvt_engine import detect_spice_binary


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
    p_run.add_argument("--sch", type=Path, default=None, help="Path to .kicad_sch for ERC.")
    p_run.add_argument("--stage", type=str, default="evt", help="NPI stage: proto|evt|dvt|pvt.")

    p_gate = sub.add_parser("gate", help="Run fail-closed ERC/DRC/Parity binary gate.")
    p_gate.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_gate.add_argument("--sch", type=Path, default=None, help="Path to .kicad_sch for ERC.")
    p_gate.add_argument("--stage", type=str, default="evt", help="NPI stage: proto|evt|dvt|pvt.")

    p_audit = sub.add_parser(
        "audit",
        help="Run strictly read-only Wave P0 audit on an existing KiCad board directory.",
    )
    p_audit.add_argument("--board-dir", type=Path, required=True, help="Board directory (read-only).")
    p_audit.add_argument(
        "--profile",
        type=str,
        default="agro_automotive_class3",
        help="Mission profile name or YAML path.",
    )
    p_audit.add_argument(
        "--stage",
        type=str,
        default="evt",
        help="NPI stage: proto|evt|dvt|pvt.",
    )
    p_audit.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory for audit_report.json, audit_report.md, and hardware_pin_contract.json.",
    )
    p_audit.add_argument(
        "--current-map",
        type=Path,
        default=None,
        help="Optional JSON file mapping net names to declared current in Amperes.",
    )
    p_audit.add_argument(
        "--op-spec",
        type=Path,
        default=None,
        help="Optional JSON file with operating voltages, Tj dissipations, and ADC dividers.",
    )
    p_audit.add_argument(
        "--reference-bom",
        type=Path,
        action="append",
        default=None,
        help=(
            "Master/purchasing BOM CSV carrying component voltage ratings "
            "(e.g. '100nF/16V'). Repeatable. Lets Gate G7 resolve ratings when the "
            "board BOM only carries capacitance."
        ),
    )
    mode_grp = p_audit.add_mutually_exclusive_group()
    mode_grp.add_argument(
        "--audit-only",
        action="store_true",
        default=True,
        help="100%% read-only audit mode (default). Never modifies any board file.",
    )
    mode_grp.add_argument(
        "--fix-safe",
        action="store_true",
        default=False,
        help="Transactional fix mode with snapshot, post-edit audit, automatic rollback, and anti-loop circuit breaker.",
    )
    p_audit.add_argument(
        "--with-thermal",
        action="store_true",
        default=False,
        help="Run optional 2D finite-difference electrothermal & IR-drop report.",
    )
    p_audit.add_argument(
        "--with-pof",
        action="store_true",
        default=False,
        help="Run optional Physics of Failure (Engelmaier/IPC-9701 + ISO 16750-3) report.",
    )
    p_audit.add_argument(
        "--with-tier1",
        action="store_true",
        default=False,
        help="Shortcut enabling --with-thermal, --with-pof, and OpenEMS differential-pair check.",
    )

    p_render = sub.add_parser("render", help="Export .STEP + 3 high-res 1920x1080 PNG renders.")
    p_render.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_render.add_argument("--out", type=Path, default=Path("docs/assets"))
    p_render.add_argument("--prefix", type=str, default="demo")

    p_fab = sub.add_parser("fab", help="Run KiKit/KiBot manufacturing export pipeline.")
    p_fab.add_argument("pcb", type=Path, help="Path to .kicad_pcb file.")
    p_fab.add_argument("--out", type=Path, default=Path("fab_out"))
    p_fab.add_argument("--dry-run", action="store_true", help="Print planned fab commands only.")

    p_codegen = sub.add_parser(
        "codegen-c",
        help="Generate deterministic C/C++ header with SHA-256 parity guard from hardware_pin_contract.json.",
    )
    p_codegen.add_argument("--contract", type=Path, required=True, help="Path to hardware_pin_contract.json.")
    p_codegen.add_argument("--out", type=Path, required=True, help="Output path for board_pins_generated.h.")
    p_codegen.add_argument(
        "--target",
        type=str,
        default="generic",
        choices=("esp32", "stm32", "generic"),
        help="Target MCU family.",
    )

    p_spec = sub.add_parser(
        "build-from-spec",
        help="Generate a KiCad board (.net + .kicad_pcb) from declarative YAML spec and run G1-G9 audit.",
    )
    p_spec.add_argument("--spec", type=Path, required=True, help="Path to board_spec.yaml.")
    p_spec.add_argument("--out", type=Path, required=True, help="Output board directory.")
    p_spec.add_argument("--stage", type=str, default="evt", help="NPI stage: proto|evt|dvt|pvt.")

    sub.add_parser(
        "doctor",
        help="Check Python environment, pip dependencies, YAML profiles, and external EDA binaries.",
    )

    return parser


def run_doctor() -> tuple[dict[str, object], int]:
    """Inspect runtime dependencies, bundled profiles, and external binaries."""
    py_ok = sys.version_info >= (3, 10)
    try:
        pyyaml_ver = importlib.metadata.version("PyYAML")
        pyyaml_ok = True
    except importlib.metadata.PackageNotFoundError:
        pyyaml_ver = None
        pyyaml_ok = False

    profiles_status: dict[str, str] = {}
    for stem in list_available_profiles():
        try:
            load_profile(stem)
            profiles_status[stem] = "OK"
        except ProfileValidationError as exc:
            profiles_status[stem] = f"ERROR: {exc}"

    profiles_ok = bool(profiles_status) and all(v == "OK" for v in profiles_status.values())

    try:
        kicad_path = find_kicad_cli()
    except FileNotFoundError:
        kicad_path = None

    kikit_path = shutil.which("kikit")
    kibot_path = shutil.which("kibot")
    spice_backend, spice_path = detect_spice_binary()
    em_backend, em_path = detect_em_binary()

    report: dict[str, object] = {
        "engine_version": __version__,
        "python": {
            "version": sys.version.split()[0],
            "executable": sys.executable,
            "ok": py_ok,
        },
        "pip_dependencies_automatic": {
            "PyYAML": {"installed": pyyaml_ok, "version": pyyaml_ver},
        },
        "bundled_profiles": {
            "count": len(profiles_status),
            "ok": profiles_ok,
            "profiles": profiles_status,
        },
        "external_binaries": {
            "kicad-cli": {
                "found": kicad_path is not None,
                "path": kicad_path,
                "required_for": "gate, audit (G1 ERC/DRC, G10 IPC-D-356A), fab, render",
                "install_hint_windows": "winget install --id KiCad.KiCad",
                "install_hint_linux": "sudo apt-get install kicad",
            },
            "java": {
                "found": shutil.which("java") is not None,
                "path": shutil.which("java"),
                "required_for": "FreeRouting headless autorouter (optional)",
                "install_hint_windows": "winget install --id EclipseAdoptium.Temurin.21.JDK",
                "install_hint_linux": "sudo apt-get install openjdk-21-jre-headless",
            },
            "kikit": {
                "found": kikit_path is not None,
                "path": kikit_path,
                "required_for": "fab panelization (optional; native kicad-cli fallback active)",
                "install_hint_windows": "pip install kikit",
                "install_hint_linux": "pip install kikit",
            },
            "kibot": {
                "found": kibot_path is not None,
                "path": kibot_path,
                "required_for": "fab gerber/BOM automation (optional; native kicad-cli fallback active)",
                "install_hint_windows": "pip install kibot",
                "install_hint_linux": "pip install kibot",
            },
            "spice": {
                "found": spice_path is not None,
                "backend": spice_backend,
                "path": spice_path,
                "required_for": "G8 SPICE corner simulation (fallback: analytical_8corner)",
                "install_hint_windows": "winget install --id AnalogDevices.LTspice (or ngspice)",
                "install_hint_linux": "sudo apt-get install ngspice",
            },
            "openems_gerber2ems": {
                "found": em_path is not None,
                "backend": em_backend,
                "path": em_path,
                "required_for": "G9 3D EM simulation (fallback: analytical_ipc2141)",
                "install_hint_windows": "https://docs.openems.de/python/install.html",
                "install_hint_linux": "pip install gerber2ems && sudo apt-get install openems",
            },
        },
    }
    core_ok = py_ok and pyyaml_ok and profiles_ok
    report["status"] = "OK" if core_ok else "ERROR"
    return report, (int(ExitCode.PASS) if core_ok else 1)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "codegen-c":
        res = generate_c_header_from_contract(args.contract, args.out, target=args.target)
        print(
            json.dumps(
                {
                    "header_path": res.header_path,
                    "sha256_path": res.sha256_path,
                    "contract_sha256": res.contract_sha256,
                    "board_name": res.board_name,
                    "target": res.target,
                    "pin_count": res.pin_count,
                },
                indent=2,
            )
        )
        return int(ExitCode.PASS)

    if args.command == "build-from-spec":
        res = build_board_from_spec(args.spec, args.out, stage=args.stage)
        print(
            json.dumps(
                {
                    "board_name": res.board_name,
                    "out_dir": res.out_dir,
                    "pcb_path": res.pcb_path,
                    "net_path": res.net_path,
                    "audit_verdict": res.audit_verdict,
                    "exit_code": int(res.exit_code),
                    "trace_widths_mm": res.trace_widths_mm,
                },
                indent=2,
            )
        )
        return int(res.exit_code)

    if args.command == "doctor":
        report, code = run_doctor()
        print(json.dumps(report, indent=2))
        return code

    if args.command == "gate":
        report = run_kicad_gate(args.pcb, sch_path=args.sch, stage=args.stage)
        print(report.summary)
        return int(report.exit_code)

    if args.command == "audit":
        if getattr(args, "fix_safe", False):
            try:
                fix_res = run_fix_safe(
                    args.board_dir,
                    profile_name=args.profile,
                    stage=args.stage,
                    out_dir=args.out_dir,
                    current_map_path=args.current_map,
                    op_spec_path=args.op_spec,
                    reference_bom_paths=args.reference_bom,
                )
            except ProfileValidationError as exc:
                print(f"[FAIL] {exc}")
                return int(ExitCode.ERR_INVALID_PROFILE_OR_STAGE)

            print(
                json.dumps(
                    {
                        "mode": "fix-safe",
                        "status": fix_res.status,
                        "iterations": fix_res.iterations,
                        "initial_p0": fix_res.initial_p0,
                        "final_p0": fix_res.final_p0,
                        "auto_fixed_count": len(fix_res.auto_fixed),
                        "rolled_back_count": len(fix_res.rolled_back),
                        "manual_required_count": len(fix_res.manual_required),
                        "verdict": fix_res.final_audit.verdict,
                        "exit_code": int(fix_res.final_audit.exit_code),
                        "gate_statuses": fix_res.final_audit.gate_statuses,
                        "fix_safe_report_json": fix_res.report_json_path,
                        "fix_safe_report_md": fix_res.report_md_path,
                    },
                    indent=2,
                )
            )
            return int(fix_res.final_audit.exit_code)

        try:
            result = run_board_audit(
                args.board_dir,
                profile_name=args.profile,
                stage=args.stage,
                out_dir=args.out_dir,
                current_map_path=args.current_map,
                op_spec_path=args.op_spec,
                reference_bom_paths=args.reference_bom,
            )
        except ProfileValidationError as exc:
            print(f"[FAIL] {exc}")
            return int(ExitCode.ERR_INVALID_PROFILE_OR_STAGE)

        extra_reports: dict[str, object] = {}
        out_root = args.out_dir if args.out_dir is not None else (args.board_dir / "audit_out")
        if getattr(args, "with_thermal", False) or getattr(args, "with_tier1", False):
            from mma_pcb_engine.experimental_tier1 import generate_thermal_2d_report

            extra_reports["thermal_2d"] = generate_thermal_2d_report(
                args.board_dir, out_root, current_map_path=args.current_map
            )
        if getattr(args, "with_pof", False) or getattr(args, "with_tier1", False):
            from mma_pcb_engine.experimental_tier1 import generate_pof_report

            extra_reports["pof_reliability"] = generate_pof_report(args.board_dir, out_root)
        if getattr(args, "with_tier1", False):
            from dataclasses import asdict as _asdict

            from mma_pcb_engine.experimental_tier1 import run_experimental_em_diff

            extra_reports["em_diff_openems"] = _asdict(run_experimental_em_diff())

        summary_payload: dict[str, object] = {
            "mode": "audit-only",
            "verdict": result.verdict,
            "exit_code": int(result.exit_code),
            "exit_code_name": result.exit_code.name,
            "readiness_score": result.readiness_score,
            "findings_count": len(result.findings),
            "gate_statuses": result.gate_statuses,
            "report_json": result.report_json_path,
            "report_md": result.report_md_path,
            "hw_contract": result.hw_contract_path,
        }
        if extra_reports:
            summary_payload["tier1_reports"] = extra_reports
        print(json.dumps(summary_payload, indent=2))
        return int(result.exit_code)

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
        return int(ExitCode.PASS)

    if args.command == "run":
        profile = suggest_profile_from_memory(args.memory, copper_oz=args.copper_oz)
        report = run_kicad_gate(args.pcb, sch_path=args.sch, stage=args.stage)
        print(json.dumps({"profile": profile, "gate": report.summary}, indent=2))
        return int(report.exit_code)

    if args.command == "fab":
        from mma_pcb_engine.fab_pipeline import run_fab_pipeline

        return run_fab_pipeline(
            args.pcb.resolve(),
            args.out.resolve(),
            dry_run=args.dry_run,
        )

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
