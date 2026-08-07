# syntax=docker/dockerfile:1
#
# EXL Change Intelligence Platform — API image.
#
# Build context is the REPOSITORY ROOT, not backend/, because the running app
# reads `metadata/` and writes `seed/` (both resolved relative to PROJECT_ROOT
# in app/core/config.py). Build with:
#
#     docker build -f docker/backend.Dockerfile -t exl-cip-backend .
#
FROM python:3.11-slim AS runtime

# PYTHONUNBUFFERED keeps uvicorn logs flowing to `docker logs` in real time.
# PIP_NO_CACHE_DIR keeps the layer small; there is no second install to warm.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/backend

# curl is used by the HEALTHCHECK below; libpq5 is the runtime half of
# psycopg2-binary. build-essential is deliberately absent — every pinned wheel
# in requirements.txt has a manylinux build, so nothing needs compiling.
RUN apt-get update \
 && apt-get install --no-install-recommends -y curl libpq5 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# --- Dependency layer -------------------------------------------------------
# Copied alone and installed before any source, so editing application code
# reuses this cached layer instead of reinstalling ~30 packages.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# --- Application layer ------------------------------------------------------
COPY backend/ backend/
COPY metadata/ metadata/

# Non-root from here on. `seed/` is created and chowned first because the app
# writes the SQLite database and generated CSVs there when DATABASE_URL is left
# at its default; with Postgres configured the directory is simply unused.
RUN groupadd --system --gid 1001 exl \
 && useradd --system --uid 1001 --gid exl --create-home exl \
 && mkdir -p /app/seed/data \
 && chown -R exl:exl /app

USER exl

EXPOSE 8000

# /health is unauthenticated by contract and reports app/db/graph/llm state, so
# it is a genuine readiness signal rather than a liveness ping. start-period
# covers the bootstrap (catalog load, graph build, demo seed, baseline report).
HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=5 \
    CMD curl --fail --silent http://localhost:8000/health || exit 1

WORKDIR /app/backend

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
