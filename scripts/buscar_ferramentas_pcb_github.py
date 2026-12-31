#!/usr/bin/env python3
"""
M.M.A. KiCad Power Engine — Auditor de Repositórios GitHub (10 Pilares PCB)
Zero dependências externas (apenas stdlib Python 3.10+ / Windows 11).

Consulta a API pública do GitHub nos 10 pilares de engenharia PCB de missão crítica,
filtra repositórios ativos com licença open-source OSI, avalia sinais de compatibilidade
com KiCad 9/10 e gera relatório ranqueado em Markdown + JSON.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Licenças open-source (SPDX) aceitas
OPEN_SOURCE_LICENSES: set[str] = {
    "MIT",
    "Apache-2.0",
    "GPL-2.0",
    "GPL-3.0",
    "LGPL-2.1",
    "LGPL-3.0",
    "AGPL-3.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "MPL-2.0",
    "ISC",
    "BSL-1.0",
    "Unlicense",
    "Zlib",
    "MIT-0",
    "0BSD",
}

# Linguagens preferenciais para integração CLI/headless no Windows 11 / Linux
CLI_FRIENDLY_LANGUAGES: set[str] = {
    "Python",
    "Rust",
    "C++",
    "C",
    "Go",
    "TypeScript",
    "Java",
}

# 10 Pilares (respeitando o limite rigoroso do GitHub Search API: máx. 5 operadores booleanos)
PILLARS: list[dict[str, str]] = [
    {
        "id": "P01",
        "name": "EDA-as-Code & Declarative Hardware",
        "query": 'kicad (atopile OR skidl OR "kicad-python" OR "eda-as-code" OR tscircuit)',
    },
    {
        "id": "P02",
        "name": "Autorouting, Pre-Fanout & FreeRouting Alternatives",
        "query": 'kicad (autorouter OR freerouting OR fanout OR "pcb routing" OR "kicad-tools")',
    },
    {
        "id": "P03",
        "name": "Canonical Parsers, KiCad 9/10 IPC API & LVS",
        "query": 'kicad ("ipc api" OR lvs OR parser OR netlist OR "s-expression")',
    },
    {
        "id": "P04",
        "name": "Power Integrity (IPC-2152), AC PDN & Thermal FEM",
        "query": '(kicad OR pcb) ("ipc-2152" OR pdn OR thermal OR fasthenry)',
    },
    {
        "id": "P05",
        "name": "Closed-Loop SPICE, WCCA & PVT Corner Sweeps",
        "query": "(kicad OR spice) (ngspice OR xyce OR ltspice OR wcca)",
    },
    {
        "id": "P06",
        "name": "Signal Integrity (SI), EMC/EMI, ESD & Full-Wave EM",
        "query": '(kicad OR gerber) (openems OR emc OR impedance OR "signal integrity")',
    },
    {
        "id": "P07",
        "name": "Component Derating, Netlist Linters & Safety",
        "query": "(kicad OR pcb) (derating OR linter OR creepage OR clearance)",
    },
    {
        "id": "P08",
        "name": "High-Yield DfX, Panelization, 3D MCAD & CI/CD",
        "query": "kicad (kibot OR kikit OR dfm OR panelize OR cadquery)",
    },
    {
        "id": "P09",
        "name": "Live BOM Governance, Supply Chain & PLM",
        "query": "kicad (bom OR lcsc OR inventree OR kicost OR jlcpcb)",
    },
    {
        "id": "P10",
        "name": "HW-FW Co-Design, Mutation Testing & SIL/HIL",
        "query": '(kicad OR embedded) (renode OR misra OR cppcheck OR "pinout")',
    },
]

# Padrões de detecção de compatibilidade KiCad 9/10
KICAD10_RE = re.compile(
    r"\bkicad\s*v?10\b|\bkicad\s*9\s*/\s*10\b|\bkipy\b|\bkicad-python\b|\bipc[\s_-]*api\b",
    re.IGNORECASE,
)
KICAD9_RE = re.compile(
    r"\bkicad\s*v?9\b|\bkicad\s*8\s*/\s*9\b|\bkicad\s*8\+\b|\bkicad\s*9\+\b",
    re.IGNORECASE,
)
KICAD8_RE = re.compile(r"\bkicad\s*v?8\b", re.IGNORECASE)
LEGACY_ONLY_RE = re.compile(r"\bkicad\s*v?[456]\b", re.IGNORECASE)


@dataclass
class RepoRecord:
    pillar_id: str
    pillar_name: str
    full_name: str
    html_url: str
    stars: int
    forks: int
    open_issues: int
    license_spdx: str
    language: str
    pushed_at: str
    days_since_push: int
    kicad_compat: str
    score: float
    description: str
    topics: list[str]


class GitHubClient:
    """Cliente HTTP leve com controle automático de rate limit do GitHub."""

    BASE_URL = "https://api.github.com"

    def __init__(self, token: str | None = None) -> None:
        self.token = token.strip() if token else None
        self._last_search_ts = 0.0
        # Sem token: 10 buscas/min (~6.5s). Com token: 30 buscas/min (~2.2s).
        self.search_interval = 2.2 if self.token else 6.5

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "mma-kicad-power-engine-scout/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def get_json(self, url: str, is_search: bool = False) -> dict[str, Any] | None:
        if is_search:
            elapsed = time.monotonic() - self._last_search_ts
            if elapsed < self.search_interval:
                time.sleep(self.search_interval - elapsed)

        for attempt in range(1, 4):
            req = urllib.request.Request(url, headers=self._headers(), method="GET")
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    if is_search:
                        self._last_search_ts = time.monotonic()
                    remaining = resp.headers.get("X-RateLimit-Remaining")
                    if remaining is not None and int(remaining) <= 1:
                        reset_ts = int(resp.headers.get("X-RateLimit-Reset", "0"))
                        wait_s = max(2, min(65, reset_ts - int(time.time()) + 2))
                        print(f"    [rate-limit] pausando {wait_s}s para renovar janela da API...")
                        time.sleep(wait_s)
                    return json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 429):
                    reset_ts = int(exc.headers.get("X-RateLimit-Reset", "0"))
                    wait_s = max(5, min(65, reset_ts - int(time.time()) + 2))
                    print(
                        f"    [HTTP {exc.code}] limite temporário (tentativa {attempt}/3). "
                        f"Aguardando {wait_s}s..."
                    )
                    time.sleep(wait_s)
                    continue
                if exc.code == 404:
                    return None
                print(f"    [ERRO HTTP {exc.code}] {exc.reason} em {url}")
                return None
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"    [ERRO REDE] tentativa {attempt}/3: {exc}")
                time.sleep(3 * attempt)
        return None

    def search_repos(self, query: str, per_page: int = 25) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode(
            {
                "q": query,
                "sort": "stars",
                "order": "desc",
                "per_page": str(per_page),
            }
        )
        data = self.get_json(f"{self.BASE_URL}/search/repositories?{params}", is_search=True)
        if not data or "items" not in data:
            return []
        return list(data["items"])

    def fetch_readme_snippet(self, full_name: str, max_chars: int = 12000) -> str:
        data = self.get_json(f"{self.BASE_URL}/repos/{full_name}/readme", is_search=False)
        if not data or "content" not in data:
            return ""
        try:
            raw = base64.b64decode(data["content"]).decode("utf-8", errors="ignore")
            return raw[:max_chars]
        except Exception:
            return ""


def evaluate_kicad_compat(
    text_blob: str, pushed_dt: datetime
) -> tuple[str, int]:
    """Classifica compatibilidade KiCad 9/10 e devolve (rótulo, pontuação 0..25)."""
    if KICAD10_RE.search(text_blob):
        return "Confirmado KiCad 10 / IPC", 25
    if KICAD9_RE.search(text_blob):
        return "Confirmado KiCad 9", 20
    if KICAD8_RE.search(text_blob):
        if pushed_dt.year >= 2026:
            return "KiCad 8+ (Ativo 2026)", 16
        return "KiCad 8 (Verificar 9/10)", 11
    if LEGACY_ONLY_RE.search(text_blob):
        return "Legado KiCad 5/6 (Risco)", 0
    if pushed_dt.year >= 2026:
        return "Ativo 2026 (Validar 9/10)", 12
    return "Ativo Recente (Validar)", 6


def compute_engineering_score(
    stars: int,
    days_since_push: int,
    kicad_pts: int,
    license_spdx: str,
    language: str,
    description: str,
    topics: list[str],
    is_fork: bool,
) -> float:
    """Pontuação transparente de 0 a 100 equilibrando recência, KiCad 9/10, higiene e adoção."""
    # 1) Recência (0..30)
    if days_since_push <= 30:
        recency_pts = 30.0
    elif days_since_push <= 90:
        recency_pts = 24.0
    elif days_since_push <= 180:
        recency_pts = 18.0
    elif days_since_push <= 365:
        recency_pts = 11.0
    else:
        recency_pts = 5.0

    # 2) Adoção logarítmica (0..25) — evita que projetos antigos esmaguem ferramentas novas de nicho
    adoption_pts = min(25.0, math.log10(max(stars, 0) + 1) * 7.5)

    # 3) Compatibilidade KiCad 9/10 (0..25)
    compat_pts = float(kicad_pts)

    # 4) Higiene de Engenharia & Automação CLI (0..20)
    hygiene_pts = 0.0
    if license_spdx in OPEN_SOURCE_LICENSES:
        hygiene_pts += 8.0
    if language in CLI_FRIENDLY_LANGUAGES:
        hygiene_pts += 5.0
    if description.strip() and topics:
        hygiene_pts += 4.0
    elif description.strip():
        hygiene_pts += 2.0
    if not is_fork:
        hygiene_pts += 3.0

    return round(recency_pts + adoption_pts + compat_pts + hygiene_pts, 1)


def md_clean(text: str, max_len: int = 110) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").replace("|", "/")).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned or "—"


def generate_markdown(
    records_by_pillar: dict[str, list[RepoRecord]],
    all_unique: list[RepoRecord],
    args: argparse.Namespace,
    cutoff_iso: str,
    readme_checked: bool,
) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = [
        "# Mapa Ranqueado de Ferramentas PCB Open-Source (GitHub — 10 Pilares)",
        "",
        f"- **Gerado em:** `{now_str}`",
        f"- **Filtro de atividade:** push >= `{cutoff_iso}` (últimos `{args.months_active}` meses, não arquivados)",
        "- **Filtro de licença:** Open-Source OSI (`MIT`, `Apache-2.0`, `GPL`, `LGPL`, `BSD`, `MPL-2.0`, etc.)",
        f"- **Inspeção profunda de README:** `{'Ativada' if readme_checked else 'Desativada (use --check-readme + GITHUB_TOKEN para leitura de README)'}`",
        "- **Critério de Score (0–100):** Recência (`30`) + Adoção logarítmica (`25`) + Sinal KiCad 9/10 (`25`) + Higiene/CLI (`20`).",
        "",
        "> **Nota de cobertura:** Repositórios oficiais do núcleo KiCad e da `kicad-python` também residem no GitLab (`https://gitlab.com/kicad`). Complemente o Pilar 3 consultando o GitLab oficial.",
        "",
        "---",
        "",
        "## Top 15 Global (Melhor Equilíbrio entre Atividade, Licença e Sinal KiCad 9/10)",
        "",
        "| # | Score | Repositório | Pilar | Estrelas | Último Push | Licença | Linguagem | KiCad 9/10 |",
        "| :-: | :-: | :--- | :-: | --: | :-: | :-: | :-: | :--- |",
    ]

    for idx, r in enumerate(all_unique[:15], start=1):
        lines.append(
            f"| {idx} | **{r.score:.1f}** | [{r.full_name}]({r.html_url}) | `{r.pillar_id}` "
            f"| {r.stars:,} | `{r.pushed_at}` | `{r.license_spdx}` | `{r.language}` | {r.kicad_compat} |"
        )

    lines.extend(["", "---", ""])

    for pillar in PILLARS:
        pid = pillar["id"]
        pname = pillar["name"]
        recs = records_by_pillar.get(pid, [])
        lines.append(f"## {pid} — {pname}")
        lines.append(f"- **Query:** `{pillar['query']}`")
        lines.append("")

        if not recs:
            lines.append("_Nenhum repositório atendeu aos filtros rigorosos neste pilar._")
            lines.append("")
            continue

        lines.extend(
            [
                "| # | Score | Repositório | Estrelas | Último Push | Licença | Ling. | KiCad 9/10 | Resumo |",
                "| :-: | :-: | :--- | --: | :-: | :-: | :-: | :--- | :--- |",
            ]
        )
        for idx, r in enumerate(recs, start=1):
            lines.append(
                f"| {idx} | **{r.score:.1f}** | [{r.full_name}]({r.html_url}) "
                f"| {r.stars:,} | `{r.pushed_at}` | `{r.license_spdx}` | `{r.language}` "
                f"| {r.kicad_compat} | {md_clean(r.description, 95)} |"
            )
        lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Consulta a API do GitHub nos 10 pilares de engenharia PCB e gera ranking Markdown."
    )
    parser.add_argument("--top", type=int, default=8, help="Máximo de repositórios por pilar (padrão: 8).")
    parser.add_argument(
        "--months-active",
        type=int,
        default=18,
        help="Janela máxima em meses desde o último push (padrão: 18).",
    )
    parser.add_argument(
        "--min-stars",
        type=int,
        default=10,
        help="Mínimo de estrelas para reduzir ruído (padrão: 10).",
    )
    parser.add_argument(
        "--token",
        type=str,
        default=os.environ.get("GITHUB_TOKEN", ""),
        help="GitHub Personal Access Token opcional (ou defina a variável de ambiente GITHUB_TOKEN).",
    )
    parser.add_argument(
        "--check-readme",
        action="store_true",
        help="Lê o README dos candidatos de cada pilar para confirmar menções a KiCad 9/10 (recomendado com GITHUB_TOKEN).",
    )
    parser.add_argument(
        "--strict-kicad910",
        action="store_true",
        help="Mantém apenas repositórios com menção explícita a KiCad 9/10/IPC ou ativos em 2026.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("."),
        help="Diretório de saída dos relatórios Markdown e JSON (padrão: pasta atual).",
    )
    args = parser.parse_args()

    now_utc = datetime.now(timezone.utc)
    cutoff_dt = now_utc - timedelta(days=args.months_active * 30)
    cutoff_iso = cutoff_dt.strftime("%Y-%m-%d")

    client = GitHubClient(token=args.token or None)
    readme_enabled = args.check_readme
    if readme_enabled and not client.token:
        print(
            "[AVISO] --check-readme sem GITHUB_TOKEN consome o limite de 60 req/hora. "
            "Lendo README apenas dos top 4 candidatos por pilar."
        )
    readme_limit_per_pillar = args.top if client.token else 4

    print("=" * 72)
    print("  M.M.A. PCB ENGINE — RADAR GITHUB (10 PILARES MISSION-CRITICAL)")
    print("=" * 72)
    print(f"Modo API       : {'Autenticado (rápido)' if client.token else 'Público sem token (~70s)'}")
    print(f"Atividade min. : push >= {cutoff_iso} | estrelas >= {args.min_stars}")
    print(f"Leitura README : {'SIM' if readme_enabled else 'NÃO (metadados + tópicos)'}")
    print("-" * 72)

    records_by_pillar: dict[str, list[RepoRecord]] = {}
    best_by_repo: dict[str, RepoRecord] = {}

    for pillar in PILLARS:
        pid = pillar["id"]
        pname = pillar["name"]
        full_query = (
            f"{pillar['query']} archived:false stars:>={args.min_stars} pushed:>={cutoff_iso}"
        )
        print(f"[{pid}] Buscando: {pname}...")
        items = client.search_repos(full_query, per_page=25)

        candidates: list[dict[str, Any]] = []
        for item in items:
            lic = (item.get("license") or {}).get("spdx_id") or ""
            if lic not in OPEN_SOURCE_LICENSES:
                continue
            candidates.append(item)

        pillar_records: list[RepoRecord] = []
        for idx, item in enumerate(candidates):
            full_name = item["full_name"]
            pushed_raw = item.get("pushed_at", "")
            try:
                pushed_dt = datetime.fromisoformat(pushed_raw.replace("Z", "+00:00"))
            except ValueError:
                pushed_dt = cutoff_dt
            days_since = max(0, (now_utc - pushed_dt).days)

            desc = item.get("description") or ""
            topics = list(item.get("topics") or [])
            text_blob = f"{full_name} {desc} {' '.join(topics)}"

            if readme_enabled and idx < readme_limit_per_pillar:
                readme_text = client.fetch_readme_snippet(full_name)
                text_blob = f"{text_blob}\n{readme_text}"

            kicad_label, kicad_pts = evaluate_kicad_compat(text_blob, pushed_dt)
            if args.strict_kicad910 and kicad_pts < 12:
                continue

            lic = (item.get("license") or {}).get("spdx_id") or "UNKNOWN"
            lang = item.get("language") or "N/A"
            stars = int(item.get("stargazers_count", 0))
            score = compute_engineering_score(
                stars=stars,
                days_since_push=days_since,
                kicad_pts=kicad_pts,
                license_spdx=lic,
                language=lang,
                description=desc,
                topics=topics,
                is_fork=bool(item.get("fork", False)),
            )

            rec = RepoRecord(
                pillar_id=pid,
                pillar_name=pname,
                full_name=full_name,
                html_url=item["html_url"],
                stars=stars,
                forks=int(item.get("forks_count", 0)),
                open_issues=int(item.get("open_issues_count", 0)),
                license_spdx=lic,
                language=lang,
                pushed_at=pushed_dt.strftime("%Y-%m-%d"),
                days_since_push=days_since,
                kicad_compat=kicad_label,
                score=score,
                description=desc,
                topics=topics,
            )
            pillar_records.append(rec)

        pillar_records.sort(key=lambda r: (r.score, r.stars), reverse=True)
        top_records = pillar_records[: args.top]
        records_by_pillar[pid] = top_records
        print(f"    -> {len(items)} brutos | {len(candidates)} open-source | {len(top_records)} ranqueados")

        for r in top_records:
            prev = best_by_repo.get(r.full_name)
            if prev is None or r.score > prev.score:
                best_by_repo[r.full_name] = r

    all_unique = sorted(best_by_repo.values(), key=lambda r: (r.score, r.stars), reverse=True)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    md_path = args.out_dir / "relatorio_ferramentas_pcb_github.md"
    json_path = args.out_dir / "relatorio_ferramentas_pcb_github.json"

    md_content = generate_markdown(records_by_pillar, all_unique, args, cutoff_iso, readme_enabled)
    md_path.write_text(md_content, encoding="utf-8")

    payload = {
        "generated_at_utc": now_utc.isoformat(),
        "cutoff_pushed_date": cutoff_iso,
        "readme_checked": readme_enabled,
        "total_unique_repos": len(all_unique),
        "top_global": [asdict(r) for r in all_unique[:15]],
        "pillars": {pid: [asdict(r) for r in recs] for pid, recs in records_by_pillar.items()},
    }
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=" * 72)
    print(f"CONCLUÍDO! {len(all_unique)} repositórios únicos ranqueados.")
    print(f"Markdown : {md_path.resolve()}")
    print(f"JSON     : {json_path.resolve()}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())