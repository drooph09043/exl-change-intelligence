# Setup

Two install paths. Path 1 is what gets demoed and needs nothing but Python and
Node. Path 2 stands up the production-shaped infrastructure (Postgres, Neo4j,
Redis) behind Docker.

## Prerequisites

| Tool | Version | Needed for |
|---|---|---|
| Python | 3.11+ | Backend. `backend/app/core/config.py` and every engine target 3.11+ syntax. |
| Node.js | 18+ | Frontend (Vite 5, TypeScript 5, React 18). |
| npm | ships with Node | Frontend package management. |
| Git Bash, WSL, or a POSIX shell | — | To run the `.sh` scripts. PowerShell users: use the `.ps1` equivalents in `scripts/` instead — no POSIX shell required. |
| Docker + Docker Compose | recent | Only for Path 2 (Postgres/Neo4j/Redis). Not required for Path 1. |

Nothing else. No database server, no Neo4j instance, and no LLM API key are
required to run the platform's core analysis (`README.md` shows the exact
verification command).

## Path 1 — zero infrastructure

This is the default and the one used for the demo: SQLite (a file created on
first run), an in-memory lineage graph rebuilt from `metadata/` at startup, and
an offline deterministic "LLM" that needs no key, no network and no spend.

**Windows (PowerShell):**
```powershell
.\scripts\setup.ps1       # backend venv + frontend node_modules, copies .env
.\scripts\seed.ps1        # generates synthetic CSVs, verifies the lineage graph
.\scripts\dev.ps1         # backend :8000 (if app/main.py exists), frontend :5173
.\scripts\test.ps1        # pytest + ruff + mypy + tsc + eslint
```

**macOS / Linux / Git Bash:**
```bash
./scripts/setup.sh
./scripts/seed.sh
./scripts/dev.sh
./scripts/test.sh
# equivalently: make setup && make seed && make dev && make test
```

`setup` creates `backend/.venv`, installs `backend/requirements.txt` (add
`--dev` / `-Dev` to also install `requirements-dev.txt` — pytest, ruff, mypy),
copies `.env.example` to `.env` if one doesn't already exist, installs
`frontend/node_modules`, and finally **verifies the install** by loading the
catalog and building the lineage graph in a subprocess — if that step fails,
your dependencies did not install correctly, not the application code.

`seed` regenerates `seed/data/*.csv` via
`backend/scripts/generate_synthetic_data.py` (deterministic under `--seed`,
default 42) and rebuilds the graph as a sanity check. It also seeds demo
users/deployment history via `app/db/seed/demo_seed.py` if that module is
present in your checkout; if not, it says so and continues — the synthetic
data and lineage graph are unaffected.

`dev` starts uvicorn and the Vite dev server. **If `backend/app/main.py` does
not exist yet** in your checkout (it is owned by a parallel workstream — check
`docs/BUILD_STATUS.md`), the script tells you plainly and prints the
engine-level verification command from `README.md` instead of failing
silently or pretending a server started.

## Path 2 — full infrastructure (Docker)

Use this to show the production deployment topology, or to exercise the
Neo4j `GraphStore` adapter behind the identical port the in-memory adapter
implements.

```bash
cp .env.example .env      # optional — every variable has a working default
docker compose up --build
```

Brings up, with health-checked startup ordering: `postgres:16-alpine`,
`neo4j:5.26-community` (APOC enabled), `redis:7-alpine`, the FastAPI backend,
and the built SPA served by nginx.

| Service | URL | Credentials |
|---|---|---|
| Frontend | http://localhost:5173 | — |
| Backend | http://localhost:8000 | — |
| Health | http://localhost:8000/health | — |
| Neo4j Browser | http://localhost:7474 | `neo4j` / `exl_password` |
| Postgres | `localhost:5432`, db `exl_cip` | `exl` / `exl_password` |

See `docker/README.md` for the container topology and the reasoning behind
each healthcheck. `make docker-up` / `make docker-down` / `make
docker-down-clean` wrap the compose commands; `scripts/demo-reset.sh -Docker`
/ `scripts/demo-reset.ps1 -Docker` also tear down and recreate the compose
volumes.

## Database migrations

Fresh SQLite installs (Path 1, the default) need nothing here: `init_db()`
still calls `Base.metadata.create_all()` on first run, unchanged. Postgres
deployments (Path 2, or any real staging/production environment) should run
Alembic instead:

```bash
make migrate                    # equivalently: ./scripts/migrate.sh
# or, for a new migration after changing a model in backend/app/db/models/:
cd backend && alembic revision --autogenerate -m "describe the change"
```

