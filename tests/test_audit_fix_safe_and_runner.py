"""End-to-end tests for --audit-only, --fix-safe (rollback + anti-loop), safe_runner, and G1-G10."""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

import pytest

from mma_pcb_engine.auditor import (
    ALL_GATE_NAMES,
    AuditFinding,
    AuditResult,
    run_board_audit,
)
from mma_pcb_engine.exit_codes import ExitCode
from mma_pcb_engine.fix_safe import compute_state_hash, run_fix_safe
from mma_pcb_engine.safe_runner import run_command_safe

DEMO_DIR = Path(__file__).resolve().parent.parent / "examples" / "demo_power_4l_2oz"


def _dir_hashes(folder: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(folder.iterdir()):
        if p.is_file():
            out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


@pytest.mark.skipif(
    shutil.which("kicad-cli") is None,
    reason="requer kicad-cli no PATH para G1 ERC/DRC (ausente no runner de CI)",
)
def test_demo_board_passes_all_g1_g10_and_is_strictly_read_only(tmp_path: Path) -> None:
    """Good demo board passes G1-G10 in --audit-only and zero files are mutated (SHA-256)."""
    before = _dir_hashes(DEMO_DIR)
    res = run_board_audit(DEMO_DIR, stage="evt", out_dir=tmp_path / "audit_out")
    after = _dir_hashes(DEMO_DIR)

    assert before == after, "--audit-only MUST NOT modify any board file"
    assert res.verdict == "GO"
    assert res.exit_code == ExitCode.PASS
    assert res.gate_statuses is not None
    for gate in ALL_GATE_NAMES:
        assert res.gate_statuses[gate] == "PASS", f"Gate {gate} was {res.gate_statuses[gate]}"
        assert int(res.gate_coverage[gate]["items_checked"]) > 0


def test_audit_determinism_bit_identical(tmp_path: Path) -> None:
    """Two consecutive runs produce identical verdict, statuses, findings, and state_hash."""
    r1 = run_board_audit(DEMO_DIR, stage="evt", out_dir=tmp_path / "run1")
    r2 = run_board_audit(DEMO_DIR, stage="evt", out_dir=tmp_path / "run2")

    assert r1.verdict == r2.verdict
    assert r1.gate_statuses == r2.gate_statuses
    assert r1.findings == r2.findings
    assert compute_state_hash(r1) == compute_state_hash(r2)


def test_fix_safe_automatic_rollback_on_gate_regression(tmp_path: Path) -> None:
    """When a candidate fix regresses another gate, --fix-safe rolls back atomically."""
    board_copy = tmp_path / "board"
    shutil.copytree(DEMO_DIR, board_copy)
    pcb_file = board_copy / "demo_power_4l_2oz.kicad_pcb"
    original_sha = hashlib.sha256(pcb_file.read_bytes()).hexdigest()

    call_count = 0

    def fake_audit(bdir: Path, **kwargs: object) -> AuditResult:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Initial state: G1 PASS, G6 FAIL (1 P0)
            f = AuditFinding("P0", "G6_EMC_ESD_ISOLATION", "EMC_TEST", "msg", "STD", True, "D1")
            return AuditResult(
                board_dir=str(bdir),
                pcb_path=str(pcb_file),
                sch_path=None,
                profile_id="agro_automotive_class3",
                stage="evt",
                verdict="NO-GO",
                exit_code=ExitCode.FAIL_EMC_ESD_ISOLATION,
                readiness_score=65,
                findings=(f,),
                gate_g1={},
                gate_coverage={},
                ipc2152_checks=(),
                report_json_path="",
                report_md_path="",
                hw_contract_path="",
                gate_statuses={"G1_ERC_DRC_PARITY": "PASS", "G6_EMC_ESD_ISOLATION": "FAIL"},
            )
        # After edit: G6 PASS, but G1 REGRESSED to FAIL!
        f = AuditFinding("P0", "G1_ERC_DRC_PARITY", "DRC_ERR", "regressed", "STD", True, "via")
        return AuditResult(
            board_dir=str(bdir),
            pcb_path=str(pcb_file),
            sch_path=None,
            profile_id="agro_automotive_class3",
            stage="evt",
            verdict="NO-GO",
            exit_code=ExitCode.FAIL_DRC_OR_PARITY,
            readiness_score=65,
            findings=(f,),
            gate_g1={},
            gate_coverage={},
            ipc2152_checks=(),
            report_json_path="",
            report_md_path="",
            hw_contract_path="",
            gate_statuses={"G1_ERC_DRC_PARITY": "FAIL", "G6_EMC_ESD_ISOLATION": "PASS"},
        )

    def bad_fix_handler(bdir: Path, _res: AuditResult) -> tuple[bool, str, str, str]:
        pcb_file.write_text(pcb_file.read_text(encoding="utf-8") + "\n;; mutated\n", encoding="utf-8")
        return True, "G6_EMC_ESD_ISOLATION", "EMC_TEST", "synthetic edit"

    res = run_fix_safe(
        board_copy,
        out_dir=tmp_path / "fix_out",
        fix_handlers=(("synthetic_bad_fix", bad_fix_handler),),
        audit_fn=fake_audit,
    )

    assert len(res.rolled_back) == 1
    assert "conflita com G1_ERC_DRC_PARITY" in res.rolled_back[0].conflict
    assert hashlib.sha256(pcb_file.read_bytes()).hexdigest() == original_sha


def test_fix_safe_circuit_breaker_detects_a_b_a_loop(tmp_path: Path) -> None:
    """Synthetic A -> B -> A state cycle is halted immediately with LOOP_DETECTED."""
    board_copy = tmp_path / "board"
    shutil.copytree(DEMO_DIR, board_copy)
    pcb_file = board_copy / "demo_power_4l_2oz.kicad_pcb"

    fa = AuditFinding("P0", "G5_DFX_YIELD_MECHANICAL", "ERR_A", "Error A", "STD", True, "C1")
    fb = AuditFinding("P0", "G6_EMC_ESD_ISOLATION", "ERR_B", "Error B", "STD", True, "D1")
    fc = AuditFinding("P1", "G6_EMC_ESD_ISOLATION", "WARN_C", "Warn C", "STD", False, "D1")

    # Sequence of audits: State A (2 P0) -> State B (1 P0, accepted!) -> State A (repeated -> LOOP_DETECTED!)
    states = [
        ((fa, fb), {"G5_DFX_YIELD_MECHANICAL": "FAIL", "G6_EMC_ESD_ISOLATION": "FAIL"}),
        ((fb, fc), {"G5_DFX_YIELD_MECHANICAL": "PASS", "G6_EMC_ESD_ISOLATION": "FAIL"}),
        ((fa, fb), {"G5_DFX_YIELD_MECHANICAL": "FAIL", "G6_EMC_ESD_ISOLATION": "FAIL"}),
    ]
    idx = 0

    def cycling_audit(bdir: Path, **kwargs: object) -> AuditResult:
        nonlocal idx
        f_tuple, g_st = states[min(idx, len(states) - 1)]
        idx += 1
        return AuditResult(
            board_dir=str(bdir),
            pcb_path=str(pcb_file),
            sch_path=None,
            profile_id="agro_automotive_class3",
            stage="evt",
            verdict="NO-GO",
            exit_code=ExitCode.FAIL_EMC_ESD_ISOLATION,
            readiness_score=30,
            findings=f_tuple,
            gate_g1={},
            gate_coverage={},
            ipc2152_checks=(),
            report_json_path="",
            report_md_path="",
            hw_contract_path="",
            gate_statuses=g_st,
        )

    def toggle_handler(bdir: Path, _res: AuditResult) -> tuple[bool, str, str, str]:
        return True, "G5_DFX_YIELD_MECHANICAL", "ERR_A", "toggle"

    res = run_fix_safe(
        board_copy,
        out_dir=tmp_path / "loop_out",
        fix_handlers=(("toggler", toggle_handler),),
        audit_fn=cycling_audit,
        max_iterations=5,
    )

    assert res.status == "LOOP_DETECTED"
    assert any("ciclo de estado repetido" in r.conflict for r in res.rolled_back)


def test_safe_runner_heartbeat_and_hang_detection() -> None:
    """Safe runner streams output, emits heartbeat, and cleanly kills a truly hung process."""
    beats: list[tuple[str, float, int]] = []

    res_ok = run_command_safe(
        [sys.executable, "-c", "import time; print('step1', flush=True); time.sleep(0.15); print('done', flush=True)"],
        step_name="test-heartbeat",
        heartbeat_interval_s=0.05,
        hang_timeout_s=5.0,
        on_heartbeat=lambda s, e, n: beats.append((s, e, n)),
    )
    assert res_ok.returncode == 0
    assert not res_ok.hung
    assert "done" in res_ok.stdout
    assert len(beats) >= 1

    res_hung = run_command_safe(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        step_name="test-hang",
        heartbeat_interval_s=1.0,
        hang_timeout_s=0.4,
    )
    assert res_hung.hung is True
    assert res_hung.returncode != 0


def test_mutant_sabotage_blocks_demo_board_g2_and_g3(tmp_path: Path) -> None:
    """Injecting real defects into demo board copies causes G2 (BOM) and G3 (IPC-2152) to FAIL P0."""
    # Mutant G2: placeholder in BOM
    b_g2 = tmp_path / "mut_g2"
    shutil.copytree(DEMO_DIR, b_g2)
    bom = b_g2 / "bom.csv"
    bom.write_text(bom.read_text(encoding="utf-8") + "R99,10k,R_0805,TBD,50,\n", encoding="utf-8")
    r_g2 = run_board_audit(b_g2, stage="evt", out_dir=tmp_path / "out_g2")
    assert r_g2.verdict == "NO-GO"
    assert r_g2.gate_statuses is not None
    assert r_g2.gate_statuses["G2_BOM_SUPPLY_CHAIN"] == "FAIL"

    # Mutant G3: 70 A on a 2.0 mm trace -> IPC-2152 P0 failure
    b_g3 = tmp_path / "mut_g3"
    shutil.copytree(DEMO_DIR, b_g3)
    cm = b_g3 / "current_map.json"
    cm.write_text('{"+24V_IN": 70.0, "LOAD_30A": 5.0}\n', encoding="utf-8")
    r_g3 = run_board_audit(b_g3, stage="evt", out_dir=tmp_path / "out_g3")
    assert r_g3.verdict == "NO-GO"
    assert r_g3.gate_statuses is not None
    assert r_g3.gate_statuses["G3_PHYSICS_IPC2152"] == "FAIL"
