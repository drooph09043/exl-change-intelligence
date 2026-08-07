<#
.SYNOPSIS
  Run the platform locally: backend (uvicorn) + frontend (vite), zero infra.

.PARAMETER Backend
  Backend only.

.PARAMETER Frontend
  Frontend only.

.EXAMPLE
  .\scripts\dev.ps1
.EXAMPLE
  .\scripts\dev.ps1 -Frontend
#>
[CmdletBinding()]
param(
    [switch]$Backend,
    [switch]$Frontend
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Green }
function Info($msg) { Write-Host "    $msg" }
function Warn($msg) { Write-Host " !! $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host " !! $msg" -ForegroundColor Red; exit 1 }

$RunBackend = -not $Frontend
$RunFrontend = -not $Backend

$VPy = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VPy)) { Fail "backend\.venv not found. Run .\scripts\setup.ps1 first." }

$jobs = @()

if ($RunBackend) {
    $mainPy = Join-Path $Root "backend\app\main.py"
    if (-not (Test-Path $mainPy)) {
        Warn "backend\app\main.py does not exist yet in this checkout (owned by the API"
        Warn "integration stream - see docs\BUILD_STATUS.md for current status)."
        Info "The engines/services underneath it already work standalone. Verify with:"
        Info ""
        Info "  cd backend; ..\backend\.venv\Scripts\python.exe -c `"" +
             "from app.services.catalog import get_catalog; " +
             "from app.services.graph_builder import populate_graph_store; " +
             "from app.adapters.graph.factory import get_graph_store; " +
             "from app.engines.diff_engine import SchemaDiffEngine; " +
             "from app.engines.impact_engine import ImpactEngine; " +
             "from app.engines.risk_engine import RiskEngine; " +
             "from app.engines.gate import DeploymentGateEngine; " +
             "cat = get_catalog(); store = get_graph_store(); populate_graph_store(store, cat); " +
             "diff = SchemaDiffEngine().diff(cat.version('v1'), cat.version('v2')); " +
             "imp = ImpactEngine(store, cat).analyse(diff); " +
             "risk = RiskEngine().assess(diff, imp, cat); " +
             "gate = DeploymentGateEngine().evaluate(risk, diff, imp); " +
             "print(risk.score, risk.level.value, gate.decision.value, len(imp))`""
        Info ""
        if ($Backend) { Fail "Nothing to run: -Backend requested but app\main.py is missing." }
        Warn "Skipping the backend server; starting the frontend only."
        $RunBackend = $false
    }
}

if ($RunBackend) {
    Step "Backend  ->  http://localhost:8000  (docs at /api/docs, health at /health)"
    $jobs += Start-Job -Name "backend" -ScriptBlock {
        param($BackendDir, $VPy)
        Set-Location $BackendDir
        & $VPy -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
    } -ArgumentList (Join-Path $Root "backend"), $VPy
}

if ($RunFrontend) {
    $nodeModules = Join-Path $Root "frontend\node_modules"
    if (-not (Test-Path $nodeModules)) { Fail "frontend\node_modules not found. Run .\scripts\setup.ps1 first." }
    Step "Frontend ->  http://localhost:5173"
    $jobs += Start-Job -Name "frontend" -ScriptBlock {
        param($FrontendDir)
        Set-Location $FrontendDir
        npm run dev
    } -ArgumentList (Join-Path $Root "frontend")
}

if ($jobs.Count -eq 0) { Fail "Nothing started." }

Info ""
Info "Press Ctrl+C to stop."
try {
    while ($true) {
        Receive-Job -Job $jobs | ForEach-Object { Write-Host $_ }
        Start-Sleep -Milliseconds 500
        if (($jobs | Where-Object { $_.State -eq "Running" }).Count -eq 0) { break }
    }
} finally {
    $jobs | Stop-Job -ErrorAction SilentlyContinue
    $jobs | Remove-Job -Force -ErrorAction SilentlyContinue
}
