"""Static and script verification tests for the lab server deployment stack (#36).

These tests validate compose.lab.yml, deploy/lab/nginx.conf, deploy/lab/start-lab.sh,
Makefile lab targets, and docs/deployment/lab-server.md without requiring a Docker
daemon or a live PostgreSQL database.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_LAB_PATH = REPO_ROOT / "compose.lab.yml"
NGINX_CONF_PATH = REPO_ROOT / "deploy" / "lab" / "nginx.conf"
START_LAB_PATH = REPO_ROOT / "deploy" / "lab" / "start-lab.sh"
ENV_EXAMPLE_PATH = REPO_ROOT / "deploy" / "lab" / ".env.lab.example"
DOCKERIGNORE_PATH = REPO_ROOT / ".dockerignore"
MAKEFILE_PATH = REPO_ROOT / "Makefile"
RUNBOOK_PATH = REPO_ROOT / "docs" / "deployment" / "lab-server.md"

REQUIRED_SERVICES = {
    "postgres",
    "redis",
    "backend",
    "celery-worker",
    "celery-beat",
    "frontend",
    "ezc-server",
    "oauth2-proxy",
    "gateway",
}

REQUIRED_SECRETS = (
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "SECRET_KEY",
    "NEXTAUTH_SECRET",
    "OAUTH2_PROXY_COOKIE_SECRET",
    "OAUTH2_PROXY_CLIENT_ID",
    "OAUTH2_PROXY_CLIENT_SECRET",
    "EZC_SERVER_SECRET",
)


@pytest.fixture(autouse=True)
def clean_db() -> None:
    """No-op override: deployment config tests do not touch the database."""


def _load_compose() -> dict[str, Any]:
    raw = yaml.safe_load(COMPOSE_LAB_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _extract_nginx_block(conf: str, header: str) -> str:
    """Return the body of an nginx block matching ``header``."""
    pattern = re.compile(rf"{re.escape(header)}\s*\{{")
    match = pattern.search(conf)
    assert match is not None, f"Missing nginx block: {header}"
    start = match.end()
    depth = 1
    idx = start
    while idx < len(conf) and depth > 0:
        if conf[idx] == "{":
            depth += 1
        elif conf[idx] == "}":
            depth -= 1
        idx += 1
    assert depth == 0, f"Unclosed nginx block: {header}"
    return conf[start : idx - 1]


def _extract_server_block_containing(conf: str, needle: str) -> str:
    """Return the body of the nginx ``server { ... }`` block containing ``needle``."""
    for match in re.finditer(r"\bserver\s*\{", conf):
        start = match.end()
        depth = 1
        idx = start
        while idx < len(conf) and depth > 0:
            if conf[idx] == "{":
                depth += 1
            elif conf[idx] == "}":
                depth -= 1
            idx += 1
        assert depth == 0, "Unclosed nginx server block"
        body = conf[start : idx - 1]
        if needle in body:
            return body
    raise AssertionError(f"No nginx server block containing {needle!r}")


def _valid_lab_env_contents() -> str:
    return "\n".join(
        [
            "LAB_DOMAIN=ems-lab.tue.nl",
            "LAB_PUBLIC_URL=https://ems-lab.tue.nl",
            "LAB_HTTP_PORT=80",
            "LAB_HTTPS_PORT=443",
            "LAB_TLS_CERT_DIR=./deploy/lab/certs",
            "POSTGRES_USER=digires",
            "POSTGRES_DB=digires_lab",
            "POSTGRES_PASSWORD=super-strong-pg-pass-2026",
            "REDIS_PASSWORD=super-strong-redis-pass-2026",
            "SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "NEXTAUTH_SECRET=fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210",
            "EZC_SERVER_SECRET=abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
            'CORS_ORIGINS=["https://ems-lab.tue.nl"]',
            "OAUTH2_PROXY_PROVIDER=oidc",
            "OAUTH2_PROXY_OIDC_ISSUER_URL=https://sso.tue.nl/realms/lab",
            "OAUTH2_PROXY_CLIENT_ID=ezcross-lab-client",
            "OAUTH2_PROXY_CLIENT_SECRET=oidc-client-secret-value-9876",
            "OAUTH2_PROXY_COOKIE_SECRET=abcdefghijklmnopqrstuvwxyz012345",
            "OAUTH2_PROXY_EMAIL_DOMAINS=tue.nl",
            "OAUTH2_PROXY_COOKIE_SECURE=true",
        ]
    )


def test_compose_lab_defines_all_required_services() -> None:
    compose = _load_compose()
    services = compose.get("services", {})
    assert isinstance(services, dict)
    assert REQUIRED_SERVICES.issubset(services.keys()), (
        f"Missing required services: {REQUIRED_SERVICES - set(services.keys())}"
    )


def test_compose_lab_only_gateway_publishes_host_ports() -> None:
    compose = _load_compose()
    services: dict[str, Any] = compose["services"]

    services_with_ports = [
        name for name, cfg in services.items() if cfg.get("ports") not in (None, [])
    ]
    assert services_with_ports == ["gateway"], (
        f"Only 'gateway' may publish host ports; found: {services_with_ports}"
    )

    gateway_ports = [str(p) for p in services["gateway"]["ports"]]
    assert any(p.endswith(":80") for p in gateway_ports)
    assert any(p.endswith(":443") for p in gateway_ports)


def test_compose_lab_network_and_volume_isolation() -> None:
    compose = _load_compose()
    networks: dict[str, Any] = compose.get("networks", {})
    assert "lab_internal" in networks
    assert networks["lab_internal"].get("internal") is True

    services: dict[str, Any] = compose["services"]
    internal_only_services = {
        "postgres",
        "redis",
        "backend",
        "celery-worker",
        "celery-beat",
        "frontend",
        "ezc-server",
    }
    for svc_name in internal_only_services:
        svc_networks = services[svc_name].get("networks", [])
        assert svc_networks == ["lab_internal"], (
            f"Service '{svc_name}' must be attached solely to lab_internal, got {svc_networks}"
        )

    # ADR 0010: lab volumes must be distinct from local compose.yml volumes.
    volumes: dict[str, Any] = compose.get("volumes", {})
    assert volumes, "compose.lab.yml must declare named volumes"
    for vol_name in volumes:
        assert vol_name.startswith("lab_"), (
            f"Volume '{vol_name}' must use the 'lab_' prefix to stay isolated from local data"
        )

    # ezc-server must never allow dev ticket redemption in lab production.
    ezc_env = services["ezc-server"]["environment"]
    assert ezc_env.get("NODE_ENV") == "production"
    assert str(ezc_env.get("EZC_DEV_REDEEM")) == "0"


def test_compose_lab_forbids_hardcoded_secrets_and_enforces_redis_auth() -> None:
    raw_text = COMPOSE_LAB_PATH.read_text(encoding="utf-8")
    lower_text = raw_text.lower()
    for forbidden in ("digires_dev", "changeme", "placeholder", "test-secret"):
        assert forbidden not in lower_text, (
            f"Found hardcoded insecure secret marker '{forbidden}' in compose.lab.yml"
        )

    compose = _load_compose()
    services: dict[str, Any] = compose["services"]

    # Every required secret must use Docker Compose required-variable syntax (${VAR:?...}).
    for secret_name in REQUIRED_SECRETS:
        assert f"${{{secret_name}:?" in raw_text, (
            f"Secret '{secret_name}' must be enforced as required (${{{secret_name}:?...}}) in compose.lab.yml"
        )

    # Redis must enforce password authentication.
    redis_cmd = " ".join(str(part) for part in services["redis"].get("command", []))
    assert "--requirepass" in redis_cmd


def test_nginx_enforces_auth_request_on_all_application_routes() -> None:
    conf = NGINX_CONF_PATH.read_text(encoding="utf-8")
    https_server = _extract_server_block_containing(conf, "listen 443 ssl;")
    http_server = _extract_server_block_containing(conf, "listen 80;")
    health_server = _extract_server_block_containing(conf, "listen 127.0.0.1:8080;")

    # Internal-only auth subrequest endpoint inside HTTPS server.
    auth_block = _extract_nginx_block(https_server, "location = /oauth2/auth")
    assert "internal;" in auth_block
    assert "http://oauth2-proxy:4180/oauth2/auth" in auth_block

    # Every externally routed application path must require oauth2-proxy validation.
    for location_header in (
        "location /",
        "location /api/",
        "location /api/auth/",
        "location /agent/",
    ):
        block = _extract_nginx_block(https_server, location_header)
        assert "auth_request /oauth2/auth;" in block, (
            f"{location_header} must enforce 'auth_request /oauth2/auth;'"
        )
        # Anti-spoofing: overwrite/clear auth identity headers from untrusted clients.
        assert "proxy_set_header X-Auth-Request-User" in block
        assert "$auth_user" in block
        assert "proxy_set_header X-Auth-Request-Email" in block
        assert "$auth_email" in block
        assert 'proxy_set_header X-Forwarded-User                    "";' in block
        assert 'proxy_set_header X-Forwarded-Email                   "";' in block

    # Unauthenticated browser redirect to /oauth2/start and API 401 JSON handler.
    root_block = _extract_nginx_block(https_server, "location /")
    assert "error_page 401 = @oauth2_signin;" in root_block
    signin_block = _extract_nginx_block(https_server, "location @oauth2_signin")
    assert "/oauth2/start?rd=$request_uri" in signin_block
    # Vanilla nginx:1.27-alpine rejects unknown variable $escaped_request_uri.
    assert "$escaped_request_uri" not in conf

    api_block = _extract_nginx_block(https_server, "location /api/")
    assert "error_page 401 = @oauth2_unauthorized_json;" in api_block
    assert "proxy_buffering off;" in api_block

    agent_block = _extract_nginx_block(https_server, "location /agent/")
    assert "error_page 401 = @oauth2_unauthorized_json;" in agent_block
    assert "proxy_buffering off;" in agent_block
    assert "proxy_set_header Upgrade" in agent_block
    assert "proxy_set_header Connection $connection_upgrade;" in agent_block

    # Security headers enforced on HTTPS responses.
    for header in (
        "Strict-Transport-Security",
        "X-Frame-Options",
        "X-Content-Type-Options",
        "Referrer-Policy",
    ):
        assert header in https_server, (
            f"Missing security header '{header}' in HTTPS server"
        )

    # Port 80 unconditionally redirects to HTTPS; healthcheck stays loopback-only.
    assert "return 301 https://$host$request_uri;" in http_server
    assert "location = /gateway-healthz" in health_server
    assert "location = /gateway-healthz" not in https_server
    assert "return 404;" in _extract_nginx_block(health_server, "location /")


def test_client_address_comes_only_from_the_lab_gateway() -> None:
    conf = NGINX_CONF_PATH.read_text(encoding="utf-8")
    forwarded = re.findall(r"proxy_set_header X-Forwarded-For\s+(\S+);", conf)
    assert len(forwarded) == conf.count("proxy_pass http://")
    assert set(forwarded) == {"$remote_addr"}

    compose = _load_compose()
    (network,) = compose["networks"]["lab_internal"]["ipam"]["config"]
    command = " ".join(compose["services"]["backend"]["command"])
    assert f"--forwarded-allow-ips='{network['subnet']}'" in command


def test_gateway_starts_again_with_each_service_it_sends_requests_to() -> None:
    # nginx keeps the addresses it looked up when it started.
    conf = NGINX_CONF_PATH.read_text(encoding="utf-8")
    names = set(re.findall(r"proxy_pass http://([a-z0-9-]+):", conf))
    depends_on = _load_compose()["services"]["gateway"]["depends_on"]
    assert names
    assert {name for name, how in depends_on.items() if how.get("restart")} >= names


def test_lab_images_leave_out_secrets_and_local_files() -> None:
    patterns = DOCKERIGNORE_PATH.read_text(encoding="utf-8").splitlines()
    for pattern in (
        ".git",
        "**/.env",
        "**/.env.*",
        "**/.venv",
        "**/node_modules",
        "**/.next",
        "backend/uploads",
        "backend/mlruns",
        "backend/model-artifacts",
        "deploy/lab/certs",
    ):
        assert pattern in patterns


def test_start_lab_script_rejects_missing_and_placeholder_secrets(
    tmp_path: Path,
) -> None:
    assert os.access(START_LAB_PATH, os.X_OK), (
        "deploy/lab/start-lab.sh must be executable"
    )

    # 1. Missing env file fails closed.
    missing_env = tmp_path / "does-not-exist.env"
    res_missing = subprocess.run(
        [str(START_LAB_PATH), "--check", "--env-file", str(missing_env)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_missing.returncode != 0
    assert "not found" in res_missing.stderr.lower()

    # 2. The checked-in template (.env.lab.example) must be rejected because secrets are blank.
    res_example = subprocess.run(
        [str(START_LAB_PATH), "--check", "--env-file", str(ENV_EXAMPLE_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_example.returncode != 0
    for secret_name in REQUIRED_SECRETS:
        assert secret_name in res_example.stderr, (
            f"start-lab.sh must report missing secret '{secret_name}'"
        )

    # 3. Placeholder values and wildcard email domains must be rejected.
    bad_env = tmp_path / ".env.lab.bad"
    bad_contents = (
        _valid_lab_env_contents()
        .replace("super-strong-pg-pass-2026", "digires_dev")
        .replace(
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "CHANGE_ME_secret",
        )
        .replace("OAUTH2_PROXY_EMAIL_DOMAINS=tue.nl", "OAUTH2_PROXY_EMAIL_DOMAINS=*")
    )
    bad_env.write_text(bad_contents + "\n", encoding="utf-8")

    res_bad = subprocess.run(
        [str(START_LAB_PATH), "--check", "--env-file", str(bad_env)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode != 0
    assert "POSTGRES_PASSWORD" in res_bad.stderr
    assert "SECRET_KEY" in res_bad.stderr
    assert "OAUTH2_PROXY_EMAIL_DOMAINS" in res_bad.stderr


def test_start_lab_script_accepts_valid_env_in_check_mode(tmp_path: Path) -> None:
    valid_env = tmp_path / ".env.lab"
    valid_env.write_text(_valid_lab_env_contents() + "\n", encoding="utf-8")

    res = subprocess.run(
        [str(START_LAB_PATH), "--check", "--env-file", str(valid_env)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Expected exit 0, got {res.returncode}: {res.stderr}"
    assert "docker compose -f" in res.stdout
    assert "compose.lab.yml" in res.stdout


def test_compose_lab_runtime_container_readiness() -> None:
    compose = _load_compose()
    services: dict[str, Any] = compose["services"]

    # oauth2-proxy must use an -alpine tag so the wget healthcheck binary exists.
    oauth_image = str(services["oauth2-proxy"].get("image", ""))
    assert oauth_image.endswith("-alpine"), (
        f"oauth2-proxy image must use an '-alpine' tag for wget healthcheck, got {oauth_image!r}"
    )

    # ezc-server must pre-install dependencies via Dockerfile (never runtime bun install on lab_internal).
    ezc = services["ezc-server"]
    ezc_build = ezc.get("build")
    assert isinstance(ezc_build, dict), "ezc-server must use a build: Dockerfile"
    ezc_dockerfile = REPO_ROOT / str(ezc_build.get("dockerfile", ""))
    assert ezc_dockerfile.is_file(), f"Missing ezc-server Dockerfile: {ezc_dockerfile}"
    assert "bun install --frozen-lockfile" in ezc_dockerfile.read_text(encoding="utf-8")
    assert "bun install" not in str(ezc.get("command", ""))
    ezc_volumes = [str(v) for v in ezc.get("volumes", [])]
    assert not any("./harness" in v for v in ezc_volumes), (
        "ezc-server must not bind-mount ./harness at runtime"
    )


def test_start_lab_script_rejects_url_delimiters_and_mixed_wildcard_domains(
    tmp_path: Path,
) -> None:
    # 1. Database/Redis passwords containing URL delimiters (/, @, :, ?, #) must be rejected.
    bad_pw_env = tmp_path / ".env.lab.badpw"
    bad_pw_contents = (
        _valid_lab_env_contents()
        .replace("super-strong-pg-pass-2026", "abc12345/def67890")
        .replace("super-strong-redis-pass-2026", "xyz12345@uvw67890")
    )
    bad_pw_env.write_text(bad_pw_contents + "\n", encoding="utf-8")

    res_pw = subprocess.run(
        [str(START_LAB_PATH), "--check", "--env-file", str(bad_pw_env)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_pw.returncode != 0
    assert "POSTGRES_PASSWORD" in res_pw.stderr
    assert "REDIS_PASSWORD" in res_pw.stderr

    # 2. Wildcard '*' anywhere in comma-separated OAUTH2_PROXY_EMAIL_DOMAINS must be rejected.
    bad_domains_env = tmp_path / ".env.lab.wildcard"
    bad_domains_contents = _valid_lab_env_contents().replace(
        "OAUTH2_PROXY_EMAIL_DOMAINS=tue.nl",
        "OAUTH2_PROXY_EMAIL_DOMAINS=tue.nl,*",
    )
    bad_domains_env.write_text(bad_domains_contents + "\n", encoding="utf-8")

    res_domains = subprocess.run(
        [str(START_LAB_PATH), "--check", "--env-file", str(bad_domains_env)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_domains.returncode != 0
    assert "OAUTH2_PROXY_EMAIL_DOMAINS" in res_domains.stderr


def test_makefile_and_runbook_document_one_command_startup() -> None:
    makefile = MAKEFILE_PATH.read_text(encoding="utf-8")
    for target in ("lab-up:", "lab-down:", "lab-check:", "lab-logs:"):
        assert target in makefile, f"Makefile missing target '{target}'"
    assert "./deploy/lab/start-lab.sh" in makefile

    runbook = RUNBOOK_PATH.read_text(encoding="utf-8")
    assert "make lab-up" in runbook
    assert "deploy/lab/.env.lab" in runbook
    assert "oauth2-proxy" in runbook
    assert "ADR 0010" in runbook
    assert "openssl rand -hex 24" in runbook
    assert "openssl rand -base64 24" not in runbook

    env_example = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    assert "openssl rand -hex 24" in env_example
    assert "openssl rand -base64 24" not in env_example
