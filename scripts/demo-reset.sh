#!/usr/bin/env bash
# =============================================================================
# Reset the demo to a clean, reproducible state.
#
#   ./scripts/demo-reset.sh            reset the zero-infra (SQLite) demo
#   ./scripts/demo-reset.sh --docker   also reset the docker-compose volumes
#
# Deletes the local SQLite database and re-seeds it, and regenerates the
# synthetic CSVs with the default seed so the v1 -> v2 walkthrough in
# docs/DEMO_SCRIPT.md produces the same numbers every time.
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

DO_DOCKER=0
for arg in "$@"; do
  case "$arg" in
    --docker) DO_DOCKER=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

step "Removing local SQLite database"
DB_FILE="$ROOT/seed/exl_cip.db"
if [ -f "$DB_FILE" ]; then
  rm -f "$DB_FILE" "$DB_FILE-journal"
  info "Deleted $DB_FILE"
else
  info "No local database file found; nothing to remove."
fi

step "Regenerating synthetic data (seed=42, the demo default)"
"$ROOT/scripts/seed.sh" --seed 42 --force

if [ "$DO_DOCKER" = "1" ]; then
  step "Resetting docker-compose volumes"
  if command -v docker >/dev/null 2>&1; then
    ( cd "$ROOT" && docker compose down -v )
    info "Volumes removed. Run 'docker compose up --build' to start clean."
  else
    warn "docker not found on PATH; skipping --docker step."
  fi
fi

step "Demo reset complete"
info "Run ./scripts/dev.sh (or 'make dev') to start the platform."
