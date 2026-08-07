#!/usr/bin/env bash
# =============================================================================
# Generate the synthetic RetailX dataset and seed the demo database.
#
#   ./scripts/seed.sh                 default seed (42), default row counts
#   ./scripts/seed.sh --seed 7        different deterministic dataset
#   ./scripts/seed.sh --force         re-seed demo users/history even if present
#
# Synthetic CSVs land in seed/data/ (12 tables, ~30k rows total, referentially
# consistent, deterministic for a given --seed). Demo-user/history seeding into
# the database additionally requires app.db.seed.demo_seed, which is owned by
# the DB stream; this script skips that step with a clear message if it is not
# present yet rather than failing.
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

SEED=42
FORCE=0
EXTRA_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --seed)  SEED="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --rows)  EXTRA_ARGS+=("--rows" "$2"); shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) fail "Unknown option: $1" ;;
  esac
done

VENV="$ROOT/backend/.venv"
if [ -x "$VENV/Scripts/python.exe" ]; then VPY="$VENV/Scripts/python.exe"; else VPY="$VENV/bin/python"; fi
[ -x "$VPY" ] || fail "backend/.venv not found. Run ./scripts/setup.sh first."

step "Generating synthetic data (seed=$SEED)"
"$VPY" "$ROOT/backend/scripts/generate_synthetic_data.py" --seed "$SEED" "${EXTRA_ARGS[@]}"
info "CSVs written to seed/data/."

step "Rebuilding catalog + lineage graph (sanity check)"
( cd "$ROOT/backend" && "$VPY" - <<'PYEOF'
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store
from app.adapters.graph.factory import get_graph_store

catalog = get_catalog(refresh=True)
stats = populate_graph_store(get_graph_store(), catalog)
print(f"    lineage : {stats['nodes']} nodes, {stats['edges']} edges, "
      f"{stats.get('unresolved', 0)} unresolved refs, {stats.get('orphans', 0)} orphans")
if stats.get("unresolved") or stats.get("orphans"):
    raise SystemExit("Catalog/graph has unresolved references or orphans.")
PYEOF
) || fail "Catalog/graph verification failed."

step "Demo database (users, deployment history, audit log)"
DEMO_SEED_MODULE="$ROOT/backend/app/db/seed/demo_seed.py"
if [ -f "$DEMO_SEED_MODULE" ]; then
  FORCE_FLAG="False"
  [ "$FORCE" = "1" ] && FORCE_FLAG="True"
  ( cd "$ROOT/backend" && "$VPY" -c "
from app.db.session import init_db
from app.db.seed.demo_seed import seed_demo_data
init_db()
result = seed_demo_data(force=${FORCE_FLAG})
print('    ' + str(result))
" ) || fail "Demo database seeding failed."
else
  warn "app/db/seed/demo_seed.py not present yet in this checkout (owned by the DB"
  warn "stream — see docs/BUILD_STATUS.md). Skipping user/history seeding; the"
  warn "synthetic CSVs and lineage graph above are unaffected."
fi

step "Done"
info "Demo logins (once the DB stream's user seeding is in place):"
info "  admin/admin123 · engineer/engineer123 · analyst/analyst123"
