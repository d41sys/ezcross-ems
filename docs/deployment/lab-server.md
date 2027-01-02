# Lab Server Deployment behind a Sign-In Gateway

Run the full `ezcross-ems` platform on a shared lab server so every service starts from one documented command (`make lab-up`) and nothing is reachable without signing in.

This deployment implements [ADR 0009](../adr/0009-run-locally-and-on-a-lab-server.md) (same services locally and on a lab server), [ADR 0010](../adr/0010-keep-local-and-server-data-separate.md) (local and lab server data stay strictly separate), and [system-architecture.md](../architecture/system-architecture.md) §3.2, §5.1, and §5.4.

## Architecture

```mermaid
flowchart LR
  USER["Researcher Browser / Desktop Client"] -->|HTTPS 443| GW["gateway (nginx:1.27-alpine)"]
  GW -->|auth_request /oauth2/auth| OAUTH["oauth2-proxy (v7.8.1)"]
  OAUTH -->|OIDC / Institutional SSO| IDP["TU/e IdP / OIDC Provider"]

  subgraph INTERNAL["lab_internal (Docker internal: true — zero host ports)"]
    FE["frontend (Next.js standalone :3000)"]
    BE["backend (FastAPI :8000)"]
    WK["celery-worker"]
    BT["celery-beat"]
    AG["ezc-server (Bun WS :8787)"]
    PG[("postgres (TimescaleDB pg16)")]
    RD[("redis (auth required)")]
  end

  GW -->|"/" & "/api/auth/"| FE
  GW -->|"/api/ (SSE buffering off)"| BE
  GW -->|"/agent/ (WebSocket upgrade)"| AG
  FE -->|API_URL| BE
  AG -->|EZC_BACKEND_URL| BE
  BE --> PG
  BE --> RD
  WK --> PG
  WK --> RD
  BT --> PG
  BT --> RD
```

### Network & Sign-In Guarantees

- **Single external entrypoint:** `gateway` (`nginx:1.27-alpine`) is the **only** container with host `ports:` (`80` and `443`). Port `80` unconditionally redirects to `https://`.
- **Fail-closed authentication on every route:** `deploy/lab/nginx.conf` enforces `auth_request /oauth2/auth;` on `/`, `/api/auth/`, `/api/`, and `/agent/`. Unauthenticated browser requests receive `302` to `/oauth2/start`; unauthenticated API/WebSocket callers receive `401 {"detail":"Authentication required"}`. FastAPI's `/docs`, `/openapi.json`, and `/health` are never exposed unauthenticated.
- **Internal healthcheck isolation:** Nginx's `/gateway-healthz` endpoint listens exclusively on container loopback `127.0.0.1:8080` and is unreachable from host ports `80`/`443`.
- **Header spoofing protection:** Every proxied location overwrites `X-Auth-Request-User`, `X-Auth-Request-Email`, and `X-Auth-Request-Groups` from the internal `/oauth2/auth` subrequest and clears `X-Auth-Request-Preferred-Username`, `X-Forwarded-User`, and `X-Forwarded-Email`. `X-Forwarded-For` is overwritten with the address of the connection, and the backend accepts it only from `lab_internal` (`LAB_INTERNAL_SUBNET`, default `10.203.36.0/24`), so sign-in limits count per client.
- **Streaming support:** `/api/` disables proxy buffering (`proxy_buffering off;`) for long-lived Server-Sent Events (SSE) progress streams, and `/agent/` upgrades WebSocket connections with 1-hour idle timeouts.
- **Defense in depth:** After passing the lab sign-in gateway, application-level JWT authentication and workspace ownership checks remain active inside FastAPI and `ezc-server` (`EZC_DEV_REDEEM=0`, `NODE_ENV=production`).
- **Air-gapped internal tier (`lab_internal`):** Because `lab_internal` is marked `internal: true`, application containers cannot initiate direct outbound internet connections. Outbound external LLM or weather API calls (such as Anthropic, OpenAI, or Open-Meteo) require either on-premises/local endpoints (for example a campus Ollama instance via `EZC_LOCAL_BASE_URL`) or an explicit egress proxy attached to the host/lab network.

## Prerequisites

1. Linux lab server with Docker Engine and Docker Compose v2 (`docker compose version`).
2. DNS hostname pointing to the lab server (for example `ems-lab.tue.nl`).
3. TLS certificate and private key (`fullchain.pem` and `privkey.pem`) issued by your campus CA or ACME/Let's Encrypt, placed in `deploy/lab/certs/` (gitignored).
4. OIDC / OAuth2 client credentials from your identity provider (for example TU/e Keycloak/Entra ID or GitHub OAuth App) with callback URL `https://<LAB_DOMAIN>/oauth2/callback`.

