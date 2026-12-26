"""Tests for mma-pcb CLI."""

from pathlib import Path

from mma_pcb_engine.cli import build_parser, main


def test_cli_parser_subcommands() -> None:
    parser = build_parser()
    args = parser.parse_args(["gate", "board.kicad_pcb"])
    assert args.command == "gate"
    assert args.pcb == Path("board.kicad_pcb")


def test_cli_fab_dry_run(tmp_path: Path) -> None:
    pcb = tmp_path / "demo.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20240108))\n", encoding="utf-8")
    rc = main(["fab", str(pcb), "--out", str(tmp_path / "out"), "--dry-run"])
    assert rc == 0
