<#
.SYNOPSIS
  Generate the synthetic RetailX dataset and seed the demo database.

.PARAMETER Seed
  Random seed for deterministic generation (default 42, the demo default).

.PARAMETER Force
  Re-seed demo users/history even if already present.

.PARAMETER Rows
  Row-count override string, e.g. "customers=500,orders=2000". Passed through
  to generate_synthetic_data.py --rows.

.EXAMPLE
  .\scripts\seed.ps1
.EXAMPLE
  .\scripts\seed.ps1 -Seed 7 -Force
#>
[CmdletBinding()]
param(
    [int]$Seed = 42,
    [switch]$Force,
    [string]$Rows
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Green }
function Info($msg) { Write-Host "    $msg" }
function Warn($msg) { Write-Host " !! $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host " !! $msg" -ForegroundColor Red; exit 1 }

$VPy = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VPy)) { Fail "backend\.venv not found. Run .\scripts\setup.ps1 first." }

Step "Generating synthetic data (seed=$Seed)"
$genArgs = @("backend\scripts\generate_synthetic_data.py", "--seed", $Seed)
if ($Rows) { $genArgs += @("--rows", $Rows) }
& $VPy @genArgs
if ($LASTEXITCODE -ne 0) { Fail "Synthetic data generation failed." }
Info "CSVs written to seed\data\."

Step "Rebuilding catalog + lineage graph (sanity check)"
Push-Location (Join-Path $Root "backend")
try {
    $verify = @'
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store
from app.adapters.graph.factory import get_graph_store

catalog = get_catalog(refresh=True)
stats = populate_graph_store(get_graph_store(), catalog)
print(f"    lineage : {stats['nodes']} nodes, {stats['edges']} edges, "
      f"{stats.get('unresolved', 0)} unresolved refs, {stats.get('orphans', 0)} orphans")
if stats.get("unresolved") or stats.get("orphans"):
    raise SystemExit("Catalog/graph has unresolved references or orphans.")
'@
    $verify | & $VPy -
    if ($LASTEXITCODE -ne 0) { Fail "Catalog/graph verification failed." }
} finally {
    Pop-Location
}

Step "Demo database (users, deployment history, audit log)"
$demoSeedModule = Join-Path $Root "backend\app\db\seed\demo_seed.py"
if (Test-Path $demoSeedModule) {
    $forceFlag = if ($Force) { "True" } else { "False" }
    Push-Location (Join-Path $Root "backend")
    try {
        & $VPy -c "from app.db.session import init_db; from app.db.seed.demo_seed import seed_demo_data; init_db(); result = seed_demo_data(force=$forceFlag); print('    ' + str(result))"
        if ($LASTEXITCODE -ne 0) { Fail "Demo database seeding failed." }
    } finally {
        Pop-Location
    }
} else {
    Warn "app\db\seed\demo_seed.py not present yet in this checkout (owned by the DB"
    Warn "stream - see docs\BUILD_STATUS.md). Skipping user/history seeding; the"
    Warn "synthetic CSVs and lineage graph above are unaffected."
}

Step "Done"
Info "Demo logins (once the DB stream's user seeding is in place):"
Info "  admin/admin123 - engineer/engineer123 - analyst/analyst123"
