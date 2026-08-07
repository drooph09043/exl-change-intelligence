# Container topology

Everything in this directory supports the **optional** full-infrastructure path.
The demo does not need it: the default run is SQLite + an in-memory lineage
graph + the offline deterministic LLM, started with `make dev` or
`scripts/dev.ps1`. Reach for compose when you want to show the production
deployment shape, or to exercise the Neo4j adapter behind the `GraphStore` port.

## Files

| File | Role |
|---|---|
| `backend.Dockerfile` | `python:3.11-slim`, non-root `exl` user, dependency layer cached ahead of source, `HEALTHCHECK` on `/health`. |
| `frontend.Dockerfile` | Stage 1 `node:20-alpine` runs `npm ci && npm run build`; stage 2 `nginx:1.27-alpine` serves `dist/`. The node toolchain never reaches the runtime image. |
| `nginx.conf` | SPA history fallback, `/api` reverse proxy to `backend:8000`, immutable caching for fingerprinted assets, `no-store` on `index.html`. |
| `../docker-compose.yml` | postgres 16 · neo4j 5 (APOC) · redis 7 · backend · frontend. |

## Running

```bash
cp .env.example .env            # optional; every value has a working default
docker compose up --build       # from the repository root
```

| Service | URL | Notes |
|---|---|---|
| Frontend | http://localhost:5173 | nginx; same port as the Vite dev server, so URLs match either way |
| Backend | http://localhost:8000 | published for direct API access and `/api/docs` |
| Health | http://localhost:8000/health | unauthenticated; reports app/db/graph/llm state |
| Neo4j Browser | http://localhost:7474 | `neo4j` / `exl_password` |
| Postgres | `localhost:5432` | `exl` / `exl_password`, database `exl_cip` |

Demo logins: `admin/admin123`, `engineer/engineer123`, `analyst/analyst123`.

## Design decisions worth knowing

**Build context is the repository root, not `backend/` or `frontend/`.** The API
image needs `backend/` *and* `metadata/`, because `app/core/config.py` resolves
`metadata_dir` and `seed_data_dir` relative to the project root. The SPA image
needs `frontend/` and `docker/nginx.conf`. Hence `-f docker/<name>.Dockerfile .`
in every build command.

**The backend waits for real readiness, not for containers to exist.**
`depends_on: condition: service_healthy` on all three datastores. The Postgres
probe passes `-U`/`-d` so it does not succeed against a database initdb has not
finished creating; the Neo4j probe runs an actual Bolt query through
`cypher-shell`, because the HTTP port answers long before the database can serve
queries. The frontend only needs `service_started` — nginx serves the app shell
while the backend bootstraps, and the SPA has loading and error states for that
window.

**Nothing hard-codes a backend hostname in the browser bundle.**
`VITE_API_BASE_URL=/api` is relative; nginx proxies `/api` to the backend
service. Same image runs in any environment, and there is no CORS preflight
because it is all one origin.

**Neo4j memory is capped deliberately.** 236 nodes and 691 edges is a tiny
graph, but Neo4j sizes its heap from host RAM by default and will happily
reserve several GB on a laptop that is simultaneously running a Vite build. The
explicit 1G heap / 512M page cache is the difference between a demo that starts
and one that swaps.

**Both stores degrade rather than block.** If Neo4j is unreachable,
`app/adapters/graph/factory.py` logs and falls back to the in-memory store; if
the LLM provider is missing or erroring, `app/adapters/llm/factory.py` falls back
to the offline analyser and marks every response `is_offline=True`. A dead
container costs you a capability, not the demo.

**Redis is provisioned but unused today.** No setting in `app/core/config.py`
reads it and no code path connects to it. It is in the topology because
analysis-result caching and the async re-analysis queue belong there (see
`docs/FUTURE_WORK.md`), and leaving it out would misrepresent the intended
architecture. Comment the service out for a leaner stack — nothing depends on it.

## Operations

```bash
docker compose ps                        # health of every service
docker compose logs -f backend           # follow API logs
docker compose exec backend python -c "from app.services.bootstrap import bootstrap_platform; print(bootstrap_platform(force=True))"
docker compose exec postgres psql -U exl -d exl_cip -c '\dt'
docker compose down                      # stop, keep data
docker compose down -v                   # stop and wipe volumes (full reset)
```

To run the compose stack on the in-memory graph — useful for isolating whether a
problem is Neo4j's:

```bash
GRAPH_BACKEND=memory docker compose up --build backend frontend
```

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `backend` restarts in a loop | Read `docker compose logs backend`. Bootstrap stages are individually guarded and log `degraded`, so a crash loop is usually the DB URL, not the data. |
| `neo4j` never becomes healthy | Almost always memory. Give Docker Desktop ≥4GB, or set `GRAPH_BACKEND=memory` and drop the dependency. |
| Port already allocated | Override the published port: `BACKEND_PORT=8001 docker compose up`. Every port is a `${VAR:-default}`. |
| SPA loads, all API calls 502 | The backend is still bootstrapping, or is unhealthy. Check `curl localhost:8000/health`. |
| Stale bundle after a frontend change | The build stage is cached on `package*.json` and source; force with `docker compose build --no-cache frontend`. |
