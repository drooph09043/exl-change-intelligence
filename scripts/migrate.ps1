<#
.SYNOPSIS
  Apply Alembic migrations to whichever database DATABASE_URL/.env points at.

.DESCRIPTION
  Fresh SQLite installs don't need this: app/db/session.py:init_db() still
  auto-creates the schema on first run. Run this against Postgres deployments
  (docker compose, staging, production) instead of relying on create_all().

.EXAMPLE
  .\scripts\migrate.ps1
.EXAMPLE
  .\scripts\migrate.ps1 revision --autogenerate -m "add foo column"
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$AlembicArgs
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Green }
function Fail($msg) { Write-Host " !! $msg" -ForegroundColor Red; exit 1 }

$VPy = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VPy)) { Fail "backend\.venv not found. Run .\scripts\setup.ps1 first." }

if (-not $AlembicArgs -or $AlembicArgs.Count -eq 0) { $AlembicArgs = @("upgrade", "head") }

Step "alembic $($AlembicArgs -join ' ')"
Push-Location (Join-Path $Root "backend")
try {
    & $VPy -m alembic @AlembicArgs
    if ($LASTEXITCODE -ne 0) { Fail "alembic $($AlembicArgs -join ' ') failed." }
} finally {
    Pop-Location
}
