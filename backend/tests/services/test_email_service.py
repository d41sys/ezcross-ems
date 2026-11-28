"""Unit tests for the email notification service.

These tests verify that user-provided values are properly escaped before
interpolation into HTML email bodies, preventing email HTML injection
(CVE-style phishing attacks via malicious user names or workspace names).

No database or SMTP server is required — smtplib.SMTP is mocked throughout.
"""

from __future__ import annotations

from email.mime.multipart import MIMEMultipart
from unittest.mock import MagicMock, patch

from app.services.email_service import send_invite_email

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DEFAULT_ENV = {
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "587",
    "SMTP_USER": "user@example.com",
    "SMTP_PASSWORD": "secret",
    "FROM_EMAIL": "noreply@example.com",
    "FRONTEND_URL": "https://app.digires.eu",
}


def _capture_email(
    env_overrides: dict[str, str] | None = None, **kwargs
) -> MIMEMultipart:
    """Send an invite email with mocked SMTP and return the MIME message."""
    env = {**_DEFAULT_ENV, **(env_overrides or {})}

    # The `with smtplib.SMTP(...) as server:` pattern means the `server`
    # object inside the `with` block is mock_smtp().__enter__(), so we must
    # grab it from __enter__.return_value.
    mock_smtp_cls = MagicMock()
    mock_server = mock_smtp_cls.return_value  # __init__ return
    mock_entered = mock_server.__enter__.return_value  # __enter__ return

    with (
        patch.dict("os.environ", env, clear=True),
        patch("app.services.email_service.smtplib.SMTP", mock_smtp_cls),
    ):
        defaults = dict(
            invitee_email="bob@example.com",
            inviter_name="Alice",
            workspace_name="Test Workspace",
            invite_token="tok123",
        )
        defaults.update(kwargs)
        send_invite_email(**defaults)

    # Extract the MIMEMultipart from the last sendmail call
    assert mock_entered.sendmail.called, "SMTP.sendmail was never called"
    raw = mock_entered.sendmail.call_args[0][2]
    msg = MIMEMultipart()
    msg.attach(MIMEMultipart())  # placeholder
    # Parse back from string
    from email import message_from_string

    parsed = message_from_string(raw)
    return parsed


def _get_html_body(msg: MIMEMultipart) -> str:
    """Extract the HTML part from a MIMEMultipart message."""
    for part in msg.walk():
        content_type = part.get_content_type()
        if content_type == "text/html":
            return part.get_payload(decode=True).decode()
    raise AssertionError("No text/html part found in email")


def _get_text_body(msg: MIMEMultipart) -> str:
    """Extract the plain-text part from a MIMEMultipart message."""
    for part in msg.walk():
        content_type = part.get_content_type()
        if content_type == "text/plain":
            return part.get_payload(decode=True).decode()
    raise AssertionError("No text/plain part found in email")


# ---------------------------------------------------------------------------
# Tests: HTML injection prevention
# ---------------------------------------------------------------------------


class TestHtmlInjectionPrevention:
    """Verify that HTML special characters in user-provided values are escaped."""

    def test_script_tag_in_inviter_name_is_escaped(self) -> None:
        """<script> tags in inviter_name must not appear unescaped in HTML."""
        msg = _capture_email(inviter_name="<script>alert('xss')</script>")
        html = _get_html_body(msg)

        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_script_tag_in_workspace_name_is_escaped(self) -> None:
        """<script> tags in workspace_name must not appear unescaped in HTML."""
        msg = _capture_email(workspace_name="<script>alert('xss')</script>")
        html = _get_html_body(msg)

        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_link_tag_in_inviter_name_is_escaped(self) -> None:
        """An <a> tag injected via inviter_name must be escaped, not rendered as
        a clickable link."""
        payload = '<a href="https://evil.com">Click here</a>'
        msg = _capture_email(inviter_name=payload)
        html = _get_html_body(msg)

        # After HTML escaping, the injected <a> tag becomes escaped entities
        # and cannot be a live link. The only raw "<a href=" in the output
        # must be the legitimate template link (the "Accept Invitation" button).
        raw_link_count = html.count('<a href="')
        assert raw_link_count == 1, (
            f"Expected exactly 1 raw <a href= (the template link), "
            f"found {raw_link_count}"
        )

    def test_ampersand_in_workspace_name_is_escaped(self) -> None:
        """Ampersands must be escaped to &amp; in HTML."""
        msg = _capture_email(workspace_name="A & B Corp")
        html = _get_html_body(msg)

        assert "A &amp; B Corp" in html
        assert "A & B Corp" not in html

    def test_quotes_in_inviter_name_are_escaped(self) -> None:
        """Double and single quotes must be escaped in HTML."""
        msg = _capture_email(inviter_name='O\'Brien & "Co"')
        html = _get_html_body(msg)

        assert "&quot;" in html
        assert "&#x27;" in html

    def test_plain_text_preserves_literal_user_input(self) -> None:
        """Plain-text bodies must not display HTML entity syntax."""
        msg = _capture_email(inviter_name="<b>Bold</b>")
        text = _get_text_body(msg)

        assert "<b>Bold</b>" in text
        assert "&lt;b&gt;" not in text

    def test_plain_text_preserves_literal_workspace_name(self) -> None:
        """Workspace names must also remain literal in the plain-text body."""
        msg = _capture_email(workspace_name="Research & Development")
        text = _get_text_body(msg)

        assert "Research & Development" in text
        assert "Research &amp; Development" not in text