For an isolated lab evaluation without a campus CA, you can generate a temporary self-signed certificate:

```bash
mkdir -p deploy/lab/certs
openssl req -x509 -nodes -newkey rsa:4096 -days 365 \
  -keyout deploy/lab/certs/privkey.pem \
  -out deploy/lab/certs/fullchain.pem \
  -subj "/CN=ems-lab.tue.nl"
chmod 600 deploy/lab/certs/privkey.pem
```

## Configuration (`deploy/lab/.env.lab`)

1. Copy the template:

   ```bash
   cp deploy/lab/.env.lab.example deploy/lab/.env.lab
   chmod 600 deploy/lab/.env.lab
   ```

2. Generate strong secrets for every required variable (never reuse local dev defaults; use hex for database/Redis passwords so URL delimiters such as `/` or `@` never break `DATABASE_URL` or `REDIS_URL`):

   ```bash
   openssl rand -hex 24      # POSTGRES_PASSWORD (URL-safe)
   openssl rand -hex 24      # REDIS_PASSWORD (URL-safe)
   openssl rand -hex 32      # SECRET_KEY
   openssl rand -hex 32      # NEXTAUTH_SECRET
   openssl rand -hex 32      # EZC_SERVER_SECRET
   python3 -c 'import os,base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode())'  # OAUTH2_PROXY_COOKIE_SECRET
   ```

3. Fill in `LAB_DOMAIN`, `LAB_PUBLIC_URL`, `CORS_ORIGINS`, `OAUTH2_PROXY_PROVIDER`, `OAUTH2_PROXY_OIDC_ISSUER_URL`, `OAUTH2_PROXY_CLIENT_ID`, `OAUTH2_PROXY_CLIENT_SECRET`, and `OAUTH2_PROXY_EMAIL_DOMAINS` (list allowed institutional domains such as `tue.nl`; wildcard `*` is rejected).

4. Validate the configuration without starting containers:

   ```bash
   make lab-check
   ```

## One-Command Startup

Start (and build) the full lab server stack behind the sign-in gateway:

```bash
make lab-up
```

`make lab-up` executes `./deploy/lab/start-lab.sh`, which:
1. Refuses to start if `deploy/lab/.env.lab` is missing or any required secret is empty, too short, or a placeholder.
2. Verifies `fullchain.pem` and `privkey.pem` exist in `LAB_TLS_CERT_DIR`.
3. Runs `docker compose -f compose.lab.yml --env-file deploy/lab/.env.lab up -d --build`.

### Verify Sign-In Enforcement

After `make lab-up` reports all services healthy:

```bash
# 1. HTTP redirects to HTTPS
curl -sI http://localhost/ | grep -iE 'HTTP/|location:'

# 2. Unauthenticated browser request redirects to /oauth2/start (302)
curl -skI https://localhost/ | grep -iE 'HTTP/|location:'

# 3. Unauthenticated API request fails closed with 401 JSON
curl -sk -w '\nHTTP %{http_code}\n' https://localhost/api/v1/environments

# 4. Unauthenticated FastAPI docs / OpenAPI are not reachable (302 to /oauth2/start)
curl -skI https://localhost/docs | grep -iE 'HTTP/|location:'
curl -skI https://localhost/openapi.json | grep -iE 'HTTP/|location:'

# 5. Unauthenticated agent endpoint fails closed with 401 JSON
curl -sk -w '\nHTTP %{http_code}\n' https://localhost/agent/
```

## Local vs. Lab Server Data Isolation (ADR 0010)

The lab stack uses its own Compose project name (`ezcross-ems-lab`), database name (`digires_lab`), and named Docker volumes (`lab_postgres_data`, `lab_redis_data`, `lab_uploads`, `lab_model_artifacts`, `lab_mlruns`, `lab_ezc_sessions`). Local checkouts (`compose.yml`) and the lab server never share databases, datasets, or session files, and nothing is synchronised automatically between them.

## Operations, Teardown, and Rollback

- **Follow logs:** `make lab-logs`
- **Stop containers (preserves persistent lab data volumes):** `make lab-down`
- **Roll back to a previous release:** check out the prior git tag/commit and run `make lab-up` (Compose rebuilds and replaces containers while preserving `lab_*` volumes).
- **Full reset (destructive — deletes all lab database and artifact volumes):**

  ```bash
  docker compose -f compose.lab.yml --env-file deploy/lab/.env.lab down -v
  ```
