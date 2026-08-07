#!/usr/bin/env bash
# =============================================================================
# Run the platform locally: backend (uvicorn) + frontend (vite), zero infra.
#
#   ./scripts/dev.sh              both backend (:8000) and frontend (:5173)
#   ./scripts/dev.sh --backend    backend only
#   ./scripts/dev.sh --frontend   frontend only
#
# Defaults to SQLite + in-memory graph + offline LLM (whatever is in .env, or
# the built-in defaults in backend/app/core/config.py if there is no .env).
# No database, no Neo4j and no API key required.
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -t 1 ]; then
  BOLD=$'\033[1m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; RED=$'\033[31m'; DIM=$'\033[2m'; OFF=$'\033[0m'
else
  BOLD=""; GREEN=""; YELLOW=""; RED=""; DIM=""; OFF=""
fi
step() { printf '\n%s==>%s %s%s%s\n' "$GREEN" "$OFF" "$BOLD" "$1" "$OFF"; }
info() { printf '    %s\n' "$1"; }
warn() { printf '%s !! %s%s\n' "$YELLOW" "$1" "$OFF"; }
fail() { printf '%s !! %s%s\n' "$RED" "$1" "$OFF" >&2; exit 1; }

RUN_BACKEND=1
RUN_FRONTEND=1
for arg in "$@"; do
  case "$arg" in
    --backend)  RUN_FRONTEND=0 ;;
    --frontend) RUN_BACKEND=0 ;;
    -h|--help)  sed -n '2,12p' "$0"; exit 0 ;;
    *)          fail "Unknown option: $arg" ;;
  esac
done

VENV="$ROOT/backend/.venv"
if [ -x "$VENV/Scripts/python.exe" ]; then VPY="$VENV/Scripts/python.exe"; else VPY="$VENV/bin/python"; fi
[ -x "$VPY" ] || fail "backend/.venv not found. Run ./scripts/setup.sh first."

PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do kill "$pid" >/dev/null 2>&1 || true; done
}
trap cleanup EXIT INT TERM

if [ "$RUN_BACKEND" = "1" ]; then
  if [ ! -f "$ROOT/backend/app/main.py" ]; then
    warn "backend/app/main.py does not exist yet in this checkout (owned by the API"
    warn "integration stream — see docs/BUILD_STATUS.md for current status)."
    info "The engines/services underneath it already work standalone. Verify with:"
    info ""
    info "  cd backend && $VPY -c \""
    info "  from app.services.catalog import get_catalog"
    info "  from app.services.graph_builder import populate_graph_store"
    info "  from app.adapters.graph.factory import get_graph_store"
    info "  from app.engines.diff_engine import SchemaDiffEngine"
    info "  from app.engines.impact_engine import ImpactEngine"
    info "  from app.engines.risk_engine import RiskEngine"
    info "  from app.engines.gate import DeploymentGateEngine"
    info "  cat = get_catalog(); store = get_graph_store(); populate_graph_store(store, cat)"
    info "  diff = SchemaDiffEngine().diff(cat.version('v1'), cat.version('v2'))"
    info "  imp = ImpactEngine(store, cat).analyse(diff)"
    info "  risk = RiskEngine().assess(diff, imp, cat)"
    info "  gate = DeploymentGateEngine().evaluate(risk, diff, imp)"
    info "  print(risk.score, risk.level.value, gate.decision.value, len(imp))\""
    info ""
    if [ "$RUN_FRONTEND" = "0" ]; then
      fail "Nothing to run: --backend requested but app/main.py is missing."
    fi
    warn "Skipping the backend server; starting the frontend only."
    RUN_BACKEND=0
  fi
fi

if [ "$RUN_BACKEND" = "1" ]; then
  step "Backend  ->  http://localhost:8000  (docs at /api/docs, health at /health)"
  ( cd "$ROOT/backend" && "$VPY" -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 ) &
  PIDS+=($!)
fi

if [ "$RUN_FRONTEND" = "1" ]; then
  [ -d "$ROOT/frontend/node_modules" ] || fail "frontend/node_modules not found. Run ./scripts/setup.sh first."
  step "Frontend ->  http://localhost:5173"
  ( cd "$ROOT/frontend" && npm run dev ) &
  PIDS+=($!)
fi

if [ ${#PIDS[@]} -eq 0 ]; then
  fail "Nothing started."
fi

info ""
info "Press Ctrl+C to stop."
wait
