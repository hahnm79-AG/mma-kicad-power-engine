"""Fail-closed YAML mission profile loader and NPI stage policy engine."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

VALID_STAGES: tuple[str, ...] = ("proto", "evt", "dvt", "pvt")
STAGE_ORDER: dict[str, int] = {stage: idx for idx, stage in enumerate(VALID_STAGES)}

REQUIRED_TOP_KEYS: tuple[str, ...] = (
    "profile_id",
    "name",
    "ipc_class",
    "stages",
    "ipc2152",
    "derating",
    "isolation",
    "dfx_tier1",
    "bom",
)


class ProfileValidationError(ValueError):
    """Raised when a mission profile YAML or NPI stage is missing or invalid."""


@dataclass(frozen=True)
class StagePolicy:
    """Gate enforcement flags for a specific NPI stage."""

    stage: str
    erc_drc_allow_warnings: bool
    erc_drc_allow_exclusions: bool
    bom_block_placeholders: bool
    ipc2152_block: bool
    dfx_block: bool
    netlist_linter_block: bool = True
    emc_esd_block: bool = True
    derating_block: bool = True


@dataclass(frozen=True)
class MissionProfile:
    """Validated mission profile loaded from YAML."""

    profile_id: str
    name: str
    ipc_class: int
    standards: tuple[str, ...]
    stages: dict[str, StagePolicy]
    ipc2152: dict[str, Any]
    derating: dict[str, Any]
    isolation: dict[str, Any]
    dfx_tier1: dict[str, Any]
    bom: dict[str, Any]
    source_path: str

    def policy_for_stage(self, stage: str) -> StagePolicy:
        stage_norm = validate_stage(stage)
        if stage_norm not in self.stages:
            raise ProfileValidationError(
                f"Stage '{stage_norm}' not defined in profile '{self.profile_id}'."
            )
        return self.stages[stage_norm]


def validate_stage(stage: str) -> str:
    """Validate and normalize NPI stage name (`proto`, `evt`, `dvt`, `pvt`)."""
    norm = str(stage).strip().lower()
    if norm not in VALID_STAGES:
        raise ProfileValidationError(
            f"Invalid NPI stage '{stage}'. Must be one of: {', '.join(VALID_STAGES)}."
        )
    return norm


def default_profiles_dir() -> Path:
    """Return the package or repository `profiles/` directory."""
    pkg_traversable = resources.files("mma_pcb_engine").joinpath("profiles")
    pkg_path = Path(str(pkg_traversable))
    if pkg_path.is_dir():
        return pkg_path
    pkg_profiles = Path(__file__).resolve().parent / "profiles"
    if pkg_profiles.is_dir():
        return pkg_profiles
    repo_profiles = Path(__file__).resolve().parents[2] / "profiles"
    if repo_profiles.is_dir():
        return repo_profiles
    return pkg_profiles


def list_available_profiles(profiles_dir: Path | None = None) -> list[str]:
    """Return sorted stems of all available YAML mission profiles."""
    base_dir = profiles_dir if profiles_dir is not None else default_profiles_dir()
    if not base_dir.is_dir():
        return []
    return sorted(p.stem for p in base_dir.glob("*.yaml"))


def _require_range(
    value: Any,
    *,
    field: str,
    min_val: float,
    max_val: float,
) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ProfileValidationError(f"Field '{field}' must be numeric, got {type(value).__name__}.")
    fval = float(value)
    if fval < min_val or fval > max_val:
        raise ProfileValidationError(
            f"Field '{field}'={fval} out of allowed range [{min_val}, {max_val}]."
        )
    return fval


def _validate_profile_dict(raw: Any, source: Path) -> MissionProfile:
    if not isinstance(raw, dict):
        raise ProfileValidationError(f"Profile '{source}' must be a YAML mapping.")

    missing = [k for k in REQUIRED_TOP_KEYS if k not in raw]
    if missing:
        raise ProfileValidationError(
            f"Profile '{source}' missing required keys: {', '.join(missing)}."
        )

    ipc_class = raw["ipc_class"]
    if not isinstance(ipc_class, int) or ipc_class not in (1, 2, 3):
        raise ProfileValidationError(f"Invalid ipc_class '{ipc_class}' in '{source}' (must be 1..3).")

    ipc2152 = raw["ipc2152"]
    if not isinstance(ipc2152, dict):
        raise ProfileValidationError("Section 'ipc2152' must be a mapping.")
    _require_range(
        ipc2152.get("max_temp_rise_c"),
        field="ipc2152.max_temp_rise_c",
        min_val=1.0,
        max_val=60.0,
    )
    _require_range(
        ipc2152.get("default_copper_oz"),
        field="ipc2152.default_copper_oz",
        min_val=0.5,
        max_val=10.0,
    )

    derating = raw["derating"]
    if not isinstance(derating, dict):
        raise ProfileValidationError("Section 'derating' must be a mapping.")
    _require_range(
        derating.get("mlcc_voltage_max_ratio"),
        field="derating.mlcc_voltage_max_ratio",
        min_val=0.1,
        max_val=1.0,
    )
    _require_range(
        derating.get("junction_temp_max_c"),
        field="derating.junction_temp_max_c",
        min_val=50.0,
        max_val=150.0,
    )

    isolation = raw["isolation"]
    if not isinstance(isolation, dict):
        raise ProfileValidationError("Section 'isolation' must be a mapping.")
    _require_range(
        isolation.get("min_clearance_power_mm"),
        field="isolation.min_clearance_power_mm",
        min_val=0.1,
        max_val=50.0,
    )

    dfx = raw["dfx_tier1"]
    if not isinstance(dfx, dict):
        raise ProfileValidationError("Section 'dfx_tier1' must be a mapping.")
    _require_range(
        dfx.get("solder_mask_dam_min_um"),
        field="dfx_tier1.solder_mask_dam_min_um",
        min_val=25.0,
        max_val=500.0,
    )

    bom = raw["bom"]
    if not isinstance(bom, dict) or not isinstance(bom.get("forbidden_markers"), list):
        raise ProfileValidationError("Section 'bom.forbidden_markers' must be a list.")

    stages_raw = raw["stages"]
    if not isinstance(stages_raw, dict):
        raise ProfileValidationError("Section 'stages' must be a mapping.")

    stages: dict[str, StagePolicy] = {}
    for st in VALID_STAGES:
        if st not in stages_raw or not isinstance(stages_raw[st], dict):
            raise ProfileValidationError(f"Profile '{source}' missing stage policy '{st}'.")
        cfg = stages_raw[st]
        stages[st] = StagePolicy(
            stage=st,
            erc_drc_allow_warnings=bool(cfg.get("erc_drc_allow_warnings", False)),
            erc_drc_allow_exclusions=bool(cfg.get("erc_drc_allow_exclusions", False)),
            bom_block_placeholders=bool(cfg.get("bom_block_placeholders", True)),
            ipc2152_block=bool(cfg.get("ipc2152_block", True)),
            dfx_block=bool(cfg.get("dfx_block", False)),
            netlist_linter_block=bool(cfg.get("netlist_linter_block", True)),
            emc_esd_block=bool(cfg.get("emc_esd_block", True)),
            derating_block=bool(cfg.get("derating_block", True)),
        )

    standards = tuple(str(s) for s in raw.get("standards", []))
    return MissionProfile(
        profile_id=str(raw["profile_id"]),
        name=str(raw["name"]),
        ipc_class=ipc_class,
        standards=standards,
        stages=stages,
        ipc2152=dict(ipc2152),
        derating=dict(derating),
        isolation=dict(isolation),
        dfx_tier1=dict(dfx),
        bom=dict(bom),
        source_path=str(source),
    )


def load_profile(
    profile_name_or_path: str | Path,
    profiles_dir: Path | None = None,
) -> MissionProfile:
    """Load and strictly validate a YAML mission profile (fail-closed)."""
    candidate = Path(profile_name_or_path)
    if candidate.is_file():
        target = candidate.resolve()
    else:
        base_dir = profiles_dir if profiles_dir is not None else default_profiles_dir()
        stem = str(profile_name_or_path).strip()
        if stem.endswith((".yaml", ".yml")):
            target = (base_dir / stem).resolve()
        else:
            target = (base_dir / f"{stem}.yaml").resolve()

    if not target.is_file():
        raise ProfileValidationError(f"Mission profile not found: {profile_name_or_path} ({target})")

    try:
        raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ProfileValidationError(f"Malformed YAML in profile '{target}': {exc}") from exc

    return _validate_profile_dict(raw, target)
