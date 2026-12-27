<#
.SYNOPSIS
    Publicacao segura da release v1.0.0 de mma-kicad-power-engine no GitHub.
    Executa checagens locais (pytest, ruff, git status), cria commit limpo, tag v1.0.0 e faz push.
#>
[CmdletBinding()]
param(
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Set-Location $PSScriptRoot

Write-Host "=== 1. Validando testes e lint ===" -ForegroundColor Cyan
.\.venv\Scripts\python.exe -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "pytest falhou." }

if (Get-Command ruff -ErrorAction SilentlyContinue) {
    ruff check .
    if ($LASTEXITCODE -ne 0) { throw "ruff check falhou." }
}

Write-Host "=== 2. Verificando git status ===" -ForegroundColor Cyan
git status --short

$forbidden = git status --porcelain | Select-String -Pattern '\.env$|secret|token|\.venv/|__pycache__|SUBIR_GITHUB_1_CLIQUE\.ps1'
if ($forbidden) {
    Write-Warning "Arquivos sensiveis ou temporarios detectados:"
    $forbidden | ForEach-Object { Write-Host $_ }
    throw "Remova ou ignore os arquivos acima antes de publicar."
}

if ($DryRun) {
    Write-Host "[DRY-RUN] Validacao concluida. Nenhum commit/push executado." -ForegroundColor Yellow
    exit 0
}

Write-Host "=== 3. Commit, tag v1.0.0 e push ===" -ForegroundColor Cyan
git add -A
git commit -m "feat: engine classe 3 + tier-1 dfx, lvs skidl, pvt/si e codegen hw-fw (v1.0.0)"
git tag -f -a v1.0.0 -m "M.M.A. KiCad Power Engine v1.0.0 - Mission-Critical Class 3 + Tier-1"
git push origin HEAD
git push origin v1.0.0 --force
Write-Host "Release v1.0.0 publicada com sucesso!" -ForegroundColor Green
