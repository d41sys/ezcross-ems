# Spike 206: agent-to-API tool link over MCP

Issue: #206. Code: git tag `spike/206` (the branch `chore/206-agent-tool-link-spike` was deleted after merge). Spike code is throwaway: `spikes/206-agent-tool-link/`, `backend/app/mcp_server.py`, 5 lines in `backend/app/main.py`, and the `mcp` dependency in `backend/pyproject.toml` / `uv.lock`. None of it is meant to be merged; only this document is.

## Question

Can an agent running in another process call one tool offered by the application API, over MCP, authenticated with the user's normal sign-in token, and is a call without a valid token refused?

## Answer

Yes to both. A separate Python process connected to `http://127.0.0.1:8000/mcp/` (Streamable HTTP, MCP protocol `2026-07-28`), sent the JWT from `POST /api/v1/auth/login` as `Authorization: Bearer`, listed one tool and called `list_environments`. The tool ran the same repository function as `GET /api/v1/environments`, for the user named in the token. Five bad-credential cases were refused with HTTP 401 before any tool code ran: no token, garbage token, expired token, wrong signature, and a correctly signed token for a user id that does not exist. A valid token for a second user returned only that user's environment; 40 concurrent calls alternating between the two users never leaked a row across users. A tool call took a median 5.2 to 9.3 ms (three runs) against 4.1 to 4.5 ms for the matching REST call on the same server. Two catches: the official Python client turns the 401 into a generic JSON-RPC `-32603 "Server returned an error response"` and hides the HTTP status, so an agent cannot tell "token expired, log in again" from a server fault without extra work; and the Rust `rmcp` client was not tried.

## Measurements

Machine: Apple M4 Pro, macOS 27.2 (arm64). Python 3.13.12. `mcp` 2.3.0 (+ `mcp-types` 2.3.0), `fastapi` 0.162.0, `starlette` 0.52.1, `uvicorn` 0.54.0, `httpx` 0.28.1. PostgreSQL 16.15 (compose `digires-postgres`, database `digires_test`), Redis 7 (compose `digires-redis`). Server and client on the same machine over loopback.

| What | Result |
|---|---|
| MCP SDK / protocol version | `mcp` 2.3.0, negotiated protocol `2026-07-28` (`Client.protocol_version`), server mode stateless (`stateless_http=True`, no `Mcp-Session-Id`) |
| Tools listed | 1: `list_environments(skip: int = 0, limit: int = 50)` |
| Call with user A's token | 2 environments returned, both `user_id` = A (printed below) |
| Call with user B's token | `['B Warehouse']` only; none of A's |
| 40 concurrent calls, alternating A/B | every response held only its caller's rows (assert in script) |
| No token | HTTP 401 `{"error": "invalid_token", "error_description": "Authentication required"}` + `WWW-Authenticate: Bearer error="invalid_token" … resource_metadata=…`; SDK: `MCPError` code -32603 "Server returned an error response" |
| Garbage token `not.a.jwt` | identical to no token |
| Expired token (valid signature, `exp` = now - 1 h) | identical to no token |
| Wrong signature | identical to no token |
| Valid signature, user id 999999 (not in DB) | identical to no token |
| Latency, MCP `tools/call`, 20 sequential calls on one connection, after 1 warm-up (median / min / p95 / max, ms) | run 1: 6.3 / 5.4 / 14.7 / 16.4. run 2: 9.3 / 6.4 / 17.6 / 26.3. run 3 (saved in `output.txt`): 5.2 / 4.6 / 5.7 / 5.9 |
| Latency, REST `GET /api/v1/environments`, same 20-call loop, same server | run 1: 4.4 / 3.5 / 12.0 / 12.5. run 2: 4.5 / 3.7 / 7.3 / 7.4. run 3: 4.1 / 3.1 / 20.5 / 21.9 |
| New connection + discovery + 1 call | 14.8 ms, 16.6 ms, 23.5 ms (runs 1, 2, 3; single sample each) |

Medians over three runs of 20 calls: MCP about 1 to 5 ms slower than REST. The database holds 2 rows for user A, so the payload is small; a real tool returning large results would cost more. Each run authenticates and queries the DB on every call (verifier does one `User` lookup, the tool opens its own session).

