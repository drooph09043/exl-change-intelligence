#!/usr/bin/env bash
# =============================================================================
# One-time setup for the EXL Change Intelligence Platform.
#
#   ./scripts/setup.sh              full setup (backend venv + frontend deps)
#   ./scripts/setup.sh --backend    backend only
#   ./scripts/setup.sh --frontend   frontend only
#   ./scripts/setup.sh --dev        also install requirements-dev.txt
#
# Creates backend/.venv, installs pinned dependencies, copies .env.example to
# .env if absent, and verifies the catalog and lineage graph actually load.
# Requires no database, no Neo4j and no API key.
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Colours, suppressed when not writing to a terminal.
if [ -t 1 ]; then
  BOLD=$'\033[1m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; RED=$'\033[31m'; DIM=$'\033[2m'; OFF=$'\033[0m'
else
  BOLD=""; GREEN=""; YELLOW=""; RED=""; DIM=""; OFF=""
fi
step() { printf '\n%s==>%s %s%s%s\n' "$GREEN" "$OFF" "$BOLD" "$1" "$OFF"; }
info() { printf '    %s\n' "$1"; }
warn() { printf '%s !! %s%s\n' "$YELLOW" "$1" "$OFF"; }
fail() { printf '%s !! %s%s\n' "$RED" "$1" "$OFF" >&2; exit 1; }

DO_BACKEND=1
DO_FRONTEND=1
DO_DEV=0
for arg in "$@"; do
  case "$arg" in
    --backend)  DO_FRONTEND=0 ;;
    --frontend) DO_BACKEND=0 ;;
    --dev)      DO_DEV=1 ;;
    -h|--help)  sed -n '2,14p' "$0"; exit 0 ;;
    *)          fail "Unknown option: $arg" ;;
  esac
done

VENV="$ROOT/backend/.venv"
# git bash on Windows gets a Scripts/ layout from the Windows python launcher.
if [ -x "$VENV/Scripts/python.exe" ]; then
  VPY="$VENV/Scripts/python.exe"
else
  VPY="$VENV/bin/python"
fi

printf '%s\n' "${BOLD}EXL Change Intelligence Platform — setup${OFF}"
printf '%s\n' "${DIM}$ROOT${OFF}"

# --------------------------------------------------------------------------- #
# Environment file
# --------------------------------------------------------------------------- #
step "Environment file"
if [ -f .env ]; then
  info ".env already exists — left untouched."
else
  cp .env.example .env
  info "Created .env from .env.example (zero-infra defaults: SQLite + in-memory graph + offline LLM)."
fi

# --------------------------------------------------------------------------- #
# Backend
# --------------------------------------------------------------------------- #
if [ "$DO_BACKEND" = "1" ]; then
  step "Backend: Python"

  PY=""
  for candidate in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
        PY="$candidate"; break
      fi
    fi
  done
  [ -n "$PY" ] || fail "Python 3.11+ not found on PATH. Install it and re-run."
  info "Using $($PY --version) at $(command -v "$PY")"

  step "Backend: virtual environment"
  if [ -x "$VPY" ]; then
    info "Reusing existing venv at backend/.venv"
  else
    "$PY" -m venv "$VENV"
    if [ -x "$VENV/Scripts/python.exe" ]; then VPY="$VENV/Scripts/python.exe"; else VPY="$VENV/bin/python"; fi
    info "Created backend/.venv"
  fi

  step "Backend: dependencies"
  "$VPY" -m pip install --quiet --upgrade pip setuptools wheel
  if [ "$DO_DEV" = "1" ]; then
    info "Installing requirements-dev.txt (includes requirements.txt) — a minute or two on a cold cache."
    "$VPY" -m pip install --quiet -r backend/requirements-dev.txt
  else
    info "Installing requirements.txt — a minute or two on a cold cache."
    "$VPY" -m pip install --quiet -r backend/requirements.txt
  fi
  info "Dependencies installed."

  # ------------------------------------------------------------------------- #
  # Verification — proves the install works without any infrastructure.
  # ------------------------------------------------------------------------- #
  step "Backend: verifying catalog and lineage graph"
  ( cd "$ROOT/backend" && "$VPY" - <<'PYEOF'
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
    raise SystemExit("Catalog has unresolved references — lineage would be incomplete.")
PYEOF
  ) || fail "Verification failed. The dependencies installed but the catalog did not load."
  info "Backend verified."
fi

# --------------------------------------------------------------------------- #
# Frontend
# --------------------------------------------------------------------------- #
if [ "$DO_FRONTEND" = "1" ]; then
  step "Frontend: Node"
  command -v node >/dev/null 2>&1 || fail "Node.js 18+ not found on PATH."
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
  [ "$NODE_MAJOR" -ge 18 ] || fail "Node 18+ required; found $(node --version)."
  info "Using node $(node --version), npm $(npm --version)"

  step "Frontend: dependencies"
  if [ -f frontend/package-lock.json ]; then
    ( cd frontend && npm ci --no-audit --no-fund )
  else
    warn "No package-lock.json — falling back to 'npm install'."
    ( cd frontend && npm install --no-audit --no-fund )
  fi
  info "node_modules ready."
fi

# --------------------------------------------------------------------------- #
step "Setup complete"
cat <<EOF

  Next:
    ./scripts/seed.sh       generate synthetic data and seed the demo database
    ./scripts/dev.sh        run backend (:8000) and frontend (:5173)
    ./scripts/test.sh       lint, typecheck and test everything

  Demo logins: admin/admin123 · engineer/engineer123 · analyst/analyst123
  No database, Neo4j or API key is required for any of the above.

EOF
