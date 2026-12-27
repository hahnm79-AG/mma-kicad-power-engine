"""Deterministic fail-closed exit codes for mma-kicad-power-engine."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Deterministic process exit codes for CI/CD and NPI release gates."""

    PASS = 0
    ERR_ENV_OR_TOOL_MISSING = 10
    ERR_INVALID_PROFILE_OR_STAGE = 11
    FAIL_ERC_OR_MISSING_SCH = 20
    FAIL_DRC_OR_PARITY = 21
    FAIL_BOM_SUPPLY_CHAIN = 22
    FAIL_PHYSICS_IPC2152 = 23
    FAIL_FABRICATION_PIPELINE = 24
    FAIL_NETLIST_LINTER = 25
    FAIL_DFX_YIELD_MECHANICAL = 26
    FAIL_EMC_ESD_ISOLATION = 27
    FAIL_DERATING_PVT = 28
    FAIL_SPICE_PVT_CORNER = 29
    FAIL_EM_SI_IMPEDANCE = 30
