"""Email notification service.

All SMTP settings are read from environment variables. If any required variable
is not set the function logs a warning and returns silently — email failure must
never block invite creation.
"""

from __future__ import annotations

import html
import logging
import math
import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import quote, urlparse

logger = logging.getLogger(__name__)

_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
_DEFAULT_SMTP_PORT = 587
_MIN_SMTP_PORT = 1
_MAX_SMTP_PORT = 65535
_DEFAULT_SMTP_TIMEOUT_SECONDS = 15.0
_MAX_SMTP_TIMEOUT_SECONDS = 120.0


def _has_header_injection(value: str) -> bool:
    return any(ch in value for ch in ("\r", "\n", "\x00"))


def _sanitize_header_fragment(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace("\x00", "")


def _sanitize_log_value(value: str) -> str:
    return _sanitize_header_fragment(value)


def _validate_email_address(address: str, field_name: str) -> str:
    if not isinstance(address, str):
        raise ValueError(f"{field_name} must be a string")
    if _has_header_injection(address):
        raise ValueError(
            f"{field_name} must not contain newline or null header characters"
        )
    cleaned = address.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise ValueError(f"{field_name} must be a valid email address")
    local, sep, domain = cleaned.partition("@")
    if not sep or not local or not domain or "@" in domain:
        raise ValueError(f"{field_name} must be a valid email address")
    return cleaned


def _validate_invite_token(invite_token: str) -> str:
    if not isinstance(invite_token, str):
        raise ValueError("invite_token must be a non-empty string")
    if _has_header_injection(invite_token):
        raise ValueError("invite_token must not contain control characters")
    cleaned = invite_token.strip()
    if (
        not cleaned
        or any(ch.isspace() for ch in cleaned)
        or any(part in cleaned for part in ("/", "\\", ".."))
    ):
        raise ValueError("invite_token contains disallowed characters")
    return cleaned


def _parse_smtp_port(raw_port: str) -> int:
    try:
        port = int(raw_port)
    except ValueError:
        logger.warning(
            "Invalid SMTP_PORT value '%s', defaulting to %d",
            _sanitize_log_value(raw_port),
            _DEFAULT_SMTP_PORT,
        )
        return _DEFAULT_SMTP_PORT
    if port < _MIN_SMTP_PORT or port > _MAX_SMTP_PORT:
        logger.warning(
            "Out-of-range SMTP_PORT value '%s', defaulting to %d",
            _sanitize_log_value(raw_port),
            _DEFAULT_SMTP_PORT,
        )
        return _DEFAULT_SMTP_PORT
    return port


def _parse_smtp_timeout(raw_timeout: str | None) -> float:
    if raw_timeout is None or not raw_timeout.strip():
        return _DEFAULT_SMTP_TIMEOUT_SECONDS
    try:
        timeout = float(raw_timeout)
    except ValueError:
        logger.warning(
            "Invalid SMTP_TIMEOUT_SECONDS value '%s', defaulting to %.1f",
            _sanitize_log_value(raw_timeout),
            _DEFAULT_SMTP_TIMEOUT_SECONDS,
        )
        return _DEFAULT_SMTP_TIMEOUT_SECONDS
    if (
        not math.isfinite(timeout)
        or timeout <= 0.0
        or timeout > _MAX_SMTP_TIMEOUT_SECONDS
    ):
        logger.warning(
            "Out-of-range SMTP_TIMEOUT_SECONDS value '%s', defaulting to %.1f",
            _sanitize_log_value(raw_timeout),
            _DEFAULT_SMTP_TIMEOUT_SECONDS,
        )
        return _DEFAULT_SMTP_TIMEOUT_SECONDS
    return timeout


def send_invite_email(
    *,
    invitee_email: str,
    inviter_name: str,
    workspace_name: str,
    invite_token: str,
) -> None:
    """Send a workspace invite notification email.

    Reads SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, FROM_EMAIL and
    FRONTEND_URL from the environment. Silently skips if any required setting
    is absent.
    """
    validated_invitee = _validate_email_address(invitee_email, "invitee_email")
    validated_token = _validate_invite_token(invite_token)

    smtp_host = os.getenv("SMTP_HOST")
    smtp_port_raw = os.getenv("SMTP_PORT", str(_DEFAULT_SMTP_PORT))
    smtp_timeout_raw = os.getenv("SMTP_TIMEOUT_SECONDS")
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    from_email_raw = os.getenv("FROM_EMAIL") or smtp_user
    frontend_url_raw = os.getenv("FRONTEND_URL", "http://localhost:3000")

    # Validate frontend_url scheme and host to prevent javascript: and other
    # protocol or control-character injection in <a href> attributes.
    if _has_header_injection(frontend_url_raw):
        logger.warning(
            "FRONTEND_URL contains disallowed control characters — skipping invite email to %s",
            _sanitize_log_value(validated_invitee),
        )
        return
    frontend_url = frontend_url_raw.strip().rstrip("/")
    parsed = urlparse(frontend_url)
    if parsed.scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc:
        logger.warning(
            "FRONTEND_URL has disallowed scheme '%s' — skipping invite email to %s",
            _sanitize_log_value(parsed.scheme),
            _sanitize_log_value(validated_invitee),
        )
        return

    # HTML-escape user-provided values to prevent email HTML injection.
    safe_inviter_name = html.escape(inviter_name)
    safe_workspace_name = html.escape(workspace_name)

    if not smtp_host or not smtp_user or not smtp_password or not from_email_raw:
        logger.warning(
            "SMTP not configured — skipping invite email to %s",
            _sanitize_log_value(validated_invitee),
        )
        return

    if _has_header_injection(smtp_host):
        raise ValueError("SMTP_HOST contains disallowed characters")
    cleaned_host = smtp_host.strip()
    if not cleaned_host or any(ch.isspace() for ch in cleaned_host):
        raise ValueError("SMTP_HOST contains disallowed characters")

    validated_from = _validate_email_address(from_email_raw, "from_email")
    smtp_port = _parse_smtp_port(smtp_port_raw)
    smtp_timeout = _parse_smtp_timeout(smtp_timeout_raw)

    encoded_token = quote(validated_token, safe="-_~.")
    accept_link = f"{frontend_url}/invites/{encoded_token}/accept"
    safe_accept_link = html.escape(accept_link, quote=True)

    # Sanitize workspace name for use in subject header (plain text context —
    # strip newlines and nulls to prevent header injection).
    subject_workspace = _sanitize_header_fragment(workspace_name)
    subject = f"You've been invited to join {subject_workspace} on DigiRES"
    body_html = f"""
    <html>
      <body style="font-family: sans-serif; color: #1b1b1b;">
        <h2>You have been invited to DigiRES</h2>
        <p>
          <strong>{safe_inviter_name}</strong> has invited you to join the workspace
          <strong>{safe_workspace_name}</strong>.
        </p>
        <p>
          <a href="{safe_accept_link}"
             style="display:inline-block;padding:10px 20px;background:#2a2a2a;
                    color:#fff;border-radius:6px;text-decoration:none;">
            Accept Invitation
          </a>
        </p>
        <p style="color:#666;font-size:12px;">
          This link expires in 7 days. If you did not expect this email you can
          safely ignore it.
        </p>
      </body>
    </html>
    """
    body_text = (
        f"{inviter_name} has invited you to join"
        f" {workspace_name} on DigiRES.\n\n"
        f"Accept here: {accept_link}\n\n"
        "This link expires in 7 days."
    )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = validated_from
    msg["To"] = validated_invitee
    msg.attach(MIMEText(body_text, "plain", "utf-8"))
    msg.attach(MIMEText(body_html, "html", "utf-8"))

    tls_context = ssl.create_default_context()
    try:
        with smtplib.SMTP(cleaned_host, smtp_port, timeout=smtp_timeout) as server:
            server.ehlo()
            server.starttls(context=tls_context)
            server.login(smtp_user, smtp_password)
            server.sendmail(validated_from, validated_invitee, msg.as_string())
    except (smtplib.SMTPException, OSError) as exc:
        logger.error(
            "Failed to send invite email to %s: %s",
            _sanitize_log_value(validated_invitee),
            type(exc).__name__,
        )
        raise RuntimeError(f"SMTP delivery failed: {type(exc).__name__}") from exc

    logger.info(
        "Invite email sent to %s for workspace %s",
        _sanitize_log_value(validated_invitee),
        _sanitize_log_value(workspace_name),
    )