# ---------------------------------------------------------------------------
# Tests: normal inputs unchanged
# ---------------------------------------------------------------------------


class TestNormalInputs:
    """Verify that legitimate names pass through correctly."""

    def test_normal_inviter_name_preserved(self) -> None:
        msg = _capture_email(inviter_name="Alice Smith")
        html = _get_html_body(msg)

        assert "<strong>Alice Smith</strong>" in html

    def test_normal_workspace_name_preserved(self) -> None:
        msg = _capture_email(workspace_name="Green Energy Co")
        html = _get_html_body(msg)

        assert "<strong>Green Energy Co</strong>" in html

    def test_subject_contains_workspace_name(self) -> None:
        msg = _capture_email(workspace_name="My Workspace")

        assert "My Workspace" in msg["Subject"]

    def test_accept_link_in_html(self) -> None:
        msg = _capture_email(invite_token="valid-token")
        html = _get_html_body(msg)

        assert "https://app.digires.eu/invites/valid-token/accept" in html


# ---------------------------------------------------------------------------
# Tests: FRONTEND_URL validation
# ---------------------------------------------------------------------------


class TestFrontendUrlValidation:
    """Verify that disallowed URL schemes are rejected."""

    @patch.dict("os.environ", _DEFAULT_ENV, clear=True)
    def test_javascript_scheme_rejected(self) -> None:
        """A javascript: URL must not be used in accept_link."""
        env = {**_DEFAULT_ENV, "FRONTEND_URL": "javascript:alert(1)"}
        mock_server = MagicMock()

        with (
            patch.dict("os.environ", env, clear=True),
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_server),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Test",
                invite_token="tok123",
            )

        assert not mock_server.sendmail.called, (
            "Email should not be sent for javascript: URL"
        )

    @patch.dict("os.environ", _DEFAULT_ENV, clear=True)
    def test_http_scheme_accepted(self) -> None:
        """An http:// URL should be accepted."""
        msg = _capture_email(env_overrides={"FRONTEND_URL": "http://localhost:3000"})
        html = _get_html_body(msg)

        assert "http://localhost:3000/invites/" in html

    def test_quote_in_https_url_is_escaped_in_html_attribute(self) -> None:
        """Quotes in a configured URL must not break out of the href."""
        msg = _capture_email(
            env_overrides={"FRONTEND_URL": 'https://app.digires.eu/" onclick="alert(1)'}
        )
        html = _get_html_body(msg)

        assert 'onclick="alert(1)' not in html
        assert "&quot; onclick=&quot;alert(1)" in html

    @patch.dict("os.environ", _DEFAULT_ENV, clear=True)
    def test_data_scheme_rejected(self) -> None:
        """A data: URL must not be used."""
        env = {
            **_DEFAULT_ENV,
            "FRONTEND_URL": "data:text/html,<script>alert(1)</script>",
        }
        mock_server = MagicMock()

        with (
            patch.dict("os.environ", env, clear=True),
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_server),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Test",
                invite_token="tok123",
            )

        assert not mock_server.sendmail.called


# ---------------------------------------------------------------------------
# Tests: subject header injection
# ---------------------------------------------------------------------------


class TestSubjectHeaderInjection:
    """Verify that newline characters are stripped from the subject."""

    def test_newline_in_workspace_name_stripped_from_subject(self) -> None:
        msg = _capture_email(workspace_name="Evil\r\nBcc: victim@example.com")
        subject = msg["Subject"]

        assert "\r" not in subject
        assert "\n" not in subject
        assert "Evil  Bcc: victim@example.com" in subject


# ---------------------------------------------------------------------------
# Tests: SMTP not configured
# ---------------------------------------------------------------------------


class TestSmtpNotConfigured:
    """When SMTP env vars are missing, email should be silently skipped."""

    def test_no_smtp_host_skips_email(self) -> None:
        env = {k: v for k, v in _DEFAULT_ENV.items() if k != "SMTP_HOST"}
        mock_server = MagicMock()

        with (
            patch.dict("os.environ", env, clear=True),
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_server),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Test",
                invite_token="tok123",
            )

        assert not mock_server.sendmail.called
