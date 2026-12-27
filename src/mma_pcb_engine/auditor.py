"""Strictly read-only external board auditor (`mma-pcb audit`) for Wave P0 gates."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.derating_engine import run_derating_gate
from mma_pcb_engine.dfx_yield_gate import run_dfx_yield_gate
from mma_pcb_engine.em_si_gate import run_em_si_gate
from mma_pcb_engine.emc_esd_gate import run_emc_esd_gate
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.hw_contract import export_hardware_pin_contract
from mma_pcb_engine.ipc2152 import TraceCheckResult, audit_ipc2152_pcb
from mma_pcb_engine.kicad_gate import GateReport, run_kicad_gate
from mma_pcb_engine.netlist_linter import lint_netlist, parse_kicad_pcb_to_netlist
from mma_pcb_engine.profile_loader import MissionProfile, load_profile, validate_stage
from mma_pcb_engine.spice_pvt_engine import run_spice_pvt_gate


@dataclass(frozen=True)
class AuditFinding:
    """Structured P0/P1/P2 audit finding with normative justification."""

    severity: str  # "P0", "P1", "P2"
    gate: str
    code: str
    message: str
    standard: str
    blocking: bool
    location: str = ""


@dataclass(frozen=True)
class AuditResult:
    """Complete read-only board audit result."""

    board_dir: str
    pcb_path: str | None
    sch_path: str | None
    profile_id: str
    stage: str
    verdict: str  # "GO" | "NO-GO"
    exit_code: ExitCode
    readiness_score: int
    findings: tuple[AuditFinding, ...]
    gate_g1: dict[str, Any]
    ipc2152_checks: tuple[dict[str, Any], ...]
    report_json_path: str
    report_md_path: str
    hw_contract_path: str


def _discover_board_files(board_dir: Path) -> tuple[Path | None, Path | None, Path | None]:
    pcbs = sorted(board_dir.glob("*.kicad_pcb"))
    schs = sorted(board_dir.glob("*.kicad_sch"))
    nets = sorted(board_dir.glob("*.net"))
    pcb = pcbs[0] if pcbs else None
    sch: Path | None = None
    net: Path | None = None
    if pcb is not None:
        matched_sch = pcb.with_suffix(".kicad_sch")
        if matched_sch.exists():
            sch = matched_sch
        matched_net = pcb.with_suffix(".net")
        if matched_net.exists():
            net = matched_net
    if sch is None and schs:
        sch = schs[0]
    if net is None and nets:
        net = nets[0]
    return pcb, sch, net


def audit_bom_supply_chain(
    board_dir: Path,
    profile: MissionProfile,
    *,
    blocking: bool,
) -> list[AuditFinding]:
    """Read-only scan of BOM (.csv/.json) and .kicad_sch for forbidden placeholders/missing MPN."""
    findings: list[AuditFinding] = []
    markers = [str(m).upper() for m in profile.bom.get("forbidden_markers", [])]
    severity = "P0" if blocking else "P1"

    bom_files = [
        p
        for p in sorted(board_dir.rglob("*"))
        if p.is_file()
        and p.suffix.lower() in (".csv", ".json")
        and "bom" in p.name.lower()
    ]
    sch_files = sorted(board_dir.glob("*.kicad_sch"))

    for bom_file in bom_files:
        text = bom_file.read_text(encoding="utf-8", errors="replace")
        upper = text.upper()
        for marker in markers:
            if marker in upper:
                findings.append(
                    AuditFinding(
                        severity=severity,
                        gate="G2_BOM_SUPPLY_CHAIN",
                        code="BOM_FORBIDDEN_MARKER",
                        message=f"Forbidden placeholder '{marker}' found in {bom_file.name}.",
                        standard="NPI BOM Freeze / Supply Chain Integrity",
                        blocking=blocking,
                    )
                )

        if bom_file.suffix.lower() == ".csv":
            with bom_file.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                reader = csv.DictReader(fh)
                if reader.fieldnames:
                    norm_fields = {f.strip().lower(): f for f in reader.fieldnames}
                    mpn_col = next(
                        (norm_fields[k] for k in ("mpn", "manufacturer part", "part number", "lcsc") if k in norm_fields),
                        None,
                    )
                    val_col = next((norm_fields[k] for k in ("value", "val") if k in norm_fields), None)
                    fp_col = next((norm_fields[k] for k in ("footprint", "package") if k in norm_fields), None)
                    for row_idx, row in enumerate(reader, start=2):
                        if (
                            profile.bom.get("require_mpn", True)
                            and mpn_col
                            and not str(row.get(mpn_col, "")).strip()
                        ):
                            findings.append(
                                AuditFinding(
                                    severity=severity,
                                    gate="G2_BOM_SUPPLY_CHAIN",
                                    code="BOM_MISSING_MPN",
                                    message=f"Missing MPN/LCSC at {bom_file.name}:line {row_idx}.",
                                    standard="NPI BOM Freeze / Supply Chain Integrity",
                                    blocking=blocking,
                                )
                            )
                        if (
                            profile.bom.get("require_value", True)
                            and val_col
                            and not str(row.get(val_col, "")).strip()
                        ):
                            findings.append(
                                AuditFinding(
                                    severity=severity,
                                    gate="G2_BOM_SUPPLY_CHAIN",
                                    code="BOM_MISSING_VALUE",
                                    message=f"Missing component Value at {bom_file.name}:line {row_idx}.",
                                    standard="NPI BOM Freeze / Supply Chain Integrity",
                                    blocking=blocking,
                                )
                            )
                        if (
                            profile.bom.get("require_footprint", True)
                            and fp_col
                            and not str(row.get(fp_col, "")).strip()
                        ):
                            findings.append(
                                AuditFinding(
                                    severity=severity,
                                    gate="G2_BOM_SUPPLY_CHAIN",
                                    code="BOM_MISSING_FOOTPRINT",
                                    message=f"Missing Footprint at {bom_file.name}:line {row_idx}.",
                                    standard="NPI BOM Freeze / Supply Chain Integrity",
                                    blocking=blocking,
                                )
                            )

    for sch_file in sch_files:
        text_upper = sch_file.read_text(encoding="utf-8", errors="replace").upper()
        for marker in markers:
            if marker in text_upper:
                findings.append(
                    AuditFinding(
                        severity=severity,
                        gate="G2_BOM_SUPPLY_CHAIN",
                        code="SCH_FORBIDDEN_MARKER",
                        message=f"Forbidden placeholder '{marker}' found in schematic {sch_file.name}.",
                        standard="NPI BOM Freeze / Supply Chain Integrity",
                        blocking=blocking,
                    )
                )

    return findings


def _render_markdown_report(result: AuditResult) -> str:
    lines = [
        f"# Board Audit Report — `{Path(result.board_dir).name}`",
        "",
        f"- **Profile:** `{result.profile_id}`",
        f"- **NPI Stage:** `{result.stage}`",
        f"- **Verdict:** **{result.verdict}** (Exit Code `{int(result.exit_code)}` — `{result.exit_code.name}`)",
        f"- **Readiness Score:** `{result.readiness_score}/100`",
        f"- **PCB:** `{result.pcb_path or 'MISSING'}`",
        f"- **Schematic:** `{result.sch_path or 'MISSING'}`",
        f"- **Hardware Contract:** `{result.hw_contract_path}`",
        "",
        "## Findings (P0 / P1 / P2)",
        "",
    ]
    if not result.findings:
        lines.append("No findings. All Wave P0 gates passed.")
    else:
        lines.append("| Severity | Gate | Blocking | Code | Location | Message | Normative Basis |")
        lines.append("| :---: | :--- | :---: | :--- | :--- | :--- | :--- |")
        for f in result.findings:
            blk = "YES" if f.blocking else "NO"
            loc = f.location or "-"
            lines.append(
                f"| **{f.severity}** | `{f.gate}` | {blk} | `{f.code}` | `{loc}` | {f.message} | {f.standard} |"
            )

    if result.ipc2152_checks:
        lines.extend(
            [
                "",
                "## IPC-2152 Power Trace Verification",
                "",
                "| Net | Layer | Current (A) | Copper (oz) | Actual (mm) | Min Safe (mm) | Est. ΔT (°C) | Max ΔT (°C) | Status |",
                "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for chk in result.ipc2152_checks:
            status = "PASS" if chk["passed"] else "FAIL"
            lines.append(
                f"| `{chk['net_name']}` | `{chk['layer']}` | {chk['current_a']} | "
                f"{chk['copper_oz']} | {chk['actual_width_mm']} | {chk['min_required_width_mm']} | "
                f"{chk['estimated_temp_rise_c']} | {chk['max_temp_rise_c']} | **{status}** |"
            )
    lines.append("")
    return "\n".join(lines)


def run_board_audit(
    board_dir: str | Path,
    *,
    profile_name: str = "agro_automotive_class3",
    stage: str = "evt",
    out_dir: str | Path | None = None,
    current_map_path: str | Path | None = None,
    current_map: dict[str, float] | None = None,
    op_spec_path: str | Path | None = None,
    op_spec: dict[str, Any] | None = None,
    kicad_cli: str | None = None,
) -> AuditResult:
    """Run strictly read-only Wave P0 audit on an existing KiCad board directory."""
    bdir = Path(board_dir).resolve()
    profile = load_profile(profile_name)
    stage_norm = validate_stage(stage)
    policy = profile.policy_for_stage(stage_norm)

    odir = Path(out_dir).resolve() if out_dir is not None else (Path.cwd() / "audit_out" / bdir.name)
    odir.mkdir(parents=True, exist_ok=True)
    evidence_dir = odir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    pcb_path, sch_path, net_path = _discover_board_files(bdir)
    findings: list[AuditFinding] = []
    exit_code = ExitCode.PASS

    # Gate G1: KiCad ERC/DRC/Parity
    g1_report: GateReport | None = None
    if pcb_path is None:
        exit_code = ExitCode.FAIL_DRC_OR_PARITY
        findings.append(
            AuditFinding(
                severity="P0",
                gate="G1_ERC_DRC_PARITY",
                code="PCB_MISSING",
                message=f"No .kicad_pcb file found in {bdir}.",
                standard="IPC-6012 / KiCad Parity",
                blocking=True,
            )
        )
        g1_dict: dict[str, Any] = {"passed": False, "summary": "No .kicad_pcb found"}
    else:
        g1_report = run_kicad_gate(
            pcb_path,
            sch_path=sch_path,
            net_path=net_path,
            kicad_cli=kicad_cli,
            stage=stage_norm,
            allow_warnings=policy.erc_drc_allow_warnings,
            allow_exclusions=policy.erc_drc_allow_exclusions,
            evidence_dir=evidence_dir,
        )
        g1_dict = asdict(g1_report)
        g1_dict["exit_code"] = int(g1_report.exit_code)
        if not g1_report.passed:
            exit_code = g1_report.exit_code
            findings.append(
                AuditFinding(
                    severity="P0",
                    gate="G1_ERC_DRC_PARITY",
                    code=g1_report.exit_code.name,
                    message=g1_report.summary,
                    standard="KiCad ERC/DRC --severity-all --refill-zones --schematic-parity",
                    blocking=True,
                )
            )

    # Gate G2: BOM / Supply Chain
    bom_findings = audit_bom_supply_chain(
        bdir,
        profile,
        blocking=policy.bom_block_placeholders,
    )
    findings.extend(bom_findings)
    if any(f.blocking for f in bom_findings) and exit_code == ExitCode.PASS:
        exit_code = ExitCode.FAIL_BOM_SUPPLY_CHAIN

    # Gate G3-MVP: IPC-2152 Power Trace Width vs Current
    merged_currents: dict[str, float] = {}
    if current_map_path is not None:
        raw_map = json.loads(Path(current_map_path).read_text(encoding="utf-8-sig"))
        for k, v in raw_map.items():
            merged_currents[str(k)] = float(v)
    if current_map:
        for k, v in current_map.items():
            merged_currents[str(k)] = float(v)

    ipc_results: list[TraceCheckResult] = []
    if pcb_path is not None and merged_currents:
        ipc_results = audit_ipc2152_pcb(
            pcb_path,
            merged_currents,
            max_temp_rise_c=float(profile.ipc2152["max_temp_rise_c"]),
            default_copper_oz=float(profile.ipc2152["default_copper_oz"]),
        )
        for chk in ipc_results:
            if not chk.passed:
                sev = "P0" if policy.ipc2152_block else "P1"
                findings.append(
                    AuditFinding(
                        severity=sev,
                        gate="G3_PHYSICS_IPC2152",
                        code="IPC2152_UNDER_WIDTH",
                        message=(
                            f"Net '{chk.net_name}' ({chk.layer}): {chk.current_a} A on "
                            f"{chk.actual_width_mm} mm ({chk.copper_oz} oz) -> est. ΔT="
                            f"{chk.estimated_temp_rise_c}°C > {chk.max_temp_rise_c}°C "
                            f"(min safe width: {chk.min_required_width_mm} mm)."
                        ),
                        standard="IPC-2152 Current-Carrying Capacity",
                        blocking=policy.ipc2152_block,
                    )
                )
                if policy.ipc2152_block and exit_code == ExitCode.PASS:
                    exit_code = ExitCode.FAIL_PHYSICS_IPC2152

    # Gate G4: Netlist Linter (Domain 15)
    if pcb_path is not None:
        netlist_model = parse_kicad_pcb_to_netlist(pcb_path)
        g4_findings = lint_netlist(netlist_model, profile, stage=stage_norm)
        for gf in g4_findings:
            findings.append(
                AuditFinding(
                    severity=gf.severity,
                    gate=gf.gate,
                    code=gf.code,
                    message=gf.message,
                    standard=gf.standard,
                    blocking=gf.blocking,
                    location=gf.location,
                )
            )
        if any(gf.blocking for gf in g4_findings) and exit_code == ExitCode.PASS:
            exit_code = ExitCode.FAIL_NETLIST_LINTER

    # Gate G5: DfX Manufacturing Yield & MLCC Stress (Domain 16)
    if pcb_path is not None:
        g5_findings = run_dfx_yield_gate(pcb_path, profile, stage=stage_norm)
        for df in g5_findings:
            findings.append(
                AuditFinding(
                    severity=df.severity,
                    gate=df.gate,
                    code=df.code,
                    message=df.message,
                    standard=df.standard,
                    blocking=df.blocking,
                    location=df.location,
                )
            )
        if any(df.blocking for df in g5_findings) and exit_code == ExitCode.PASS:
            exit_code = ExitCode.FAIL_DFX_YIELD_MECHANICAL

    # Gate G6: EMC, ESD Zero-Stub, Return Via Stitching & Isolation (Domains 4 & 17)
    if pcb_path is not None:
        g6_findings = run_emc_esd_gate(pcb_path, profile, stage=stage_norm)
        for ef in g6_findings:
            findings.append(
                AuditFinding(
                    severity=ef.severity,
                    gate=ef.gate,
                    code=ef.code,
                    message=ef.message,
                    standard=ef.standard,
                    blocking=ef.blocking,
                    location=ef.location,
                )
            )
        if any(ef.blocking for ef in g6_findings) and exit_code == ExitCode.PASS:
            exit_code = ExitCode.FAIL_EMC_ESD_ISOLATION

    # Gate G7: NASA EEE-INST-002 Derating & PVT Corners (Domains 3 & 18)
    merged_op_spec: dict[str, Any] = {}
    if op_spec_path is not None:
        merged_op_spec.update(json.loads(Path(op_spec_path).read_text(encoding="utf-8-sig")))
    if op_spec:
        merged_op_spec.update(op_spec)
    g7_findings = run_derating_gate(bdir, profile, stage=stage_norm, op_spec=merged_op_spec or None)
    for drf in g7_findings:
        findings.append(
            AuditFinding(
                severity=drf.severity,
                gate=drf.gate,
                code=drf.code,
                message=drf.message,
                standard=drf.standard,
                blocking=drf.blocking,
                location=drf.location,
            )
        )
    if any(drf.blocking for drf in g7_findings) and exit_code == ExitCode.PASS:
        exit_code = ExitCode.FAIL_DERATING_PVT

    # Gate G8: 8-Corner PVT & SPICE Verification
    g8_summary = run_spice_pvt_gate(profile, stage=stage_norm, op_spec=merged_op_spec or None)
    for pf in g8_summary.findings:
        findings.append(
            AuditFinding(
                severity=pf.severity,
                gate=pf.gate,
                code=pf.code,
                message=pf.message,
                standard=pf.standard,
                blocking=pf.blocking,
                location=pf.location,
            )
        )
    if any(pf.blocking for pf in g8_summary.findings) and exit_code == ExitCode.PASS:
        exit_code = ExitCode.FAIL_SPICE_PVT_CORNER

    # Gate G9: SI / Differential Impedance & EM Hook
    if pcb_path is not None:
        g9_summary = run_em_si_gate(pcb_path, profile, stage=stage_norm)
        for sf in g9_summary.findings:
            findings.append(
                AuditFinding(
                    severity=sf.severity,
                    gate=sf.gate,
                    code=sf.code,
                    message=sf.message,
                    standard=sf.standard,
                    blocking=sf.blocking,
                    location=sf.location,
                )
            )
        if any(sf.blocking for sf in g9_summary.findings) and exit_code == ExitCode.PASS:
            exit_code = ExitCode.FAIL_EM_SI_IMPEDANCE

    # Export Hardware-Firmware Pin Contract (read-only)
    hw_contract_path = odir / "hardware_pin_contract.json"
    export_hardware_pin_contract(
        bdir,
        hw_contract_path,
        pcb_path=pcb_path,
        sch_path=sch_path,
        net_path=net_path,
    )

    p0_count = sum(1 for f in findings if f.severity == "P0")
    p1_count = sum(1 for f in findings if f.severity == "P1")
    p2_count = sum(1 for f in findings if f.severity == "P2")
    readiness = max(0, 100 - (p0_count * 35) - (p1_count * 10) - (p2_count * 3))
    verdict = "GO" if exit_code == ExitCode.PASS else "NO-GO"

    report_json_path = odir / "audit_report.json"
    report_md_path = odir / "audit_report.md"

    result = AuditResult(
        board_dir=str(bdir),
        pcb_path=str(pcb_path) if pcb_path else None,
        sch_path=str(sch_path) if sch_path else None,
        profile_id=profile.profile_id,
        stage=stage_norm,
        verdict=verdict,
        exit_code=exit_code,
        readiness_score=readiness,
        findings=tuple(findings),
        gate_g1=g1_dict,
        ipc2152_checks=tuple(asdict(r) for r in ipc_results),
        report_json_path=str(report_json_path),
        report_md_path=str(report_md_path),
        hw_contract_path=str(hw_contract_path),
    )

    payload = asdict(result)
    payload["exit_code"] = int(result.exit_code)
    payload["exit_code_name"] = result.exit_code.name
    report_json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    report_md_path.write_text(_render_markdown_report(result), encoding="utf-8")
    return result
