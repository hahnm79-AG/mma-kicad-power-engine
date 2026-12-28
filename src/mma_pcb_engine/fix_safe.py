"""Transactional `--fix-safe` engine with Snapshot, Automatic Rollback, and Anti-Loop Circuit Breaker.

Guarantees:
1. Never relaxes safety limits, never writes JSON bypasses/overrides, never masks P0.
2. Takes an atomic file snapshot before every candidate fix.
3. Re-runs strictly read-only `--audit-only` immediately after each fix.
4. Commits ONLY if P0 count strictly decreases (or P0==0 and P1 decreases) AND zero
   previously-PASS gates regress to FAIL.
5. Automatically rolls back on regression or conflict, recording `Gate X conflita com Gate Y`
   and marking the item as `MANUAL_ENGINEERING_REQUIRED`.
6. Tracks deterministic `state_hash` of the violation set across iterations; if any
   previous state repeats (`A -> B -> A`), halts immediately with `LOOP_DETECTED`
   while preserving the best valid state.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from mma_pcb_engine.auditor import AuditFinding, AuditResult, run_board_audit
from mma_pcb_engine.return_via_stitcher import stitch_return_vias

BOARD_SNAPSHOT_PATTERNS: tuple[str, ...] = (
    "*.kicad_pcb",
    "*.kicad_sch",
    "*.kicad_pro",
    "*.kicad_dru",
    "*.net",
    "*.csv",
    "*.json",
)


def compute_state_hash(result: AuditResult) -> str:
    """Compute a deterministic SHA-256 hash of the board's violation set."""
    canonical = sorted(
        (f.gate, f.severity, f.code, f.location, f.message)
        for f in result.findings
    )
    payload = json.dumps(canonical, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _count_severity(result: AuditResult, sev: str) -> int:
    return sum(1 for f in result.findings if f.severity == sev)


def _passed_gates(result: AuditResult) -> set[str]:
    statuses = result.gate_statuses or {}
    return {g for g, st in statuses.items() if st == "PASS"}


def _failed_gates(result: AuditResult) -> set[str]:
    statuses = result.gate_statuses or {}
    return {g for g, st in statuses.items() if st == "FAIL"}


class BoardSnapshot:
    """Atomic on-disk snapshot of board files for transactional rollback."""

    def __init__(self, board_dir: Path, backup_dir: Path) -> None:
        self.board_dir = board_dir
        self.backup_dir = backup_dir
        self.files: list[str] = []
        self._capture()

    def _capture(self) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        seen: set[Path] = set()
        for pat in BOARD_SNAPSHOT_PATTERNS:
            for p in sorted(self.board_dir.glob(pat)):
                if p.is_file() and p not in seen:
                    seen.add(p)
                    shutil.copy2(p, self.backup_dir / p.name)
                    self.files.append(p.name)

    def restore(self) -> None:
        for name in self.files:
            src = self.backup_dir / name
            dst = self.board_dir / name
            if src.exists():
                shutil.copy2(src, dst)


@dataclass(frozen=True)
class FixActionRecord:
    """Record of an automatic fix attempt (committed or rolled back)."""

    handler_name: str
    target_gate: str
    target_code: str
    location: str
    committed: bool
    reason: str
    conflict: str = ""


@dataclass(frozen=True)
class FixSafeResult:
    """Final outcome of a transactional `--fix-safe` run."""

    status: str  # "CLEAN" | "IMPROVED" | "LOOP_DETECTED" | "STAGNATED" | "MANUAL_REQUIRED"
    iterations: int
    initial_p0: int
    final_p0: int
    initial_hash: str
    final_hash: str
    auto_fixed: tuple[FixActionRecord, ...]
    rolled_back: tuple[FixActionRecord, ...]
    manual_required: tuple[AuditFinding, ...]
    final_audit: AuditResult
    report_json_path: str
    report_md_path: str


FixHandler = Callable[[Path, AuditResult], tuple[bool, str, str, str]]
"""Signature: (board_dir, audit_result) -> (applied, target_gate, target_code, detail)."""


def _default_return_via_handler(
    board_dir: Path, audit_result: AuditResult
) -> tuple[bool, str, str, str]:
    """Deterministically stitch GND return vias for G6 EMC_MISSING_RETURN_VIA findings."""
    missing = [f for f in audit_result.findings if f.code == "EMC_MISSING_RETURN_VIA"]
    if not missing or not audit_result.pcb_path:
        return False, "G6_EMC_ESD_ISOLATION", "EMC_MISSING_RETURN_VIA", "No missing return vias"
    pcb = Path(audit_result.pcb_path)
    stitch_res = stitch_return_vias(pcb, output_path=pcb)
    if stitch_res.stitched_count > 0:
        return (
            True,
            "G6_EMC_ESD_ISOLATION",
            "EMC_MISSING_RETURN_VIA",
            f"Inserted {stitch_res.stitched_count} GND return stitching via(s)",
        )
    return False, "G6_EMC_ESD_ISOLATION", "EMC_MISSING_RETURN_VIA", "No safe placement found"


def _render_fix_safe_markdown(res: FixSafeResult) -> str:
    lines = [
        "# M.M.A. KiCad Power Engine — Relatório `--fix-safe`",
        "",
        f"- **Status:** `{res.status}`",
        f"- **Iterações:** `{res.iterations}`",
        f"- **P0 Inicial → Final:** `{res.initial_p0}` → `{res.final_p0}`",
        f"- **State Hash Inicial:** `{res.initial_hash[:16]}`",
        f"- **State Hash Final:** `{res.final_hash[:16]}`",
        "",
        "## 1. Corrigido Automaticamente pelo Motor (Validado Pós-Edição)",
        "",
    ]
    if res.auto_fixed:
        lines.append("| Handler | Gate | Código | Detalhe |")
        lines.append("|---|---|---|---|")
        for rec in res.auto_fixed:
            lines.append(
                f"| `{rec.handler_name}` | `{rec.target_gate}` | `{rec.target_code}` | {rec.reason} |"
            )
    else:
        lines.append("_Nenhuma correção automática aplicada._")

    lines.extend(["", "## 2. Conflitos / Rollbacks Automáticos (Anti-Loop)", ""])
    if res.rolled_back:
        lines.append("| Handler | Gate | Conflito | Motivo |")
        lines.append("|---|---|---|---|")
        for rec in res.rolled_back:
            lines.append(
                f"| `{rec.handler_name}` | `{rec.target_gate}` | {rec.conflict} | {rec.reason} |"
            )
    else:
        lines.append("_Nenhum rollback necessário._")

    lines.extend(["", "## 3. Exige Decisão Humana no Esquemático / Layout", ""])
    if res.manual_required:
        lines.append("| Severidade | Gate | Local | Mensagem | Ação Corretiva |")
        lines.append("|---|---|---|---|---|")
        for f in res.manual_required:
            lines.append(
                f"| `{f.severity}` | `{f.gate}` | `{f.location}` | {f.message} | {f.acao_corretiva or 'Revisar no KiCad'} |"
            )
    else:
        lines.append("_Nenhum item pendente de ação manual._")

    return "\n".join(lines) + "\n"


def run_fix_safe(
    board_dir: str | Path,
    *,
    profile_name: str = "agro_automotive_class3",
    stage: str = "evt",
    out_dir: str | Path | None = None,
    current_map_path: str | Path | None = None,
    op_spec_path: str | Path | None = None,
    reference_bom_paths: Sequence[str | Path] | None = None,
    max_iterations: int = 8,
    fix_handlers: Sequence[tuple[str, FixHandler]] | None = None,
    audit_fn: Callable[..., AuditResult] = run_board_audit,
) -> FixSafeResult:
    """Execute transactional `--fix-safe` with snapshot, rollback, and `state_hash` circuit breaker."""
    bdir = Path(board_dir).resolve()
    odir = Path(out_dir).resolve() if out_dir is not None else bdir / "audit_out"
    odir.mkdir(parents=True, exist_ok=True)

    handlers: Sequence[tuple[str, FixHandler]] = (
        fix_handlers
        if fix_handlers is not None
        else (("return_via_stitcher", _default_return_via_handler),)
    )

    def _run_audit() -> AuditResult:
        return audit_fn(
            bdir,
            profile_name=profile_name,
            stage=stage,
            out_dir=odir,
            current_map_path=current_map_path,
            op_spec_path=op_spec_path,
            reference_bom_paths=reference_bom_paths,
        )

    current_audit = _run_audit()
    initial_p0 = _count_severity(current_audit, "P0")
    initial_hash = compute_state_hash(current_audit)
    seen_hashes: set[str] = {initial_hash}

    auto_fixed: list[FixActionRecord] = []
    rolled_back: list[FixActionRecord] = []
    status = "CLEAN" if initial_p0 == 0 and not current_audit.findings else "MANUAL_REQUIRED"
    iterations = 0

    with tempfile.TemporaryDirectory(prefix="mma_fix_safe_snap_") as snap_root:
        for it in range(1, max_iterations + 1):
            if _count_severity(current_audit, "P0") == 0 and not any(
                f.code == "EMC_MISSING_RETURN_VIA" for f in current_audit.findings
            ):
                status = "CLEAN" if not current_audit.findings else "IMPROVED"
                break

            iterations = it
            made_progress = False
            loop_detected = False

            for h_name, handler in handlers:
                snap = BoardSnapshot(bdir, Path(snap_root) / f"it{it}_{h_name}")
                prev_p0 = _count_severity(current_audit, "P0")
                prev_p1 = _count_severity(current_audit, "P1")
                prev_passed = _passed_gates(current_audit)

                applied, target_gate, target_code, detail = handler(bdir, current_audit)
                if not applied:
                    continue

                new_audit = _run_audit()
                new_hash = compute_state_hash(new_audit)
                new_p0 = _count_severity(new_audit, "P0")
                new_p1 = _count_severity(new_audit, "P1")
                new_failed = _failed_gates(new_audit)
                regressed_gates = sorted(prev_passed & new_failed)

                if new_hash in seen_hashes:
                    snap.restore()
                    conflict_desc = (
                        f"{target_gate} gerou ciclo de estado repetido ({new_hash[:12]})"
                    )
                    rolled_back.append(
                        FixActionRecord(
                            handler_name=h_name,
                            target_gate=target_gate,
                            target_code=target_code,
                            location="",
                            committed=False,
                            reason="Estado repetido detectado (A -> B -> A); rollback automático executado.",
                            conflict=conflict_desc,
                        )
                    )
                    loop_detected = True
                    status = "LOOP_DETECTED"
                    break

                improved = (new_p0 < prev_p0) or (new_p0 == prev_p0 and new_p1 < prev_p1)
                if regressed_gates or not improved:
                    snap.restore()
                    conflict_desc = (
                        f"{target_gate} conflita com {', '.join(regressed_gates)}"
                        if regressed_gates
                        else f"{target_gate} sem redução líquida de P0/P1 ({prev_p0}/{prev_p1} -> {new_p0}/{new_p1})"
                    )
                    rolled_back.append(
                        FixActionRecord(
                            handler_name=h_name,
                            target_gate=target_gate,
                            target_code=target_code,
                            location="",
                            committed=False,
                            reason=f"MANUAL_ENGINEERING_REQUIRED: rollback após tentativa '{detail}'.",
                            conflict=conflict_desc,
                        )
                    )
                    continue

                # Commit valid improvement
                seen_hashes.add(new_hash)
                current_audit = new_audit
                made_progress = True
                auto_fixed.append(
                    FixActionRecord(
                        handler_name=h_name,
                        target_gate=target_gate,
                        target_code=target_code,
                        location="",
                        committed=True,
                        reason=detail,
                    )
                )

            if loop_detected:
                break
            if not made_progress:
                status = "IMPROVED" if auto_fixed else "STAGNATED"
                break

    final_p0 = _count_severity(current_audit, "P0")
    final_hash = compute_state_hash(current_audit)
    report_json_path = odir / "fix_safe_report.json"
    report_md_path = odir / "fix_safe_report.md"

    res = FixSafeResult(
        status=status,
        iterations=iterations,
        initial_p0=initial_p0,
        final_p0=final_p0,
        initial_hash=initial_hash,
        final_hash=final_hash,
        auto_fixed=tuple(auto_fixed),
        rolled_back=tuple(rolled_back),
        manual_required=current_audit.findings,
        final_audit=current_audit,
        report_json_path=str(report_json_path),
        report_md_path=str(report_md_path),
    )

    payload: dict[str, Any] = {
        "status": res.status,
        "iterations": res.iterations,
        "initial_p0": res.initial_p0,
        "final_p0": res.final_p0,
        "initial_hash": res.initial_hash,
        "final_hash": res.final_hash,
        "auto_fixed": [asdict(r) for r in res.auto_fixed],
        "rolled_back": [asdict(r) for r in res.rolled_back],
        "manual_required": [asdict(f) for f in res.manual_required],
        "final_verdict": res.final_audit.verdict,
        "final_exit_code": int(res.final_audit.exit_code),
    }
    report_json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    report_md_path.write_text(_render_fix_safe_markdown(res), encoding="utf-8")
    return res
