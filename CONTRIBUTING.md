# Contributing to DigiRES EneCross

Thank you for your interest in contributing to EneCross! This document covers the development workflow for the project.

By participating you agree to abide by our [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as described in [SECURITY.md](SECURITY.md).

## Development Setup

### Prerequisites
- Python 3.11+
- Node.js 22.13+ (22.x), 24.x, or 26+ and pnpm 9+
- [Kiri](https://runkiri.com), which runs PostgreSQL and Redis in containers
- Git

### Quick Start

```bash
# Clone and enter the repo
git clone https://github.com/digires/enecross-ems.git
cd enecross-ems

# Start infrastructure
kiri compose up -d

# Backend
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000 --http h11

# Frontend (separate terminal)
cd frontend
pnpm install
pnpm dev
```

## Branches & Workflow

```
feature branch ──PR──▶ dev ──PR──▶ main ──▶ release PR ──▶ vX.Y.Z tag + GHCR images
```

| Branch | Purpose | Rules |
|--------|---------|-------|
| `main` | Released, deployable | PR only, CI green, no force-push |
| `dev` | Integration | required check `ci` (GitHub Actions), no force-push |
| `feat/<issue>-<slug>` | Feature | e.g. `feat/19-algorithm-guide` |
| `fix/<issue>-<slug>` | Bug fix | e.g. `fix/73-forecast-accuracy-test` |
| `chore/`, `ci/`, `docs/`, `refactor/` | Other work | same `<issue>-<slug>` form |

Branch from `dev`. Every branch references a GitHub issue; merged branches are deleted automatically.

## Code Style

### Python (backend)
- Formatter: `ruff format .`
- Linter: `ruff check .`
- Type checker: `mypy app/`
- Run all: `cd backend && ruff check . && ruff format . && mypy app/`

Key rules:
- Type hints on **all** function signatures
- Pydantic v2 schemas for all API inputs
- Business logic in `services/` only — never in endpoint handlers
- Pure calculations in `services/calculations/` (no DB access)
- Never manually edit Alembic migration files

### TypeScript (frontend)
- Formatter + linter: `pnpm lint`
- Type checker: `pnpm typecheck`
- Server Components by default; `"use client"` only when needed
- Colocate `loading.tsx` and `error.tsx` with every page

## Testing Requirements

Minimum **80% coverage** on all new code. CI enforces a backend floor of 55% (ratchet it up, never down).

```bash
# Backend
cd backend && DATABASE_URL=postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test .venv/bin/pytest --tb=short -q

# Frontend
cd frontend && pnpm test -- --run

# E2E
cd frontend && pnpm test:e2e
```

`pnpm typecheck` checks app/browser code and jsdom unit tests as separate TypeScript projects. Keep Vitest browser declarations out of `tsconfig.unit.json`: browser and jest-dom text matchers accept different arguments. Upgrade Vitest, its browser provider, and coverage together, using a Storybook addon version that supports that Vitest major.

### Test-Driven Development (TDD)
1. Write a failing test first (RED)
2. Implement the minimum code to pass (GREEN)
3. Refactor (IMPROVE)

## Pull Request Process

1. Pick or open an issue (use the Bug / Feature / Task form) on the [Roadmap project](https://github.com/users/d41sys/projects/4). State the result a reviewer should be able to observe.
2. Before implementing changes that are hard to undo, agree on the plan in the issue. For example, settle units, time resolution, and whether old simulation results stay readable before changing their format. For UI changes where the intended interaction is unclear, align on a sketch or screenshot first.
3. Branch from `dev`, write tests first, and implement. Open a PR into `dev` with `Closes #<issue>` and record how you verified the result using the PR template.
4. Push the branch; GitHub Actions runs `.github/workflows/ci.yml` on the PR. Fix every failure; `dev` branch protection requires its `ci` check.
5. Squash-merge feature and fix PRs. For branch synchronization (`main` → `dev`) and milestone promotion (`dev` → `main`), use a merge commit to preserve shared ancestry; squashing would leave the source commits outside the destination's history.

In review, check the riskiest part of the change yourself even if CI and agent review pass. When the same mistake recurs, add a focused regression test or lint rule if it can catch the mistake reliably.

PR title must follow Conventional Commits (the `title` job of the CI workflow checks the PR) — it becomes the squash commit and the CHANGELOG entry:
`feat(forecast): add Wind power model`, `fix(milp): correct SoC boundary constraint`.

## CI/CD

All CI/CD runs on GitHub Actions; nothing runs locally or from git hooks.

| Workflow | When | What it does |
|---------|------|--------------|
| `ci.yml` | Every PR into `dev` or `main` | `backend`: `uv sync --frozen`, pip-audit (warn-only), ruff, mypy (blocking), Alembic, pytest + coverage with Postgres/Redis services. `frontend`: lint, typecheck, audit (warn-only), vitest, Storybook tests, build. `harness`: bun test, tsc. `graph`: import-cycle check, vulture (warn-only). `title`: Conventional Commits PR title. `ci` fails if any of them failed; `dev` requires `ci` |
| `release.yml` | Every push to `main` | Release Please maintains the release PR; once it is merged, tags `vX.Y.Z`, publishes the GitHub release, and pushes backend/frontend images (`:<tag>`, `:<sha>`, `:latest`) to GHCR |
| Dependabot | Weekly | Grouped minor/patch updates per ecosystem; majors separately |

Quarantined tests are listed in the `pytest` step of `ci.yml` and tracked in #73. The stochastic `validation` suite (`pytest -m validation`) runs manually.

## Commit Messages

Follow [Conventional Commits](https://www.conventionalcommits.org/):
```
<type>(<scope>): <description>

[optional body]
```

Types: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`

No `Co-Authored-By` AI attribution trailers.

## Architecture Rules

- `api/v1/endpoints/` → `services/` → `repositories/` → `models/`
- No `from sqlalchemy import *` — explicit imports only
- No hardcoded secrets — use environment variables
- Async/await for all database operations (SQLAlchemy 2.0 + asyncpg)

## Reporting Issues

Open an issue on GitHub with:
- Clear description of the bug or feature request
- Steps to reproduce (for bugs)
- Expected vs actual behavior
- Environment (OS, Python version, Node version)
