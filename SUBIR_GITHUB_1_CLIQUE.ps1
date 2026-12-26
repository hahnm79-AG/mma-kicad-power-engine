# Script 1-clique para autenticar no GitHub e publicar mma-kicad-power-engine (main + v1.0.0)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "1/3 Verificando login GitHub CLI (gh)..." -ForegroundColor Cyan
gh auth status 2>$null
if ($LASTEXITCODE -ne 0) {
    gh auth login --web --git-protocol https
}

Write-Host "2/3 Criando repositorio publico e enviando branch main..." -ForegroundColor Cyan
gh repo create mma-kicad-power-engine --public --source=. --remote=origin --push

Write-Host "3/3 Enviando tag v1.0.0 e criando Release..." -ForegroundColor Cyan
git push origin v1.0.0
gh release create v1.0.0 `
    --title "v1.0.0 — M.M.A. KiCad Power Engine" `
    --notes "Initial industrial release: 4L 2oz power layout, anti-zombie FreeRouting, 0/0/0/0 gate, KiKit/KiBot pipeline."

Write-Host "CONCLUIDO! Repositorio publicado com sucesso." -ForegroundColor Green
