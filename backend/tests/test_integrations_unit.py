"""Pure unit tests for PAT generation, HMAC-SHA256 signing, and webhook SSRF checks."""

from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from app.core.security import PAT_PREFIX, hash_pat_token
from app.schemas.integrations import (
    ALLOWED_WEBHOOK_EVENTS,
    PatCreate,
    WebhookCreate,
    WebhookUpdate,
)
from app.services.integration_service import (
    generate_pat,
    mask_signing_secret,
    sign_webhook_payload,
    validate_webhook_url,
    verify_webhook_signature,
)


def test_generate_pat_returns_prefixed_token_and_sha256_hash() -> None:
    raw_token, prefix, digest = generate_pat()

    assert raw_token.startswith(PAT_PREFIX)
    # ezc_pat_ (8) + 48 hex chars = 56
    assert len(raw_token) == len(PAT_PREFIX) + 48
    assert prefix == raw_token[:12]
    assert len(prefix) <= 20
    assert digest == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert digest == hash_pat_token(raw_token)
    assert len(digest) == 64

    other_raw, _, other_digest = generate_pat()
    assert other_raw != raw_token
    assert other_digest != digest


def test_mask_signing_secret_hides_secret_material() -> None:
    secret = "a" * 60 + "9f8e"
    masked = mask_signing_secret(secret)
    assert masked == "••••9f8e"
    assert secret not in masked
    assert mask_signing_secret("short") == "••••"


def test_hmac_sha256_sign_and_verify_roundtrip() -> None:
    secret = "super-secret-signing-key-hex"
    timestamp = "1735689600"
    body = b'{"data":{"experiment_id":42},"event":"experiment.completed"}'

    sig = sign_webhook_payload(secret, timestamp, body)
    assert len(sig) == 64
    assert verify_webhook_signature(secret, timestamp, body, sig) is True
    assert verify_webhook_signature(secret, timestamp, body, f"sha256={sig}") is True


def test_hmac_sha256_rejects_tampered_inputs() -> None:
    secret = "super-secret-signing-key-hex"
    timestamp = "1735689600"
    body = b'{"event":"experiment.completed"}'
    sig = sign_webhook_payload(secret, timestamp, body)

    assert verify_webhook_signature("wrong-secret", timestamp, body, sig) is False
    assert verify_webhook_signature(secret, "1735689601", body, sig) is False
    assert (
        verify_webhook_signature(secret, timestamp, b'{"event":"other"}', sig) is False
    )
    assert verify_webhook_signature(secret, timestamp, body, "sha256=deadbeef") is False
    assert verify_webhook_signature(secret, timestamp, body, "") is False


@pytest.mark.parametrize(
    "valid_url",
    [
        "https://hooks.example.com/digires",
        "https://api.partner.eu:8443/v1/webhooks?source=ems",
        "http://webhooks.example.org/events",
    ],
)
def test_validate_webhook_url_accepts_public_http_and_https(valid_url: str) -> None:
    assert validate_webhook_url(valid_url) == valid_url


@pytest.mark.parametrize(
    "blocked_url",
    [
        "",
        "   ",
        "file:///etc/passwd",
        "ftp://hooks.example.com/file",
        "gopher://127.0.0.1:6379/_INFO",
        "javascript:alert(1)",
        "https://user:pass@hooks.example.com/hook",
        "http://169.254.169.254/latest/meta-data/",
        "https://169.254.169.254/latest/meta-data/iam/security-credentials/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://metadata.goog/computeMetadata/v1/",
        "http://127.0.0.1:8000/internal",
        "http://[::1]:8000/internal",
        "http://localhost/webhook",
        "http://service.localhost/webhook",
        "http://printer.local/webhook",
        "http://redis.internal/webhook",
        "http://10.0.0.5/hook",
        "http://172.16.0.10/hook",
        "http://192.168.1.25/hook",
        "http://0.0.0.0/hook",
        "http://[fe80::1]/hook",
        "http://2130706433/hook",
        "http://0x7f000001/hook",
        "https://hooks.example.com/bad\r\nheader",
    ],
)
def test_validate_webhook_url_blocks_ssrf_and_invalid_schemes(blocked_url: str) -> None:
    with pytest.raises(ValueError):
        validate_webhook_url(blocked_url)


def test_validate_webhook_url_allow_private_still_blocks_metadata_hosts() -> None:
    assert (
        validate_webhook_url("http://127.0.0.1:9000/hook", allow_private=True)
        == "http://127.0.0.1:9000/hook"
    )
    with pytest.raises(ValueError):
        validate_webhook_url(
            "http://169.254.169.254/latest/meta-data/", allow_private=True
        )
    with pytest.raises(ValueError):
        validate_webhook_url(
            "http://metadata.google.internal/computeMetadata/v1/", allow_private=True
        )


def test_schemas_validate_and_dedupe_scopes_and_events() -> None:
    pat = PatCreate(name="  CI Runner  ", scopes=["read", "write", "read"])
    assert pat.name == "CI Runner"
    assert pat.scopes == ["read", "write"]

    with pytest.raises(ValidationError):
        PatCreate(name="Bad Scope", scopes=["superadmin"])

    hook = WebhookCreate(
        name="  Slack Bridge  ",
        target_url="https://hooks.example.com/events",
        events=["experiment.completed", "experiment.completed", "simulation.failed"],
    )
    assert hook.name == "Slack Bridge"
    assert hook.events == ["experiment.completed", "simulation.failed"]
    assert set(ALLOWED_WEBHOOK_EVENTS) == {
        "experiment.completed",
        "experiment.failed",
        "simulation.completed",
        "simulation.failed",
        "forecast.degraded",
        "schedule.triggered",
    }

    with pytest.raises(ValidationError):
        WebhookCreate(
            name="Invalid Event",
            target_url="https://hooks.example.com/events",
            events=["user.deleted"],
        )

    upd = WebhookUpdate(events=["forecast.degraded", "forecast.degraded"])
    assert upd.events == ["forecast.degraded"]
