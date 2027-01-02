.PHONY: help dev-up dev-down lab-up lab-down lab-check lab-logs backend-install frontend-install lint test build dep-graph-fe dep-graph-be bundle-analyze dead-code worker

help:
	@echo "DigiRES — common development targets"
	@echo ""
	@echo "  make dev-up            Start postgres + redis (kiri compose)"
	@echo "  make dev-down          Stop dev containers"
	@echo "  make lab-up            Start full lab server stack behind sign-in gateway"
	@echo "  make lab-down          Stop lab server containers (keeps lab volumes)"
	@echo "  make lab-check         Validate deploy/lab/.env.lab without starting containers"
	@echo "  make lab-logs          Follow lab server container logs"
	@echo "  make backend-install   Install backend dependencies (including dev)"
	@echo "  make frontend-install  Install frontend dependencies"
	@echo "  make lint              Run ruff + eslint"
	@echo "  make test              Run backend + frontend unit tests"
	@echo "  make build             Build frontend production bundle"
	@echo "  make dep-graph-fe      Check frontend dependency graph (depcruise)"
	@echo "  make dep-graph-be      Visualise backend module graph (pydeps)"
	@echo "  make bundle-analyze    Build frontend with bundle analyser enabled"
	@echo "  make dead-code         Scan backend for dead code (vulture)"
	@echo "  make worker            Run Celery worker and scheduler with auto-reload on code changes"

dev-up:
	kiri compose up -d

dev-down:
	kiri compose down

lab-up:
	./deploy/lab/start-lab.sh

lab-check:
	./deploy/lab/start-lab.sh --check

lab-down:
	docker compose -f compose.lab.yml --env-file deploy/lab/.env.lab down

lab-logs:
	docker compose -f compose.lab.yml --env-file deploy/lab/.env.lab logs -f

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
# --beat: this worker also starts the saved schedules when they are due.
# DATABASE_URL is unset so pydantic settings read the concrete value from .env.
worker:
	cd backend && unset DATABASE_URL && .venv/bin/python -m watchfiles \
		--filter python \
		".venv/bin/celery -A app.tasks.celery_app worker --beat --loglevel=info" \
		app ../packages/ezcross-engine/ezcross_engine
