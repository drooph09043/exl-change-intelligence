<#
.SYNOPSIS
  Reset the demo to a clean, reproducible state.

.PARAMETER Docker
  Also reset the docker-compose volumes (docker compose down -v).

.EXAMPLE
  .\scripts\demo-reset.ps1
.EXAMPLE
  .\scripts\demo-reset.ps1 -Docker
#>
[CmdletBinding()]
param(
    [switch]$Docker
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Green }
function Info($msg) { Write-Host "    $msg" }
function Warn($msg) { Write-Host " !! $msg" -ForegroundColor Yellow }

Step "Removing local SQLite database"
$DbFile = Join-Path $Root "seed\exl_cip.db"
if (Test-Path $DbFile) {
    Remove-Item -Force $DbFile
    Remove-Item -Force "$DbFile-journal" -ErrorAction SilentlyContinue
    Info "Deleted $DbFile"
} else {
    Info "No local database file found; nothing to remove."
}

Step "Regenerating synthetic data (seed=42, the demo default)"
& (Join-Path $Root "scripts\seed.ps1") -Seed 42 -Force

if ($Docker) {
    Step "Resetting docker-compose volumes"
    $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
    if ($dockerCmd) {
        docker compose down -v
        Info "Volumes removed. Run 'docker compose up --build' to start clean."
    } else {
        Warn "docker not found on PATH; skipping -Docker step."
    }
}

Step "Demo reset complete"
Info "Run .\scripts\dev.ps1 (or 'make dev') to start the platform."
