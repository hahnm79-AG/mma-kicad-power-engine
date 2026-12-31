"""Strictly read-only external board auditor (`mma-pcb audit`) for Wave P0 gates."""

from __future__ import annotations

import csv
import json
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.cam_lvs_gate import check_copper_zones_filled, run_cam_lvs_gate
from mma_pcb_engine.derating_engine import run_derating_gate
from mma_pcb_engine.dfx_yield_gate import run_dfx_yield_gate
from mma_pcb_engine.em_si_gate import run_em_si_gate
from mma_pcb_engine.emc_esd_gate import run_emc_esd_gate
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.hw_contract import export_hardware_pin_contract
from mma_pcb_engine.ipc2152 import (
    TraceCheckResult,
    audit_ipc2152_pcb,
    extract_pcb_net_min_widths_mm,
)
from mma_pcb_engine.kicad_gate import GateReport, find_kicad_cli, run_kicad_gate
from mma_pcb_engine.netlist_linter import (
    infer_net_voltage_v,
    lint_netlist,
    parse_kicad_pcb_to_netlist,
)
from mma_pcb_engine.profile_loader import MissionProfile, load_profile, validate_stage
from mma_pcb_engine.safe_runner import run_command_safe
from mma_pcb_engine.spice_pvt_engine import run_spice_pvt_gate

ALL_GATE_NAMES: tuple[str, ...] = (
    "G1_ERC_DRC_PARITY",
    "G2_BOM_SUPPLY_CHAIN",
    "G3_PHYSICS_IPC2152",
    "G4_NETLIST_LINTER",
    "G5_DFX_YIELD_MECHANICAL",
    "G6_EMC_ESD_ISOLATION",
    "G7_DERATING_PVT",
    "G8_SPICE_PVT",
    "G9_EM_SI_IMPEDANCE",
    "G10_CAM_LVS",
)

