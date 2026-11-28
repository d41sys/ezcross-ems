.PHONY: help dev-up dev-down backend-install frontend-install lint test build dep-graph-fe dep-graph-be bundle-analyze dead-code worker

help:
	@echo "DigiRES — common development targets"
	@echo ""
	@echo "  make dev-up            Start postgres + redis (docker compose)"
	@echo "  make dev-down          Stop dev containers"
	@echo "  make backend-install   Install backend dependencies (including dev)"
	@echo "  make frontend-install  Install frontend dependencies"
	@echo "  make lint              Run ruff + eslint"
	@echo "  make test              Run backend + frontend unit tests"
	@echo "  make build             Build frontend production bundle"
	@echo "  make dep-graph-fe      Check frontend dependency graph (depcruise)"
	@echo "  make dep-graph-be      Visualise backend module graph (pydeps)"
	@echo "  make bundle-analyze    Build frontend with bundle analyser enabled"
	@echo "  make dead-code         Scan backend for dead code (vulture)"
	@echo "  make worker            Run Celery worker with auto-reload on code changes"

dev-up:
	docker compose up -d

dev-down:
	docker compose down

backend-install:
	cd backend && pip install -e ".[dev]" && pip install "redis[asyncio]>=5.0" "slowapi>=0.1.9" "reportlab>=4.0"

frontend-install:
	cd frontend && pnpm install

lint:
	cd backend && ruff check . && ruff format --check .
	cd frontend && pnpm lint

test:
	cd backend && unset DATABASE_URL && .venv/bin/pytest --tb=short -q
	cd frontend && pnpm test -- --run

build:
	cd frontend && pnpm build

dep-graph-fe:
	cd frontend && pnpm depcruise

dep-graph-be:
	cd backend && .venv/bin/pydeps app --max-bacon 3 --no-show --pylib-all || true

bundle-analyze:
	cd frontend && ANALYZE=true pnpm build

dead-code:
	cd backend && .venv/bin/vulture app/ --min-confidence 80 || true

# Run the Celery worker under watchfiles so edits to the backend app or the
# ezcross-engine package auto-restart the worker (no more stale bytecode).
# DATABASE_URL is unset so pydantic settings read the concrete value from .env.
worker:
	cd backend && unset DATABASE_URL && .venv/bin/python -m watchfiles \
		--filter python \
		".venv/bin/celery -A app.tasks.celery_app worker --loglevel=info" \
		app ../packages/ezcross-engine/ezcross_engine
