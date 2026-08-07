#!/usr/bin/env bash
# =============================================================================
# Lint, typecheck and test everything.
#
#   ./scripts/test.sh              backend tests + frontend typecheck/lint
#   ./scripts/test.sh --backend    backend only (pytest, ruff, mypy)
#   ./scripts/test.sh --frontend   frontend only (tsc --noEmit, eslint)
# =============================================================================
set -uo pipefail   # not -e: we want to run every check and report all failures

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

RUN_BACKEND=1
RUN_FRONTEND=1
for arg in "$@"; do
  case "$arg" in
    --backend)  RUN_FRONTEND=0 ;;
    --frontend) RUN_BACKEND=0 ;;
    -h|--help)  sed -n '2,8p' "$0"; exit 0 ;;
    *)          echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

FAILED=0

VENV="$ROOT/backend/.venv"
if [ -x "$VENV/Scripts/python.exe" ]; then VPY="$VENV/Scripts/python.exe"; else VPY="$VENV/bin/python"; fi

if [ "$RUN_BACKEND" = "1" ]; then
  if [ ! -x "$VPY" ]; then
    warn "backend/.venv not found. Run ./scripts/setup.sh --dev first."
    FAILED=1
  else
    step "Backend: pytest"
    ( cd "$ROOT/backend" && "$VPY" -m pytest -q ) || FAILED=1

    step "Backend: ruff"
    if ( cd "$ROOT/backend" && "$VPY" -m ruff --version ) >/dev/null 2>&1; then
      ( cd "$ROOT/backend" && "$VPY" -m ruff check . ) || FAILED=1
    else
      warn "ruff not installed — run ./scripts/setup.sh --dev to include it. Skipping."
    fi

    step "Backend: mypy"
    if ( cd "$ROOT/backend" && "$VPY" -m mypy --version ) >/dev/null 2>&1; then
      ( cd "$ROOT/backend" && "$VPY" -m mypy app ) || FAILED=1
    else
      warn "mypy not installed — run ./scripts/setup.sh --dev to include it. Skipping."
    fi
  fi
fi

if [ "$RUN_FRONTEND" = "1" ]; then
  if [ ! -d "$ROOT/frontend/node_modules" ]; then
    warn "frontend/node_modules not found. Run ./scripts/setup.sh first."
    FAILED=1
  else
    step "Frontend: typecheck (tsc --noEmit)"
    ( cd "$ROOT/frontend" && npm run typecheck ) || FAILED=1

    step "Frontend: lint (eslint)"
    ( cd "$ROOT/frontend" && npm run lint ) || FAILED=1
  fi
fi

step "Summary"
if [ "$FAILED" = "0" ]; then
  info "All checks passed."
  exit 0
else
  printf '%s !! One or more checks failed. See output above.%s\n' "$RED" "$OFF" >&2
  exit 1
fi