Printed tool result for user A (no tokens appear in the output; user ids are the test database's):

```
protocol_version: 2026-07-28 | server_info: name='ezcross-ems' …
tool: list_environments | input: {"type": "object", "properties": {"skip": {"default": 0, …}, "limit": {"default": 50, …}}, …}
is_error: False
structured: {"result": [
  {"id": 694, "name": "A Office Building", "environment_type": "BUILDING", "status": "DRAFT", "country": "NL", "user_id": 2637, …},
  {"id": 695, "name": "A Energy Community", "environment_type": "BUILDING", "status": "DRAFT", "country": "NL", "user_id": 2637, …}]}
```

Full output of the last run: `spikes/206-agent-tool-link/output.txt`.

## How to reproduce

```bash
git worktree add ../ezcross-ems-wt/spike-206 spike/206
cd backend && uv sync                      # installs mcp 2.3.0 from the lockfile
docker start digires-postgres digires-redis   # or: docker compose up -d postgres redis
export DATABASE_URL='postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test'
export SECRET_KEY=spike-206-test-secret-key-not-for-prod REDIS_URL=redis://localhost:6379/0
.venv/bin/alembic upgrade head             # test database only
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 &
cd .. && backend/.venv/bin/python spikes/206-agent-tool-link/agent_client.py
```

The client registers two users, creates their environments over REST, logs in, and runs every case above. The `mcp` dependency was added with `uv add mcp` (resolved `mcp>=2.3.0`, also pulling `mcp-types`, `pyjwt`, `sse-starlette`, `pywin32` marker-only).

How it is wired (all in `backend/app/mcp_server.py`):

- `MCPServer("ezcross-ems", token_verifier=JwtVerifier(), auth=AuthSettings(...))`. The SDK's own bearer middleware calls `JwtVerifier.verify_token`, which reuses `app.core.security.verify_token` (signature + `exp`) and checks the user row exists, i.e. the same two checks as `get_current_user`. Failure returns 401 before the MCP layer.
- The tool reads the verified user id from the SDK's `get_access_token()` and calls `app.repositories.environment.get_environments` with it. There is no environments service in the repo today; the REST endpoint calls the repository directly, so the spike reuses exactly that call.
- `mcp.streamable_http_app(streamable_http_path="/", stateless_http=True)` is mounted at `/mcp` on the FastAPI app, and its lifespan is entered inside the app's lifespan (`main.py`). Clients should use `/mcp/`: a raw `POST /mcp` got `307` to `http://localhost:8000/mcp/` before any auth check (curl, no token); whether the SDK client follows it was not tried.

## What was not tested

Needed to make this production-grade:

- **Auth on every call, with real error semantics.** The spike authenticates each HTTP request (stateless mode), which is right, but: the token is not bound to the MCP server (no `aud`; `validate_token_resource=False`); the SDK client hides the 401, so the Rust core needs its own handling to refresh/re-issue the token and retry; token expiry during a long agent turn was not tried; ADR 0007 `ws-ticket` redeem returns a user JWT, and passing that to `/mcp` was not wired (the spike logged in with email and password).
- **Tool allow-list and policy.** Only one read tool exists. Not built: a per-tool authority level, the `tools/list` golden file, the agent-side `tool-policy.toml` check from `rust-agent-core.md` §3.1, argument and result schema validation in the client, scopes per tool, and workspace scoping (`X-Workspace-ID`; the tool is scoped to `user_id` only, like the REST endpoint).
- **Audit.** No record of which user, which tool, which arguments and which approval. The repo has `audit_service.py`; not connected.
- **Rate limiting.** REST login is limited by `slowapi`; `/mcp` has none.
- **Stateful sessions, SSE streaming, long-running tools and Tasks.** Only stateless request/response was run. Streaming progress and the `tasks` extension are unverified, as are the Python SDK's Tasks gaps noted in `rust-agent-core.md` §2.1.
- **Rust client.** `rmcp` was not built or run (disk). Only the Python client from the same SDK was used; interoperability of the Rust client with this server is not measured.
- **Different processes on different hosts, TLS, CORS, reverse proxy.** Loopback only. The SDK enables DNS-rebinding protection for host `127.0.0.1`; other hosts need `transport_security` configured.
- **Load.** 40 concurrent calls and 20 sequential calls only; no sustained load, no multi-worker uvicorn.
- **Dev database `digires`** was not touched; `digires_test` was migrated one revision (`5a2a3fe7dd81` to `31fbdc18e56c`) and 2 users plus 3 environments were added.

## Effect on the architecture

Supports, as proposals in `system-architecture.md` §5:

- §5.2 "Application API: the only way to read or change data, for users and for the agent" and "AI agent: own process; acts only through API tools": the tool goes through the same repository and the same JWT checks as the REST endpoint, in the same process, so one place for access control is achievable.
- §5.3 "Agent: Rust, own loop, tools over MCP": the server side exists in Python in 57 lines (`backend/app/mcp_server.py`); the per-call cost is small next to model latency.
- §5.4 "Access tokens never in a web address": the token travels in the `Authorization` header; the spike needed no query parameter.

Weakens or leaves open:

- Error handling: the proposal does not say how the agent learns its token expired. With this SDK it sees a generic -32603, so the Rust core must read HTTP status itself (or the server must return an MCP-level error), which is work to add to the 10-12 week estimate. [INFERENCE: small, not measured.]
- §5.3 does not mention that the Python SDK is version 2.x with spec `2026-07-28` and that the older 1.x line works differently; pin the version.