_MANDATORY_COVERAGE_GATES: tuple[str, ...] = (
    "G3_PHYSICS_IPC2152",
    "G4_NETLIST_LINTER",
    "G5_DFX_YIELD_MECHANICAL",
    "G7_DERATING_PVT",
)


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
    valor_medido: str = ""
    limite_norma: str = ""
    fonte_norma: str = ""
    acao_corretiva: str = ""

    def __post_init__(self) -> None:
        if not self.fonte_norma and self.standard:
            object.__setattr__(self, "fonte_norma", self.standard)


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
    gate_coverage: dict[str, dict[str, Any]]
    ipc2152_checks: tuple[dict[str, Any], ...]
    report_json_path: str
    report_md_path: str
    hw_contract_path: str
    gate_statuses: dict[str, str] | None = None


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
        "## Gate Coverage (Anti-Silent-Zero)",
        "",
        "A gate with `items_checked = 0` has proved nothing. Zero violations is only",
        "evidence of compliance when the item count below is greater than zero.",
        "",
        "| Gate | items_checked | Coverage Details |",
        "| :--- | ---: | :--- |",
    ]
    for gate_name in sorted(result.gate_coverage):
        cov = result.gate_coverage[gate_name]
        n = int(cov.get("items_checked", 0) or 0)
        details = cov.get("coverage_details", {})
        detail_txt = ", ".join(f"{k}={v}" for k, v in details.items()) or "-"
        flag = "" if n > 0 else " **BLIND SPOT**"
        lines.append(f"| `{gate_name}` | {n}{flag} | {detail_txt} |")
    lines += [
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
    reference_bom_paths: list[str | Path] | tuple[str | Path, ...] | None = None,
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
    coverage: dict[str, dict[str, Any]] = {}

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

    _g1_checks_ran = 0
    if pcb_path is not None:
        _g1_checks_ran = 1  # DRC executed
        if sch_path is not None or net_path is not None:
            _g1_checks_ran += 1  # ERC or LVS parity executed
    coverage["G1_ERC_DRC_PARITY"] = {
        "items_checked": _g1_checks_ran,
        "coverage_details": {
            "pcb_present": pcb_path is not None,
            "schematic_present": sch_path is not None,
            "netlist_present": net_path is not None,
            "lvs_mode": g1_dict.get("lvs_mode"),
            "ran": pcb_path is not None,
        },
    }

    # Gate G2: BOM / Supply Chain
    bom_findings = audit_bom_supply_chain(
        bdir,
        profile,
        blocking=policy.bom_block_placeholders,
    )
    findings.extend(bom_findings)
    _bom_files_scanned = [
        q
        for q in sorted(bdir.rglob("*"))
        if q.is_file() and q.suffix.lower() in (".csv", ".json") and "bom" in q.name.lower()
    ]
    coverage["G2_BOM_SUPPLY_CHAIN"] = {
        "items_checked": len(_bom_files_scanned) + len(sorted(bdir.glob("*.kicad_sch"))),
        "coverage_details": {
            "bom_files": [q.name for q in _bom_files_scanned],
            "schematics": [q.name for q in sorted(bdir.glob("*.kicad_sch"))],
        },
    }
    if any(f.blocking for f in bom_findings) and exit_code == ExitCode.PASS:
        exit_code = ExitCode.FAIL_BOM_SUPPLY_CHAIN

    # Gate G3-MVP: IPC-2152 Power Trace Width vs Current
    merged_currents: dict[str, float] = {}
    effective_current_map_path = current_map_path
    if effective_current_map_path is None:
        auto_cm = bdir / "current_map.json"
        if auto_cm.exists():
            effective_current_map_path = auto_cm
    if effective_current_map_path is not None:
        raw_map = json.loads(Path(effective_current_map_path).read_text(encoding="utf-8-sig"))
        for k, v in raw_map.items():
            merged_currents[str(k)] = float(v)
    if current_map:
        for k, v in current_map.items():
            merged_currents[str(k)] = float(v)

    ipc_results: list[TraceCheckResult] = []
    _routed_nets: dict[str, tuple[float, str]] = {}
    if pcb_path is not None:
        _routed_nets = extract_pcb_net_min_widths_mm(pcb_path)
    if pcb_path is not None and merged_currents:
        ipc_results = audit_ipc2152_pcb(
            pcb_path,
            merged_currents,
            max_temp_rise_c=float(profile.ipc2152["max_temp_rise_c"]),
            default_copper_oz=float(profile.ipc2152["default_copper_oz"]),
        )
        for chk in ipc_results:
            if not chk.passed:
                # A plane-fed net spreads current through its pour: the narrowest routed
                # stub is a branch tap, not the ampacity bottleneck. Report it for manual
                # neck review instead of asserting a thermal failure that is not real.
                if chk.plane_fed:
                    findings.append(
                        AuditFinding(
                            severity="P1",
                            gate="G3_PHYSICS_IPC2152",
                            code="IPC2152_PLANE_NECK_REVIEW",
                            message=(
                                f"Plane-fed net '{chk.net_name}' ({chk.layer}) carries "
                                f"{chk.current_a} A and has a routed stub as narrow as "
                                f"{chk.actual_width_mm} mm (trace-only ampacity would need "
                                f"{chk.min_required_width_mm} mm). Verify the pour neck and "
                                f"via count feeding this net."
                            ),
                            standard="IPC-2152 Current-Carrying Capacity (plane-fed review)",
                            blocking=False,
                            location=chk.net_name,
                        )
                    )
                    continue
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

    _map_upper = {str(k).upper() for k in merged_currents}
    _routed_upper = {k.upper() for k in _routed_nets}
    coverage["G3_PHYSICS_IPC2152"] = {
        "items_checked": len(ipc_results),
        "coverage_details": {
            "routed_nets_in_pcb": len(_routed_nets),
            "nets_declared_in_current_map": len(merged_currents),
            "nets_matched": len(_map_upper & _routed_upper),
            "nets_in_map_not_routed": sorted(_map_upper - _routed_upper)[:20],
            "current_map_supplied": bool(merged_currents),
        },
    }

    # Pre-load op_spec (auto-discovered or CLI-supplied) so G4, G7, G8 share it
    merged_op_spec: dict[str, Any] = {}
    effective_op_spec_path = op_spec_path
    if effective_op_spec_path is None:
        auto_op = bdir / "op_spec.json"
        if auto_op.exists():
            effective_op_spec_path = auto_op
    if effective_op_spec_path is not None:
        merged_op_spec.update(
            json.loads(Path(effective_op_spec_path).read_text(encoding="utf-8-sig"))
        )
    if op_spec:
        merged_op_spec.update(op_spec)

    # Gate G4: Netlist Linter (Domain 15)
    if pcb_path is not None:
        netlist_model = parse_kicad_pcb_to_netlist(pcb_path)
        g4_findings = lint_netlist(
            netlist_model, profile, stage=stage_norm, op_spec=merged_op_spec or None
        )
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
        coverage["G4_NETLIST_LINTER"] = {
            "items_checked": len(netlist_model.nets) + len(netlist_model.components),
            "coverage_details": {
                "nets_parsed": len(netlist_model.nets),
                "components_parsed": len(netlist_model.components),
                "pin_connections": sum(len(v) for v in netlist_model.nets.values()),
            },
        }
        if any(gf.blocking for gf in g4_findings) and exit_code == ExitCode.PASS:
            exit_code = ExitCode.FAIL_NETLIST_LINTER

    # Gate G5: DfX Manufacturing Yield & MLCC Stress (Domain 16)
    if pcb_path is not None:
        g5_cov: dict[str, Any] = {}
        g5_findings = run_dfx_yield_gate(pcb_path, profile, stage=stage_norm, coverage=g5_cov)
        coverage["G5_DFX_YIELD_MECHANICAL"] = g5_cov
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
        g6_cov: dict[str, Any] = {}
        g6_findings = run_emc_esd_gate(pcb_path, profile, stage=stage_norm, coverage=g6_cov)
        coverage["G6_EMC_ESD_ISOLATION"] = g6_cov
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
    g7_cov: dict[str, Any] = {}
    _pcb_components: dict[str, tuple[str, str]] = {}
    _rail_voltage: dict[str, float] = {}
    if pcb_path is not None:
        _model = parse_kicad_pcb_to_netlist(pcb_path)
        _pcb_components = {
            ref: (c.value, c.footprint) for ref, c in _model.components.items()
        }
        # Resolve each part's true operating rail from the nets it actually touches,
        # so a 16 V cap on 3V3 is not derated against the 12 V bus.
        for net_name, pins in _model.nets.items():
            v = infer_net_voltage_v(net_name)
            if v is None:
                continue
            for pin in pins:
                if v > _rail_voltage.get(pin.ref, 0.0):
                    _rail_voltage[pin.ref] = v
    g7_findings = run_derating_gate(
        bdir,
        profile,
        stage=stage_norm,
        op_spec=merged_op_spec or None,
        reference_bom_paths=[Path(q) for q in (reference_bom_paths or [])],
        pcb_components=_pcb_components,
        component_rail_voltage=_rail_voltage,
        coverage=g7_cov,
    )
    coverage["G7_DERATING_PVT"] = g7_cov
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
    # Restrict the power-switch thermal check to parts on this board and feed it the
    # real per-net currents, so a shared op_spec cannot forge a thermal overload on a
    # part the board does not carry, nor on a hardcoded worst-case current.
    _g8_present: dict[str, str] = {
        ref: val for ref, (val, _fp) in _pcb_components.items()
    }
    g8_summary = run_spice_pvt_gate(
        profile,
        stage=stage_norm,
        op_spec=merged_op_spec or None,
        present_components=_g8_present or None,
        current_map=merged_currents or None,
    )
    coverage["G8_SPICE_PVT"] = {
        "items_checked": int(g8_summary.corners_evaluated),
        "coverage_details": {
            "solver_backend": g8_summary.solver_backend,
            "spice_binary": g8_summary.spice_binary,
            "corners_evaluated": int(g8_summary.corners_evaluated),
            "op_spec_supplied": bool(merged_op_spec),
            "adc_dividers_in_spec": len((merged_op_spec or {}).get("adc_dividers", [])),
            "mosfets_in_spec": len((merged_op_spec or {}).get("mosfets", [])),
        },
    }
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
        coverage["G9_EM_SI_IMPEDANCE"] = {
            "items_checked": int(g9_summary.pairs_checked),
            "coverage_details": {
                "em_solver_backend": g9_summary.em_solver_backend,
                "em_binary": g9_summary.em_binary,
                "diff_pairs_checked": int(g9_summary.pairs_checked),
            },
        }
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

    # Gate G10: Independent CAM LVS (IPC-D-356A) & Zone-Fill Guard (read-only temp export)
    g10_items = 0
    g10_details: dict[str, Any] = {
        "zone_fill_checked": False,
        "ipcd356_exported": False,
        "ipcd356_nets_parsed": 0,
        "ipcd356_pins_parsed": 0,
        "schematic_nets_parsed": 0,
    }
    if pcb_path is not None:
        zone_findings = check_copper_zones_filled(pcb_path)
        g10_details["zone_fill_checked"] = True
        g10_items += 1
        for zf in zone_findings:
            findings.append(
                AuditFinding(
                    severity=zf.severity,
                    gate="G10_CAM_LVS",
                    code=zf.code,
                    message=zf.message,
                    standard=zf.standard,
                    blocking=zf.blocking,
                    location=zf.location,
                    acao_corretiva="Pressionar B / Refill All Zones no KiCad (ou kicad-cli --refill-zones).",
                )
            )
            if zf.blocking and exit_code == ExitCode.PASS:
                exit_code = ExitCode.FAIL_DRC_OR_PARITY

        if net_path is not None and net_path.exists():
            try:
                cli_bin = find_kicad_cli()
                with tempfile.TemporaryDirectory(prefix="mma_g10_ipcd356_") as td_g10:
                    d356_path = Path(td_g10) / f"{pcb_path.stem}.d356"
                    exp_res = run_command_safe(
                        [
                            cli_bin,
                            "pcb",
                            "export",
                            "ipcd356",
                            "--output",
                            str(d356_path),
                            str(pcb_path),
                        ],
                        step_name=f"kicad-cli export ipcd356 ({pcb_path.name})",
                        hang_timeout_s=None,
                        watch_paths=(d356_path,),
                    )
                    if exp_res.returncode == 0 and d356_path.exists():
                        g10_details["ipcd356_exported"] = True
                        from mma_pcb_engine.lvs_checker import parse_kicad_netlist

                        _sch_model = parse_kicad_netlist(net_path)
                        _sch_nets: dict[str, set[tuple[str, str]]] = {}
                        for (ref, pin), nname in _sch_model.pin_to_net.items():
                            _sch_nets.setdefault(nname, set()).add((ref, pin))
                        g10_rep = run_cam_lvs_gate(d356_path, _sch_nets)
                        g10_details["ipcd356_nets_parsed"] = g10_rep.ipcd356_nets_parsed
                        g10_details["ipcd356_pins_parsed"] = g10_rep.ipcd356_pins_parsed
                        g10_details["schematic_nets_parsed"] = g10_rep.schematic_nets_parsed
                        g10_items += g10_rep.ipcd356_pins_parsed
                        for cf in g10_rep.findings:
                            if cf.code == "CAM_UNFILLED_COPPER_ZONE":
                                continue
                            findings.append(
                                AuditFinding(
                                    severity=cf.severity,
                                    gate="G10_CAM_LVS",
                                    code=cf.code,
                                    message=cf.message,
                                    standard=cf.standard,
                                    blocking=cf.blocking,
                                    location=cf.location,
                                    acao_corretiva="Sync schematic/netlist with PCB footprints and re-export IPC-D-356A.",
                                )
                            )
                            if cf.blocking and exit_code == ExitCode.PASS:
                                exit_code = ExitCode.FAIL_DRC_OR_PARITY
            except FileNotFoundError:
                pass
    coverage["G10_CAM_LVS"] = {
        "items_checked": g10_items,
        "coverage_details": g10_details,
    }

    # Fail-closed guard against silent zeros: a gate that reports no violations while
    # having inspected nothing is a blind spot, never a pass. Only raised when the board
    # actually holds something to inspect.
    _board_has_content = bool(_pcb_components) or bool(_routed_nets)
    if _board_has_content:
        for gate_name in _MANDATORY_COVERAGE_GATES:
            cov = coverage.get(gate_name) or {}
            if int(cov.get("items_checked", 0) or 0) > 0:
                continue
            findings.append(
                AuditFinding(
                    severity="P0",
                    gate=gate_name,
                    code="AUDIT_BLIND_SPOT",
                    message=(
                        f"Gate {gate_name} inspected 0 items on a board holding "
                        f"{len(_pcb_components)} components and {len(_routed_nets)} routed nets. "
                        "A zero-violation result from this gate is NOT evidence of compliance — "
                        "it is a parser or input-coverage failure and blocks release."
                    ),
                    standard="Anti-Silent-Zero Policy / fail-closed audit integrity",
                    blocking=True,
                    location="audit_coverage",
                )
            )
        if any(
            f.code == "AUDIT_BLIND_SPOT" for f in findings
        ) and exit_code == ExitCode.PASS:
            exit_code = ExitCode.FAIL_DRC_OR_PARITY

    # Export Hardware-Firmware Pin Contract (read-only)
    hw_contract_path = odir / "hardware_pin_contract.json"
    export_hardware_pin_contract(
        bdir,
        hw_contract_path,
        pcb_path=pcb_path,
        sch_path=sch_path,
        net_path=net_path,
    )

    # Compute explicit per-gate status (PASS / FAIL / UNEVALUABLE) with Anti-Silent-Zero
    # Global invariant: ANY P0 or blocking finding in a gate MUST force status == "FAIL".
    gate_statuses: dict[str, str] = {}
    for gname in ALL_GATE_NAMES:
        g_prefix = gname.split("_", 1)[0] + "_"
        g_findings = [
            f for f in findings if f.gate == gname or f.gate.startswith(g_prefix)
        ]
        g_has_p0_or_blocking = any(
            f.blocking or f.severity == "P0" for f in g_findings
        )
        cov = coverage.get(gname) or {}
        g_items = int(cov.get("items_checked", 0) or 0)
        if g_has_p0_or_blocking:
            gate_statuses[gname] = "FAIL"
        elif g_items <= 0:
            gate_statuses[gname] = "UNEVALUABLE"
        else:
            gate_statuses[gname] = "PASS"

    # Sort findings deterministically for bit-identical repeatability
    findings.sort(key=lambda f: (f.gate, f.severity, f.code, f.location, f.message))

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
        gate_coverage=coverage,
        ipc2152_checks=tuple(asdict(r) for r in ipc_results),
        report_json_path=str(report_json_path),
        report_md_path=str(report_md_path),
        hw_contract_path=str(hw_contract_path),
        gate_statuses=gate_statuses,
    )

    payload = asdict(result)
    payload["exit_code"] = int(result.exit_code)
    payload["exit_code_name"] = result.exit_code.name
    report_json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    report_md_path.write_text(_render_markdown_report(result), encoding="utf-8")
    return result
