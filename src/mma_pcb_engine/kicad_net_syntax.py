"""KiCad net-syntax compatibility layer (KiCad 7/8/9 legacy + KiCad 10 named nets).

KiCad <= 9 writes nets with a numeric ordinal:

    (net 12 "VBAT")          ; declaration in the net table
    (net 12)                 ; reference inside a segment / via / pad

KiCad 10 (``version 20260206`` and later, ``generator_version "10.0"``) dropped the
ordinal entirely and references nets by name everywhere:

    (net "VBAT")             ; both declaration and reference

Every gate parser in this engine must accept BOTH forms, otherwise it silently
inspects zero items and reports a false "0 violations". This module is the single
source of truth for that parsing, so the bug cannot be reintroduced per-gate.
"""

from __future__ import annotations

import re
from pathlib import Path

__all__ = [
    "NET_DECL_RE",
    "NET_REF_RE",
    "build_net_id_map",
    "detect_kicad_generation",
    "extract_declared_net_names",
    "iter_sexpr_blocks",
    "resolve_net_name",
]

# Declaration or reference, with or without the legacy numeric ordinal.
NET_DECL_RE = re.compile(r'\(net\s+(?:(\d+)\s+)?"([^"]*)"\s*\)')
# Reference inside a segment/via/pad. Three shapes must all resolve:
#   legacy segment/via : (net 12)
#   legacy pad         : (net 12 "VBAT")
#   KiCad 10 (any)     : (net "VBAT")
NET_REF_RE = re.compile(r'\(net\s+(?:(\d+)(?:\s+"([^"]*)")?|"([^"]*)")\s*\)')


def detect_kicad_generation(text: str) -> str:
    """Return ``"kicad10+"`` or ``"legacy"`` for a ``.kicad_pcb`` document."""
    m = re.search(r'\(generator_version\s+"([0-9]+)', text)
    if m and int(m.group(1)) >= 10:
        return "kicad10+"
    m = re.search(r"\(version\s+(\d{8})\)", text)
    if m and int(m.group(1)) >= 20250000:
        return "kicad10+"
    return "legacy"


def iter_sexpr_blocks(text: str, marker: str) -> list[str]:
    """Extract balanced S-expression blocks that start with ``marker`` (e.g. ``"(segment"``).

    Works regardless of line breaks, which KiCad 10 uses heavily and which
    single-line regexes miss entirely.
    """
    blocks: list[str] = []
    pos = 0
    n = len(text)
    while True:
        start = text.find(marker, pos)
        if start == -1:
            break
        depth = 0
        idx = start
        in_str = False
        while idx < n:
            ch = text[idx]
            if in_str:
                if ch == "\\":
                    idx += 2
                    continue
                if ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "(":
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
        if idx >= n:
            break
    return blocks


def build_net_id_map(text: str) -> dict[int, str]:
    """Map legacy numeric net ordinals to names. Empty dict on KiCad 10 boards."""
    id_to_name: dict[int, str] = {}
    for m in NET_DECL_RE.finditer(text):
        if m.group(1) is not None:
            id_to_name[int(m.group(1))] = m.group(2)
    return id_to_name


def resolve_net_name(block: str, id_to_name: dict[int, str]) -> str | None:
    """Resolve the net name referenced inside one segment/via/pad block, either syntax."""
    m = NET_REF_RE.search(block)
    if m is None:
        return None
    # An inline name (legacy pad or KiCad 10) always wins over the ordinal lookup.
    name = m.group(2) if m.group(2) is not None else m.group(3)
    if name is not None:
        return name or None
    resolved = id_to_name.get(int(m.group(1)))
    return resolved or None


def extract_declared_net_names(text: str) -> set[str]:
    """All net names declared in the board, either syntax."""
    return {m.group(2) for m in NET_DECL_RE.finditer(text) if m.group(2).strip()}


def read_pcb_text(pcb_path: str | Path) -> str:
    """Read a ``.kicad_pcb`` tolerantly."""
    return Path(pcb_path).read_text(encoding="utf-8", errors="replace")
