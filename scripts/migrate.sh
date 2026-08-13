#!/usr/bin/env bash
# =============================================================================
# Apply Alembic migrations to whichever database DATABASE_URL/.env points at.
#
#   ./scripts/migrate.sh                 upgrade to head
#   ./scripts/migrate.sh revision -m "x" create a new autogenerate revision
#   ./scripts/migrate.sh <alembic args>   anything else is passed straight to alembic
#
# Fresh SQLite installs don't need this: app/db/session.py:init_db() still
# auto-creates the schema on first run. Run this against Postgres deployments
# (docker compose, staging, production) instead of relying on create_all().
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -t 1 ]; then
  BOLD=$'\033[1m'; GREEN=$'\033[32m'; RED=$'\033[31m'; OFF=$'\033[0m'
else
  BOLD=""; GREEN=""; RED=""; OFF=""
fi
step() { printf '\n%s==>%s %s%s%s\n' "$GREEN" "$OFF" "$BOLD" "$1" "$OFF"; }
fail() { printf '%s !! %s%s\n' "$RED" "$1" "$OFF" >&2; exit 1; }

VENV="$ROOT/backend/.venv"
if [ -x "$VENV/Scripts/python.exe" ]; then VPY="$VENV/Scripts/python.exe"; else VPY="$VENV/bin/python"; fi
[ -x "$VPY" ] || fail "backend/.venv not found. Run ./scripts/setup.sh first."

ARGS=("$@")
[ ${#ARGS[@]} -eq 0 ] && ARGS=("upgrade" "head")

step "alembic ${ARGS[*]}"
( cd "$ROOT/backend" && "$VPY" -m alembic "${ARGS[@]}" )
