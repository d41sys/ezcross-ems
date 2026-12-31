# ezcross-ems

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An energy management system for buildings and energy communities: model a site, forecast its load, optimise its assets, and ask an AI agent about the results. Built at TU/e for energy-flexibility research.

## What is inside

| Folder | Contents |
|---|---|
| `frontend/` | Next.js (App Router) and TypeScript web app |
| `backend/` | FastAPI, SQLAlchemy async, Pydantic v2; PostgreSQL 16, Redis and Celery for long calculations |
| `packages/ezcross-engine/` | Forecasting and optimisation engine |
| `packages/metalearn/` | MetaLearn research code, owned by its authors |
| `harness/` | Agent harness (Bun, TypeScript) |
| `desktop/electron/` | Desktop window |
| `desktop/native/` | Trial of the desktop app in Rust; not the one people use |
| `docs/` | Architecture, decisions (`docs/adr/`) and research notes |

## Run it

Needs Node.js 22.13+ with pnpm, Python 3.12 or 3.13 with [uv](https://docs.astral.sh/uv/), and [Kiri](https://runkiri.com) for the PostgreSQL and Redis containers.

```bash
# 1. Database and queue (ports are only reachable from this computer)
kiri compose up -d postgres redis

# 2. Backend, on http://localhost:8000 (API docs at /docs)
cd backend
cp .env.example .env            # set SECRET_KEY to a random string of 32+ characters
uv sync --extra dev --extra rl
uv run alembic upgrade head
uv run python -m app.seed       # demo user and market data, safe to run again
uv run python -m app.seed_demo  # two demo sites with buildings and assets
uv run uvicorn app.main:app --reload --port 8000 --http h11

# 3. Frontend, on http://localhost:3000 (in a second terminal, from the repo root)
cd frontend
cp .env.example .env.local      # set NEXTAUTH_SECRET to a random string of 32+ characters
pnpm install
pnpm dev
```

Demo login: `demo@digires.eu` / `demo1234`

The browser uses `/api/v1` on the frontend's origin. If FastAPI is not on port 8000, set `API_URL` in the frontend environment before starting `pnpm dev` or running `pnpm build`. Direct API clients can keep calling FastAPI.

### Agent

The agent panel talks to a small server in `harness/`, which needs [Bun](https://bun.sh). The desktop app starts it for you after one `cd harness && bun install`. For the browser version, put the same random `EZC_SERVER_SECRET` in `backend/.env` and in this command:

```bash
cd harness && bun install
EZC_SERVER_SECRET=... bun packages/ezc-server/src/cli.ts
```

Then open the agent panel and choose **Continue with ChatGPT**. The agent runs on your ChatGPT plan through OpenAI's Codex, which is downloaded the first time (about 400 MB; needs Node.js). The login is kept in `~/.ezcross-agent/codex`, apart from a Codex you may already use.

`EZC_MODEL` picks another model:

| `EZC_MODEL` | Uses |
|---|---|
| `codex/default`, `codex/<model>` | Your ChatGPT plan (default) |
| `anthropic/<model>`, `openai/<model>` | An API key in `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`; the choice for a shared server |
| `local/<model>` | A model on your own machine |
| `omp/<vendor>/<model>` | An account [omp](https://omp.sh) is signed in to |
| `claude-code/default`, `claude-code/<model>` | Experimental: the Claude Code you installed and signed in to yourself |

Except with `local/...`, your questions and the tool results go to the company behind the model. `codex`, `omp` and `claude-code` are for your own use on your own computer.

## Data

No measured datasets are included. Forecasting and MetaLearn runs need your own data: upload a CSV in the app, or copy MetaLearn datasets into `packages/metalearn/data/`. Tests that need those files are skipped when they are absent.

## Checks

```bash
cd frontend && pnpm lint && pnpm typecheck && pnpm test
cd backend && uv run ruff check . && uv run mypy app/
cd backend && DATABASE_URL=postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test uv run pytest -q -m "not validation"
cd harness && bun install && bun test && bunx tsc --noEmit
```

Backend tests refuse to run against a database whose name does not end in `_test`.

## More

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the parts fit together
- [CONTEXT.md](CONTEXT.md): domain terms
- [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [SECURITY.md](SECURITY.md)
- [LICENSE](LICENSE): MIT
