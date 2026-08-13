# =============================================================================
# EXL Change Intelligence Platform
#
# Thin wrapper around scripts/*.sh. On Windows without `make` on PATH, call the
# PowerShell scripts directly: scripts\setup.ps1, scripts\dev.ps1, etc. — see
# README.md and docs/SETUP.md.
# =============================================================================

.DEFAULT_GOAL := help
.PHONY: help setup setup-dev seed seed-force dev dev-backend dev-frontend \
        test test-backend test-frontend migrate demo-reset docker-up docker-down \
        docker-down-clean docker-logs clean

help: ## Show this help
	@echo "EXL Change Intelligence Platform"
	@echo ""
	@echo "Zero-infra path (default, no Docker/DB/API key required):"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup: ## Install backend venv + frontend node_modules, copy .env
	./scripts/setup.sh

setup-dev: ## Same as setup, plus dev tooling (pytest, ruff, mypy)
	./scripts/setup.sh --dev

seed: ## Generate synthetic data + seed the demo database (seed=42)
	./scripts/seed.sh

seed-force: ## Same as seed, but re-seed demo users/history even if present
	./scripts/seed.sh --force

dev: ## Run backend (:8000) + frontend (:5173)
	./scripts/dev.sh

dev-backend: ## Run backend only
	./scripts/dev.sh --backend

dev-frontend: ## Run frontend only
	./scripts/dev.sh --frontend

test: ## Lint, typecheck and test everything
	./scripts/test.sh

test-backend: ## Backend tests only (pytest, ruff, mypy)
	./scripts/test.sh --backend

test-frontend: ## Frontend checks only (tsc --noEmit, eslint)
	./scripts/test.sh --frontend

migrate: ## Apply Alembic migrations (alembic upgrade head; SQLite auto-creates tables anyway)
	./scripts/migrate.sh

demo-reset: ## Wipe local DB, regenerate synthetic data with the demo seed
	./scripts/demo-reset.sh

# -----------------------------------------------------------------------------
# Full-infrastructure path (optional — see README.md and docker/README.md)
# -----------------------------------------------------------------------------

docker-up: ## docker compose up --build (postgres, neo4j, redis, backend, frontend)
	docker compose up --build

docker-down: ## Stop the compose stack, keep volumes
	docker compose down

docker-down-clean: ## Stop the compose stack and remove volumes
	docker compose down -v

docker-logs: ## Tail logs from every compose service
	docker compose logs -f

clean: ## Remove local caches and the SQLite demo database (not node_modules/.venv)
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache backend/htmlcov backend/.coverage
	rm -f seed/exl_cip.db seed/exl_cip.db-journal
