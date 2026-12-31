#!/usr/bin/env bash
# Runs the main user flows against the real app: production frontend build, backend, worker,
# agent server, PostgreSQL and Redis, on the demo data. Prints one line per flow.
#
#   scripts/smoke.sh                 build, start everything, run every flow, stop everything
#   scripts/smoke.sh -g forecast     only the flows whose name matches (any Playwright option works)
#   scripts/smoke.sh --serve         start the app and leave it open until Ctrl+C
#   SMOKE_BUILD=0 scripts/smoke.sh   reuse the frontend build of the previous run, if it was made for the same ports
#
# Everything is thrown away at the end: own containers, own ports, own upload and model folders.
# Needs Docker, uv, pnpm, Bun and the installs from README.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="${SMOKE_NAME:-ezcross-smoke}"
API_PORT="${SMOKE_API_PORT:-18010}"
WEB_PORT="${SMOKE_WEB_PORT:-18210}"
AGENT_PORT="${SMOKE_AGENT_PORT:-18787}"
MODEL_PORT="${SMOKE_MODEL_PORT:-18434}"
WEB="http://127.0.0.1:$WEB_PORT"
API="http://127.0.0.1:$API_PORT"

for port in "$API_PORT" "$WEB_PORT" "$AGENT_PORT" "$MODEL_PORT"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    echo "Port $port is in use. Stop what runs there or set SMOKE_{API,WEB,AGENT,MODEL}_PORT." >&2
    exit 1
  fi
done

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ezcross-smoke.XXXXXX")"
LOGS="$ROOT/frontend/test-results/smoke-logs"
mkdir -p "$WORK/tmp" "$WORK/uploads" "$WORK/models" "$WORK/sessions" "$LOGS"

