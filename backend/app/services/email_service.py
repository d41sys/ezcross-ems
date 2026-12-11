"""Email notification service.

All SMTP settings are read from environment variables. If any required variable
is not set the function logs a warning and returns silently — email failure must
never block invite creation.
"""

import html
import logging
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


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
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port_raw = os.getenv("SMTP_PORT", "587")
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    from_email = os.getenv("FROM_EMAIL") or smtp_user
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000")

    # Validate frontend_url scheme to prevent javascript: and other
    # protocol injection in <a href> attributes.
    parsed = urlparse(frontend_url)
    if parsed.scheme not in ("http", "https"):
        logger.warning(
            "FRONTEND_URL has disallowed scheme '%s' — skipping invite email to %s",
            parsed.scheme,
            invitee_email,
        )
        return

    # HTML-escape user-provided values to prevent email HTML injection.
    safe_inviter_name = html.escape(inviter_name)
    safe_workspace_name = html.escape(workspace_name)

    if not smtp_host or not smtp_user or not smtp_password or not from_email:
        logger.warning(
            "SMTP not configured — skipping invite email to %s", invitee_email
        )
        return

    try:
        smtp_port = int(smtp_port_raw)
    except ValueError:
        logger.warning("Invalid SMTP_PORT value '%s', defaulting to 587", smtp_port_raw)
        smtp_port = 587

    accept_link = f"{frontend_url}/invites/{invite_token}/accept"
    safe_accept_link = html.escape(accept_link, quote=True)

    # Sanitize workspace name for use in subject header (plain text context —
    # strip newlines to prevent header injection).
    subject_workspace = workspace_name.replace("\r", " ").replace("\n", " ")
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
    msg["From"] = from_email
    msg["To"] = invitee_email
    msg.attach(MIMEText(body_text, "plain"))
    msg.attach(MIMEText(body_html, "html"))

    with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
        server.ehlo()
        server.starttls()
        server.login(smtp_user, smtp_password)
        server.sendmail(from_email, invitee_email, msg.as_string())

    logger.info(
        "Invite email sent to %s for workspace %s", invitee_email, workspace_name
    )
