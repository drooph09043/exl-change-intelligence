<#
.SYNOPSIS
  One-time setup for the EXL Change Intelligence Platform (Windows PowerShell).

.DESCRIPTION
  Mirrors scripts/setup.sh: creates backend\.venv, installs pinned dependencies,
  copies .env.example to .env if absent, installs frontend node_modules, and
  verifies the catalog and lineage graph actually load. Requires no database,
  no Neo4j and no API key.

.PARAMETER Backend
  Backend only.

.PARAMETER Frontend
  Frontend only.

.PARAMETER Dev
  Also install requirements-dev.txt (pytest, ruff, mypy).

.EXAMPLE
  .\scripts\setup.ps1
.EXAMPLE
  .\scripts\setup.ps1 -Backend -Dev
#>
[CmdletBinding()]
param(
    [switch]$Backend,
    [switch]$Frontend,
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Green }
function Info($msg) { Write-Host "    $msg" }
function Warn($msg) { Write-Host " !! $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host " !! $msg" -ForegroundColor Red; exit 1 }

$DoBackend = -not $Frontend
$DoFrontend = -not $Backend

Write-Host "EXL Change Intelligence Platform - setup" -ForegroundColor White
Write-Host $Root -ForegroundColor DarkGray

# -----------------------------------------------------------------------------
# Environment file
# -----------------------------------------------------------------------------
Step "Environment file"
if (Test-Path (Join-Path $Root ".env")) {
    Info ".env already exists - left untouched."
} else {
    Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env")
    Info "Created .env from .env.example (zero-infra defaults: SQLite + in-memory graph + offline LLM)."
}

$VenvDir = Join-Path $Root "backend\.venv"
$VPy = Join-Path $VenvDir "Scripts\python.exe"

# -----------------------------------------------------------------------------
# Backend
# -----------------------------------------------------------------------------
if ($DoBackend) {
    Step "Backend: Python"
    $PyCmd = $null
    foreach ($candidate in @("py -3.13", "py -3.12", "py -3.11", "python3", "python")) {
        $parts = $candidate.Split(" ")
        $exe = $parts[0]
        $exeArgs = $parts[1..($parts.Length - 1)]
        $found = Get-Command $exe -ErrorAction SilentlyContinue
        if ($found) {
            try {
                $versionCheck = & $exe @exeArgs -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" 2>$null
                if ($LASTEXITCODE -eq 0) { $PyCmd = $candidate; break }
            } catch { continue }
        }
    }
    if (-not $PyCmd) { Fail "Python 3.11+ not found on PATH. Install it and re-run." }
    $pyParts = $PyCmd.Split(" ")
    $pyVersion = & $pyParts[0] $pyParts[1..($pyParts.Length - 1)] --version
    Info "Using $pyVersion ($PyCmd)"

    Step "Backend: virtual environment"
    if (Test-Path $VPy) {
        Info "Reusing existing venv at backend\.venv"
    } else {
        & $pyParts[0] @($pyParts[1..($pyParts.Length - 1)]) -m venv $VenvDir
        Info "Created backend\.venv"
    }

    Step "Backend: dependencies"
    & $VPy -m pip install --quiet --upgrade pip setuptools wheel
    if ($Dev) {
        Info "Installing requirements-dev.txt (includes requirements.txt) - a minute or two on a cold cache."
        & $VPy -m pip install --quiet -r "backend\requirements-dev.txt"
    } else {
        Info "Installing requirements.txt - a minute or two on a cold cache."
        & $VPy -m pip install --quiet -r "backend\requirements.txt"
    }
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed." }
    Info "Dependencies installed."

    Step "Backend: verifying catalog and lineage graph"
    Push-Location (Join-Path $Root "backend")
    try {
        $verifyScript = @'
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store
from app.adapters.graph.factory import get_graph_store

catalog = get_catalog()
counts = catalog.asset_counts()
stats = populate_graph_store(get_graph_store(), catalog)

print(f"    catalog : {counts['schema_versions']} schema versions, "
      f"{counts['dashboards']} dashboards, {counts['kpis']} KPIs, "
      f"{counts['ml_models']} ML models, {counts['apis']} APIs, "
      f"{counts['pipelines']} pipelines, {counts['contracts']} contracts")
print(f"    lineage : {stats['nodes']} nodes, {stats['edges']} edges, "
      f"{stats.get('unresolved', 0)} unresolved refs, {stats.get('orphans', 0)} orphans")

if stats.get("unresolved"):
    raise SystemExit("Catalog has unresolved references - lineage would be incomplete.")
'@
        $verifyScript | & $VPy -
        if ($LASTEXITCODE -ne 0) { Fail "Verification failed. Dependencies installed but the catalog did not load." }
    } finally {
        Pop-Location
    }
    Info "Backend verified."
}

# -----------------------------------------------------------------------------
# Frontend
# -----------------------------------------------------------------------------
if ($DoFrontend) {
    Step "Frontend: Node"
    $node = Get-Command node -ErrorAction SilentlyContinue
    if (-not $node) { Fail "Node.js 18+ not found on PATH." }
    $nodeMajor = [int]((node -p "process.versions.node.split('.')[0]"))
    if ($nodeMajor -lt 18) { Fail "Node 18+ required; found $(node --version)." }
    Info "Using node $(node --version), npm $(npm --version)"

    Step "Frontend: dependencies"
    Push-Location (Join-Path $Root "frontend")
    try {
        if (Test-Path "package-lock.json") {
            npm ci --no-audit --no-fund
        } else {
            Warn "No package-lock.json - falling back to 'npm install'."
            npm install --no-audit --no-fund
        }
        if ($LASTEXITCODE -ne 0) { Fail "npm install failed." }
    } finally {
        Pop-Location
    }
    Info "node_modules ready."
}

# -----------------------------------------------------------------------------
Step "Setup complete"
Write-Host ""
Write-Host "  Next:"
Write-Host "    .\scripts\seed.ps1        generate synthetic data and seed the demo database"
Write-Host "    .\scripts\dev.ps1         run backend (:8000) and frontend (:5173)"
Write-Host "    .\scripts\test.ps1        lint, typecheck and test everything"
Write-Host ""
Write-Host "  Demo logins: admin/admin123 - engineer/engineer123 - analyst/analyst123"
Write-Host "  No database, Neo4j or API key is required for any of the above."
Write-Host ""
