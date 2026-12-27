"""IPC-2152 / IPC-2221 conservative trace ampacity and thermal rise verification."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MIL_PER_MM = 39.37007874015748
COPPER_THICKNESS_MIL_PER_OZ = 1.378
K_EXTERNAL = 0.048
K_INTERNAL = 0.024
EXP_DT = 0.44
EXP_AREA = 0.725


@dataclass(frozen=True)
class TraceCheckResult:
    """IPC-2152 thermal verification result for a power net."""

    net_name: str
    layer: str
    is_internal: bool
    current_a: float
    copper_oz: float
    actual_width_mm: float
    min_required_width_mm: float
    estimated_temp_rise_c: float
    max_temp_rise_c: float
    passed: bool


def min_trace_width_mm(
    current_a: float,
    max_temp_rise_c: float = 20.0,
    copper_oz: float = 2.0,
    is_internal: bool = False,
) -> float:
    """Compute minimum safe trace width (mm) per conservative IPC-2152/2221 equation."""
    if current_a <= 0.0:
        return 0.0
    if max_temp_rise_c <= 0.0 or copper_oz <= 0.0:
        raise ValueError("max_temp_rise_c and copper_oz must be positive.")

    k = K_INTERNAL if is_internal else K_EXTERNAL
    area_mil2 = (current_a / (k * (max_temp_rise_c**EXP_DT))) ** (1.0 / EXP_AREA)
    thickness_mil = copper_oz * COPPER_THICKNESS_MIL_PER_OZ
    width_mil = area_mil2 / thickness_mil
    return width_mil / MIL_PER_MM


def estimate_temp_rise_c(
    current_a: float,
    width_mm: float,
    copper_oz: float = 2.0,
    is_internal: bool = False,
) -> float:
    """Estimate steady-state copper temperature rise (deg C) for a given trace width."""
    if current_a <= 0.0:
        return 0.0
    if width_mm <= 0.0 or copper_oz <= 0.0:
        raise ValueError("width_mm and copper_oz must be positive.")

    k = K_INTERNAL if is_internal else K_EXTERNAL
    width_mil = width_mm * MIL_PER_MM
    thickness_mil = copper_oz * COPPER_THICKNESS_MIL_PER_OZ
    area_mil2 = width_mil * thickness_mil
    return (current_a / (k * (area_mil2**EXP_AREA))) ** (1.0 / EXP_DT)


def is_internal_layer(layer_name: str) -> bool:
    """Return True if a KiCad copper layer name is an internal layer."""
    upper = layer_name.strip().upper()
    return upper not in ("F.CU", "B.CU")


_NET_DEF_RE = re.compile(r'\(net\s+(\d+)\s+"([^"]*)"\)')
_WIDTH_RE = re.compile(r"\(width\s+([0-9.]+)\)")
_LAYER_RE = re.compile(r'\(layer\s+"?([^"\s)]+)"?\)')
_NET_ID_RE = re.compile(r"\(net\s+(\d+)\)")


def _iter_segment_blocks(text: str) -> list[str]:
    """Extract balanced `(segment ...)` S-expression blocks from KiCad PCB text."""
    blocks: list[str] = []
    marker = "(segment"
    pos = 0
    n = len(text)
    while True:
        start = text.find(marker, pos)
        if start == -1:
            break
        depth = 0
        idx = start
        while idx < n:
            ch = text[idx]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    blocks.append(text[start : idx + 1])
                    pos = idx + 1
                    break
            idx += 1
        else:
            break
    return blocks


def extract_pcb_net_min_widths_mm(pcb_path: Path) -> dict[str, tuple[float, str]]:
    """Read-only extraction of minimum routed segment width (mm) and layer per net name."""
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    id_to_name: dict[int, str] = {}
    for match in _NET_DEF_RE.finditer(text):
        id_to_name[int(match.group(1))] = match.group(2)

    min_widths: dict[str, tuple[float, str]] = {}
    for body in _iter_segment_blocks(text):
        w_m = _WIDTH_RE.search(body)
        l_m = _LAYER_RE.search(body)
        n_m = _NET_ID_RE.search(body)
        if not (w_m and l_m and n_m):
            continue
        width_mm = float(w_m.group(1))
        layer = l_m.group(1)
        net_id = int(n_m.group(1))
        net_name = id_to_name.get(net_id, f"NET_{net_id}")
        if not net_name:
            continue
        prev = min_widths.get(net_name)
        if prev is None or width_mm < prev[0]:
            min_widths[net_name] = (width_mm, layer)

    return min_widths


def audit_ipc2152_pcb(
    pcb_path: Path,
    current_map: Mapping[str, float],
    *,
    max_temp_rise_c: float = 20.0,
    default_copper_oz: float = 2.0,
) -> list[TraceCheckResult]:
    """Audit routed trace widths in a .kicad_pcb against declared net currents (IPC-2152)."""
    net_widths = extract_pcb_net_min_widths_mm(pcb_path)
    net_widths_upper = {k.upper(): (k, v[0], v[1]) for k, v in net_widths.items()}

    results: list[TraceCheckResult] = []
    for req_net, current_a in current_map.items():
        if current_a <= 0.0:
            continue
        found = net_widths_upper.get(req_net.strip().upper())
        if found is None:
            continue
        actual_name, width_mm, layer = found
        internal = is_internal_layer(layer)
        req_width = min_trace_width_mm(
            current_a,
            max_temp_rise_c=max_temp_rise_c,
            copper_oz=default_copper_oz,
            is_internal=internal,
        )
        est_dt = estimate_temp_rise_c(
            current_a,
            width_mm=width_mm,
            copper_oz=default_copper_oz,
            is_internal=internal,
        )
        passed = width_mm + 1e-6 >= req_width and est_dt <= max_temp_rise_c + 1e-6
        results.append(
            TraceCheckResult(
                net_name=actual_name,
                layer=layer,
                is_internal=internal,
                current_a=float(current_a),
                copper_oz=float(default_copper_oz),
                actual_width_mm=round(width_mm, 4),
                min_required_width_mm=round(req_width, 4),
                estimated_temp_rise_c=round(est_dt, 2),
                max_temp_rise_c=float(max_temp_rise_c),
                passed=passed,
            )
        )
    return results