`backend/migrations/env.py` always resolves the database URL from
`get_settings().database_url` — the same setting the running app uses — so
there is nothing extra to configure; `alembic.ini`'s `sqlalchemy.url` is a
placeholder that env.py overwrites. See `backend/migrations/README`.

## Configuration

Every setting is a field of `Settings` in `backend/app/core/config.py`, read
from environment variables or a `.env` file at the repository root (or
`backend/.env`) — see `.env.example` for the full annotated list, including
the six risk weights, the gate thresholds, and every LLM/graph/database
option. **A variable name that isn't a field of `Settings` is silently
ignored** (`extra="ignore"`), so a typo in `.env` fails quietly; check
spelling against `config.py` if a setting doesn't seem to apply.

## Troubleshooting

**Port already in use (5173 or 8000).**
Something else is bound to the port. Either stop it, or override:
`./scripts/dev.sh` respects `PORT` for the backend if you export it before
running (uvicorn reads it via `settings.port`); for the frontend, run
`cd frontend && npm run dev -- --port 5174`. In Docker, override
`BACKEND_PORT` / `FRONTEND_PORT` / `NEO4J_HTTP_PORT` / `NEO4J_BOLT_PORT` /
`POSTGRES_PORT` in `.env` — see `docker-compose.yml`.

**`ModuleNotFoundError: No module named 'faker'` (or any other dependency).**
The venv wasn't created, or dependencies weren't installed into it. Re-run
`./scripts/setup.sh` (or `.ps1`). If you're invoking Python directly, make
sure you're using `backend/.venv/Scripts/python.exe` (Windows) or
`backend/.venv/bin/python` (macOS/Linux), not a system Python.

**No OpenAI (or Azure/Anthropic) key, and that's fine.**
`LLM_PROVIDER=offline` is the default and needs no key. `settings.llm_enabled`
is computed from whichever provider is selected: for `openai` it requires
`OPENAI_API_KEY`, for `azure_openai` it requires both
`AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY`, for `anthropic` it
requires `ANTHROPIC_API_KEY`. Missing the relevant key does not error — the
platform falls back to the offline provider and marks every response
`is_offline: true`. Numbers, SQL and asset lists are identical either way (see
`docs/ARCHITECTURE.md` §3.2); only prose quality changes.

**Neo4j runs out of memory / the compose stack seems wedged.**
`docker-compose.yml` caps the Neo4j heap at 512m–1G and page cache at 512m —
deliberately small, because 236 nodes / 691 edges is a tiny graph and a
default Neo4j image will otherwise reserve several GB, which is the most
common cause of a laptop-wedged demo. If Neo4j still won't start, check
`docker compose logs neo4j`; if you don't need to demo the Neo4j adapter
specifically, set `GRAPH_BACKEND=memory` in `.env` even inside the compose
stack — the backend never requires Neo4j to be reachable in that mode.

**Neo4j configured but unreachable.**
`app/adapters/graph/factory.py` catches the connection failure, logs it, and
falls back to the in-memory `GraphStore` rather than refusing to boot. Check
backend logs for the fallback message if lineage queries look emptier than
expected — it usually means Neo4j never became healthy.

**Windows-specific notes.**
- Use the `.ps1` scripts (`scripts/setup.ps1`, `scripts/dev.ps1`, etc.); the
  `.sh` scripts need Git Bash or WSL.
- `scripts/setup.sh` (bash) auto-detects the Windows venv layout
  (`backend\.venv\Scripts\python.exe`) when run from Git Bash; the `.ps1`
  scripts use this layout directly.
- Long path issues are rare with this repo, but if `npm ci` fails with a path
  length error, enable long paths
  (`git config --system core.longpaths true`, and the Windows
  `LongPathsEnabled` policy) or clone closer to the drive root.
- PowerShell execution policy may block running local scripts. If
  `.\scripts\dev.ps1` is refused, run PowerShell as your normal user and
  execute `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or
  invoke via `powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1`.
- Docker Desktop must be running (with the WSL2 backend, on modern Windows)
  before `docker compose up`.

**Backend server won't start with `uvicorn app.main:app`.**
Check `docs/BUILD_STATUS.md` — `app/main.py` and the router that wires the
individual endpoint modules together are, as of this writing, still being
completed by a parallel workstream. Everything under it (catalog, graph,
diff/impact/risk/gate engines, migration generator) works standalone; see the
verification command in `README.md`.

**Tests fail with `pytest: command not found`.**
Install the dev extras: `./scripts/setup.sh --dev` or
`.\scripts\setup.ps1 -Dev`. `scripts/test.sh` / `.ps1` detect a missing
`pytest`/`ruff`/`mypy` and skip that check with a warning rather than failing
the whole run, but you'll want them installed to get real signal.