GROUPS_STARTED=()
CONTAINERS_STARTED=()
cleanup() {
  trap - EXIT INT TERM
  for pid in ${GROUPS_STARTED[@]+"${GROUPS_STARTED[@]}"}; do kill -- "-$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
  for container in ${CONTAINERS_STARTED[@]+"${CONTAINERS_STARTED[@]}"}; do docker rm -fv "$container" >/dev/null 2>&1 || true; done
  rm -rf "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Each service gets its own process group, so that its children stop with it.
start() {
  local name="$1" dir="$2"
  shift 2
  set -m
  (cd "$dir" && exec "$@") >"$LOGS/$name.log" 2>&1 &
  GROUPS_STARTED+=("$!")
  set +m
}

wait_for() {
  local name="$1" seconds="$2"
  shift 2
  local deadline=$((SECONDS + seconds))
  until "$@" >/dev/null 2>&1; do
    if ((SECONDS > deadline)); then
      echo "$name did not start. Logs: $LOGS" >&2
      exit 1
    fi
    sleep 1
  done
}

echo "Database and Redis…"
docker run -d --name "$NAME-pg" -p 127.0.0.1::5432 -e POSTGRES_USER=digires -e POSTGRES_HOST_AUTH_METHOD=trust \
  -e POSTGRES_DB=digires_smoke_test postgres:16-alpine >/dev/null
CONTAINERS_STARTED+=("$NAME-pg")
docker run -d --name "$NAME-redis" -p 127.0.0.1::6379 redis:7-alpine >/dev/null
CONTAINERS_STARTED+=("$NAME-redis")
# -h: the image's first-run setup answers on the socket only, before the real server is up.
wait_for PostgreSQL 90 docker exec "$NAME-pg" pg_isready -h 127.0.0.1 -U digires -d digires_smoke_test
wait_for Redis 60 docker exec "$NAME-redis" redis-cli ping
PG="$(docker port "$NAME-pg" 5432/tcp | head -1)"
REDIS="$(docker port "$NAME-redis" 6379/tcp | head -1)"

# Exported values win over backend/.env and frontend/.env.local, so nothing here reaches a developer's own data.
export DATABASE_URL="postgresql+asyncpg://digires@$PG/digires_smoke_test"
export REDIS_URL="redis://$REDIS/0"
export SECRET_KEY EZC_SERVER_SECRET AUTH_SECRET
SECRET_KEY="$(openssl rand -hex 32)"
EZC_SERVER_SECRET="$(openssl rand -hex 32)"
AUTH_SECRET="$(openssl rand -hex 32)"
export NEXTAUTH_SECRET="$AUTH_SECRET" AUTH_URL="$WEB" NEXTAUTH_URL="$WEB" AUTH_TRUST_HOST=true
export API_URL="$API" CORS_ORIGINS="[\"$WEB\"]" DEBUG=false
export NEXT_PUBLIC_EZC_SERVER_URL="ws://127.0.0.1:$AGENT_PORT" NEXT_PUBLIC_EZC_WIRE_SOURCE=1
export DIGIRES_UPLOAD_DIR="$WORK/uploads" EZCROSS_MODEL_DIR="$WORK/models"
export AGENT_PROVIDER=disabled OPENAI_API_KEY="" ANTHROPIC_API_KEY=""
unset SMTP_HOST SMTP_USER SMTP_PASSWORD

echo "Migrations and demo data…"
(cd "$ROOT/backend" && uv run --no-sync alembic upgrade head) >"$LOGS/migrate.log" 2>&1 ||
  { tail -20 "$LOGS/migrate.log" >&2; exit 1; }
(cd "$ROOT/backend" && uv run --no-sync python -m app.seed_demo) >"$LOGS/seed.log" 2>&1 ||
  { tail -20 "$LOGS/seed.log" >&2; exit 1; }

# A build keeps the addresses it was made with. Any other build in .next would send the flows, and what they write,
# to the backend it was made for, so only a build that this script made for these addresses is used again.
BUILT_FOR="$ROOT/frontend/.next/smoke-build"
this_build() { echo "$(cat "$ROOT/frontend/.next/BUILD_ID" 2>/dev/null) $API_URL $NEXT_PUBLIC_EZC_SERVER_URL"; }
if [[ "${SMOKE_BUILD:-1}" != 0 || "$(cat "$BUILT_FOR" 2>/dev/null)" != "$(this_build)" ]]; then
  echo "Frontend build…"
  rm -f "$BUILT_FOR"
  (cd "$ROOT/frontend" && pnpm build) >"$LOGS/build.log" 2>&1 || { tail -30 "$LOGS/build.log" >&2; exit 1; }
  this_build >"$BUILT_FOR"
  # The desktop app starts any standalone build it finds; this one points at the throwaway backend.
  rm -rf "$ROOT/frontend/.next/standalone"
fi

echo "Backend, worker, agent server, frontend…"
# TMPDIR: files uploaded to an environment are kept under the system's temporary folder.
start backend "$ROOT/backend" env TMPDIR="$WORK/tmp" \
  uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" --http h11
# The same command as the desktop app (desktop/electron/main.js).
start worker "$ROOT/backend" env TMPDIR="$WORK/tmp" \
  uv run --no-sync python -m celery -A app.tasks.celery_app worker --loglevel=info --concurrency=2
start model "$ROOT" env SMOKE_MODEL_PORT="$MODEL_PORT" bun scripts/smoke-model.ts
start agent "$ROOT/harness/packages/ezc-server" env EZC_MODEL=local/smoke \
  EZC_LOCAL_BASE_URL="http://127.0.0.1:$MODEL_PORT/v1" EZC_BACKEND_URL="$API" EZC_HOSTNAME=127.0.0.1 \
  EZC_PORT="$AGENT_PORT" EZC_SESSION_DIR="$WORK/sessions" bun src/cli.ts
start frontend "$ROOT/frontend" pnpm exec next start --hostname 127.0.0.1 -p "$WEB_PORT"
wait_for Backend 180 curl -fsS "$API/health"
wait_for Frontend 120 curl -fsS "$WEB/auth/login"
wait_for "Agent server" 60 curl -sS "http://127.0.0.1:$AGENT_PORT/"

if [[ "${1:-}" == "--serve" ]]; then
  echo "Open $WEB (demo@digires.eu / demo1234). Backend: $API. Ctrl+C stops everything."
  wait
  exit
fi

cd "$ROOT/frontend"
status=0
E2E_BASE_URL="$WEB" E2E_API_URL="$API" SMOKE_PG_CONTAINER="$NAME-pg" \
  pnpm exec playwright test main-flows auth full-flow planner-core-journeys --workers=1 --retries=0 \
  --reporter=list,./e2e/flow-table-reporter.ts --output=test-results/smoke "$@" || status=$?
echo "Logs: $LOGS"
exit "$status"
