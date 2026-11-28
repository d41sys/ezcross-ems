# 0007. ezc-server Agent Host and WebSocket Ticket Handshake

ezcross-ems runs agent sessions in a dedicated Bun service (`ezc-server`) reached over WebSocket with `ezc-wire` frames. Browser identity is a single-use, Redis-backed ticket issued by FastAPI and redeemed by ezc-server; one `AgentSession` is kept per user across reconnects.

## Context

The harness packages (`ezc-ai`, `ezc-core`, `ezc-harness`, `ezc-wire`) implement the agent loop offline from the Next.js drawer. The drawer cannot hold long-running model turns in the browser, and the FastAPI process should not own the Bun/TypeScript loop. omp's `modes/rpc` shows the host shape (events → frames, prompt/approval/abort dispatch, session settle) for a single local process; EMS needs the same semantics for many concurrent users behind JWT auth.

We considered three approaches:

1. *Agent loop inside FastAPI (Python)*: rewrite tools and the loop in Python. (Rejected: duplicates the Bun harness and breaks the omp-aligned package split already shipping in `harness/`.)
2. *Browser talks to FastAPI SSE, FastAPI shells out to a CLI per turn*: (Rejected: process-per-turn is slow, abort/approval are awkward, and session continuity is lost.)
3. *Dedicated `ezc-server` WebSocket host + ticket handshake*: browser gets a 60s single-use ticket from FastAPI, opens WS to ezc-server, sends `hello{proto,ticket}`; server redeems the ticket with a shared secret and binds the socket to a per-user `AgentSession`. (Adopted.)

## Decision

- **New service `ezc-server`** (`@ezcross/ezc-server` in the Bun workspace): `Bun.serve` WebSocket host. Env: `EZC_PORT`, `EZC_BACKEND_URL`, `EZC_SERVER_SECRET`, `EZC_MODEL` (default `anthropic/claude-sonnet-4-5`). API keys only via `ezc-ai` AuthStorage (env / Keychain / auth.json). `EZC_DEV_REDEEM=1` accepts ticket `dev` for local smoke and is refused when `NODE_ENV=production`.
- **Ticket handshake**: `POST /api/v1/agent/ws-ticket` (JWT user) stores a single-use ticket in Redis (TTL 60s, no in-memory fallback). `POST /api/v1/agent/ws-ticket/{ticket}/redeem` is protected by header `X-EZC-Server-Secret` and returns `{user_id, email, access_token}` minted with the existing auth service. Frontend `openAgentSocket()` issues the ticket via `lib/api` and opens the socket; it is not wired into the drawer store yet.
- **One session per user**: the first connection lazily creates an `AgentSession` with EMS forecast tools pointed at the backend using the redeemed token. A second connection of the same user attaches to the same session and receives the same event fan-out. Disconnect does not kill a running session; `abort` does.
- **Wire**: additive `hello.ticket?: string` on `ezc-wire` ClientFrame. Host streams `HostFrame`s for agent/session events; client `prompt` / `steer` / `followUp` / `abort` / `approve` / `deny` dispatch to the session. Invalid frames yield `error` and leave the connection open.
- **Compose**: `ezc-server` is added to `docker-compose.yml` as a Bun service with env wiring; existing services are unchanged.

## Consequences

- The drawer can stream live agent events without holding the model loop in the browser or in FastAPI.
- Ticket redeem is a hard trust boundary: only processes that know `EZC_SERVER_SECRET` can mint user JWTs from tickets; tickets are single-use and short-lived.
- Session files live on the ezc-server host (`~/.ezcross-agent/sessions` by default); multi-replica sticky routing or shared storage is required before horizontal scale-out.
- omp RPC features not needed for EMS (subagents, goal, live voice, btw, protocol v2 chunking) are not implemented; departures stay listed in `docs/research/harness-architecture.md` §4.
