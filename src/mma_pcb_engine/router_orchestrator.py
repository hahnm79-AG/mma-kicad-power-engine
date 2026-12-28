"""Multi-router headless orchestrator with Fail-Closed FreeRouting hardening.

Supports automatic detection and invocation of:
- ``tracemaker`` (Linux/WSL2 native KiCad 10 router with ``--keep-vias-off-pads``)
- ``fastroute`` (Rust FreeRouting port, 4-5x faster, no JVM)
- ``kicad_routing_tools`` (MIT Rust A* router with BGA/QFN fanout)
- ``freerouting`` (Hardened JVM fallback with ``--router.automatic_neckdown=false``
  and ``--router.copperToEdgeClearanceUm=500`` to prevent silent trace narrowing
  and edge-clearance violations).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RouterCapabilities:
    """Detected autorouter binaries on the current host."""

    tracemaker: str | None
    fastroute: str | None
    kicad_routing_tools: str | None
    java: str | None

    @property
    def preferred_router(self) -> str:
        if self.tracemaker:
            return "tracemaker"
        if self.fastroute:
            return "fastroute"
        if self.kicad_routing_tools:
            return "kicad_routing_tools"
        return "freerouting"


def detect_available_routers() -> RouterCapabilities:
    """Probe PATH for supported headless PCB autorouters."""
    return RouterCapabilities(
        tracemaker=shutil.which("tracemaker") or shutil.which("tracemaker-router"),
        fastroute=shutil.which("fastroute"),
        kicad_routing_tools=shutil.which("kicad-routing-tools") or shutil.which("route_pcb"),
        java=shutil.which("java"),
    )


def hardened_freerouting_args(
    *,
    disable_neckdown: bool = True,
    copper_to_edge_clearance_um: int = 500,
    ignore_net_classes: bool = False,
) -> tuple[str, ...]:
    """Return hardened CLI flags for FreeRouting 2.6.0+.

    Prevents silent trace narrowing below NetClass minimum (automatic_neckdown)
    and enforces board-edge clearance (Issue #558).
    """
    args: list[str] = ["--gui.enabled=false"]
    if disable_neckdown:
        args.append("--router.automatic_neckdown=false")
    if copper_to_edge_clearance_um > 0:
        args.append(f"--router.copperToEdgeClearanceUm={copper_to_edge_clearance_um}")
    if ignore_net_classes:
        args.append("--router.ignore_net_classes=true")
    return tuple(args)


def build_tracemaker_command(
    pcb_path: str | Path,
    *,
    output_path: str | Path | None = None,
    keep_vias_off_pads: bool = True,
    tracemaker_bin: str = "tracemaker",
) -> list[str]:
    """Build headless TraceMaker CLI command with Class-3 VIPPO protection."""
    cmd = [tracemaker_bin, str(pcb_path)]
    if output_path is not None:
        cmd.extend(["-o", str(output_path)])
    if keep_vias_off_pads:
        cmd.append("--keep-vias-off-pads")
    return cmd
