<#
.SYNOPSIS
  Lint, typecheck and test everything.

.PARAMETER Backend
  Backend only (pytest, ruff, mypy).

.PARAMETER Frontend
  Frontend only (tsc --noEmit, eslint).

.EXAMPLE
  .\scripts\test.ps1
#>
[CmdletBinding()]
param(
    [switch]$Backend,
    [switch]$Frontend
)

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Green }
function Info($msg) { Write-Host "    $msg" }
function Warn($msg) { Write-Host " !! $msg" -ForegroundColor Yellow }

$RunBackend = -not $Frontend
$RunFrontend = -not $Backend
$Failed = $false

$VPy = Join-Path $Root "backend\.venv\Scripts\python.exe"

if ($RunBackend) {
    if (-not (Test-Path $VPy)) {
        Warn "backend\.venv not found. Run .\scripts\setup.ps1 -Dev first."
        $Failed = $true
    } else {
        Step "Backend: pytest"
        Push-Location (Join-Path $Root "backend")
        & $VPy -m pytest -q
        if ($LASTEXITCODE -ne 0) { $Failed = $true }
        Pop-Location

        Step "Backend: ruff"
        Push-Location (Join-Path $Root "backend")
        & $VPy -m ruff --version *> $null
        if ($LASTEXITCODE -eq 0) {
            & $VPy -m ruff check .
            if ($LASTEXITCODE -ne 0) { $Failed = $true }
        } else {
            Warn "ruff not installed - run .\scripts\setup.ps1 -Dev to include it. Skipping."
        }
        Pop-Location

        Step "Backend: mypy"
        Push-Location (Join-Path $Root "backend")
        & $VPy -m mypy --version *> $null
        if ($LASTEXITCODE -eq 0) {
            & $VPy -m mypy app
            if ($LASTEXITCODE -ne 0) { $Failed = $true }
        } else {
            Warn "mypy not installed - run .\scripts\setup.ps1 -Dev to include it. Skipping."
        }
        Pop-Location
    }
}

if ($RunFrontend) {
    $nodeModules = Join-Path $Root "frontend\node_modules"
    if (-not (Test-Path $nodeModules)) {
        Warn "frontend\node_modules not found. Run .\scripts\setup.ps1 first."
        $Failed = $true
    } else {
        Step "Frontend: typecheck (tsc --noEmit)"
        Push-Location (Join-Path $Root "frontend")
        npm run typecheck
        if ($LASTEXITCODE -ne 0) { $Failed = $true }
        Pop-Location

        Step "Frontend: lint (eslint)"
        Push-Location (Join-Path $Root "frontend")
        npm run lint
        if ($LASTEXITCODE -ne 0) { $Failed = $true }
        Pop-Location
    }
}

Step "Summary"
if (-not $Failed) {
    Info "All checks passed."
    exit 0
} else {
    Write-Host " !! One or more checks failed. See output above." -ForegroundColor Red
    exit 1
}
