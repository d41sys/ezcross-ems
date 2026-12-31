# AGENTS.md — ezcross-ems

Single source of project rules for all coding agents (Claude, Codex, Copilot…). `CLAUDE.md` imports this file.

ezcross-ems — TU/e lab EMS: simulation, research archive, knowledge base and AI agent for energy-flexibility research. Independent of DigiRES; it supports DigiRES only as an algorithm provider to the separate IoE platform (repo `ioe-digires`). See `docs/adr/0006-separate-ioe-platform-from-ezcross-ems.md`.
Stack: Next.js App Router + TypeScript | FastAPI + SQLAlchemy async + Pydantic v2 | PostgreSQL 16 + Redis + Celery (heavy 8,760-step calculations).
Layers — backend: `api/v1/endpoints/` → `services/` → `repositories/` → `models/`; frontend: `app/` → `components/` → `lib/api.ts`.

## Commands
```bash
cd frontend && pnpm dev | build | lint | typecheck | test | test:e2e
cd frontend && pnpm exec vitest run --project storybook --maxWorkers 1 <file>.stories.tsx -t "<Story Name>"   # one component in a real browser, no app or Storybook server (--project unit <file> for its unit test)
cd backend && uv sync --extra dev --extra rl          # install (uv.lock)
cd backend && uv run uvicorn app.main:app --reload --port 8000 --http h11
cd backend && uv run alembic upgrade head
cd backend && uv run ruff check . && uv run ruff format . && uv run mypy app/
cd backend && DATABASE_URL=postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test uv run pytest -q -m "not validation"
cd packages/ems-harness && uv sync --extra dev && uv run pytest -q   # EMS agent harness (standalone)
cd harness && bun install && bun test && bunx tsc --noEmit           # agent harness (Pi core, forecasting)
cd desktop/electron && pnpm install && pnpm start                    # desktop window on a production build (pnpm dev: dev server; pnpm test: local smoke test, needs Postgres + Redis)
cd desktop/native && cargo test                                      # trial of the desktop app in Rust; also cargo fmt --check, cargo clippy --all-targets
kiri compose up -d
```
Tests refuse to run against a non-`*_test` database. Prefix `unset DATABASE_URL &&` if a stale shell var points elsewhere.

## Non-negotiable constraints
- Business logic in `services/` only — never in endpoint handlers
- `services/calculations/` must be pure functions: no DB access, dict in / dict out
- No `from sqlalchemy import *`; explicit imports only
- Never manually edit Alembic migration files
- Type hints on all Python functions; Pydantic v2 schemas for all API inputs
- Async/await for all DB operations (SQLAlchemy 2.0 + asyncpg)
- Server Components default; `"use client"` only for state, effects, or browser APIs
- Every dashboard page needs a colocated `loading.tsx`
- All UI must use `@/components/ui` — no raw HTML buttons, cards, inputs, tables, or native `<input type="date">` widgets; follow `DESIGN.md` and `docs/DESIGN-RULES.md` (dot-grid canvas, framed rounded tables, faded scrolling, symmetric insets, DS chart palette, zero button hover underline)
- All frontend API calls via `lib/api.ts` — never hardcode URLs or attach JWT manually
- Demo credentials must stay in the login page: `demo@digires.eu` / `demo1234`
- `packages/metalearn/` is MetaLearn research code owned by its authors: don't reformat it or change its behaviour without them; it is excluded from lint. Its datasets are not shipped in this repo

## Workflow
- Work is tracked in GitHub Issues + the [Roadmap project](https://github.com/users/d41sys/projects/4); branch `<type>/<issue>-<slug>` from `main`, PR into `main` with `Closes #N`. See `CONTRIBUTING.md`.
- Conventional Commit messages and PR titles (checked on the PR). No `Co-Authored-By` trailers.
- CI/CD runs on GitHub Actions only (`.github/workflows/ci.yml`, `release.yml`); `main` requires the `ci` check. No local CI or git hooks: push and read the PR checks.
- Domain language: `CONTEXT.md`; decisions: `docs/adr/`.

## Local-only tooling (gitignored)
`.claude/`, `.agents/`, `.codex/`, `.opencode/`, `memory/`, `.mcp.json`, `graft/` live on each developer's machine. Rules that must apply to everyone belong in this file.

<!-- graft:start -->
## Graft — repo context graph

This repo is indexed in `graft/`: small linked markdown nodes that explain each
system and carry exact file:line spans, kept in sync with the code through git.

For ANY task here — understanding how something works, finding where code lives,
or scoping a change — get context from the graph before grepping or opening
source files. Re-ask freely (it's cheap) and reuse literal identifiers you
already have (symbol, error string, file name) as the query. New to this repo?
Run `graft map` first — a token-budgeted orientation (dir clusters, hubs,
hotspots), no LLM, no key.

- Run `graft ask "<your question>" --source` → ranked nodes with the relevant
  code spans inlined (each hit's ≤8-line crux by default; `--full` for whole
  definitions when the crux isn't enough). Match the tool to the task shape:
  for understanding or editing, the top node IS the answer — cite its
  `covers:` file:line spans and edit straight from `--source`. For
  exhaustive tasks ("every occurrence / every caller of this pattern"), ranked
  results are top-N, not complete — run `graft grep "<literal>"` instead
  (exhaustive over indexed files, grouped by enclosing symbol), falling back
  to raw `grep -rn` only for unindexed files.
- `graft skeleton <file>` → every definition's signature + span, ~10× cheaper
  than reading the file; use it to skim an API surface.
- `graft callers <symbol>` gives precomputed, exact edges — who calls this.
  Add `--direction out` for what it calls, or `--depth N` to walk
  transitively for the full blast radius. For structural questions, skip
  ranking and use this directly.
- Or browse: `graft/INDEX.md` lists every node; follow the links.
- Monorepos and folders of multiple repos rank fairly across sub-projects —
  hits carry `[scope/]` labels naming which one they're from. Narrow with
  `graft ask "<task>" --in <scope>/` once you know where you're working.

If a returned span is truncated ("+N more lines"), open the file at that exact
range before finalizing. Only open source files when a node genuinely lacks a
needed detail, and then at the exact file:line the node points to — never
re-read whole files.

After big code changes, refresh the graph with `graft build` (deterministic,
no API key, $0).
<!-- graft:end -->
