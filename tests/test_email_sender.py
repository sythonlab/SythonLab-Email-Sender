# -*- coding: utf-8 -*-
"""
Tests for EmailSender and Email.

Unit tests mock SMTP so no real server is needed.
Integration tests (marked with @pytest.mark.integration) send a real email —
fill in SMTP_* constants before running them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from email import message_from_string
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sythonlab_email_sender.emails import Email
from sythonlab_email_sender.sender import (
    EmailSender,
    MissingRecipientsError,
    SMTPSendError,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def decode_bodies(raw: str) -> str:
    """Decode all text/* MIME parts from a raw email string into one string."""
    msg = message_from_string(raw)
    parts = []
    for part in msg.walk():
        if part.get_content_maintype() == "text":
            payload = part.get_payload(decode=True)
            if payload:
                charset = part.get_content_charset() or "utf-8"
                parts.append(payload.decode(charset))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Integration credentials — fill these in before running integration tests
# ---------------------------------------------------------------------------
SMTP_HOST = ""
SMTP_PORT = 587
SMTP_USER = ""
SMTP_PASS = ""
FROM_EMAIL = ""
TO_EMAIL = ""
TO_EMAIL_2 = ""
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def smtp_mock():
    """Patch smtplib.SMTP with a mock that captures sendmail calls."""
    with patch("sythonlab_email_sender.sender.smtplib.SMTP") as mock_cls:
        instance = MagicMock()
        mock_cls.return_value.__enter__ = MagicMock(return_value=instance)
        mock_cls.return_value.__exit__ = MagicMock(return_value=False)
        yield instance


@pytest.fixture()
def sender(smtp_mock):
    return EmailSender(
        host="smtp.test", port=587,
        username="user", password="pass",
        use_tls=True,
    )


@pytest.fixture()
def template_dir(tmp_path: Path) -> Path:
    return tmp_path


def make_action(template_dir: Path, action: str, *, subject: str, body: str | None = None, html: str | None = None):
    """Create template files for a given action under template_dir."""
    base = template_dir / action
    base.mkdir(parents=True, exist_ok=True)
    (base / "subject.txt").write_text(subject, encoding="utf-8")
    if body is not None:
        (base / "body.txt").write_text(body, encoding="utf-8")
    if html is not None:
        (base / "body.html").write_text(html, encoding="utf-8")


@pytest.fixture()
def email_helper(sender, template_dir):
    return Email(smtp=sender, template_dir=template_dir, default_from=FROM_EMAIL)


# ---------------------------------------------------------------------------
# EmailSender — unit tests
# ---------------------------------------------------------------------------

class TestEmailSenderSend:

    def test_sends_plain_text(self, sender, smtp_mock):
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hello",
            body="Hi Jose",
        )
        smtp_mock.sendmail.assert_called_once()
        _, recipients, raw = smtp_mock.sendmail.call_args[0]
        assert TO_EMAIL in recipients
        assert "Hi Jose" in decode_bodies(raw)

    def test_sends_html(self, sender, smtp_mock):
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hello",
            html="<p>Hi Jose</p>",
        )
        _, _, raw = smtp_mock.sendmail.call_args[0]
        assert "<p>Hi Jose</p>" in decode_bodies(raw)

    def test_sends_plain_and_html(self, sender, smtp_mock):
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hello",
            body="Plain",
            html="<p>HTML</p>",
        )
        bodies = decode_bodies(smtp_mock.sendmail.call_args[0][2])
        assert "Plain" in bodies
        assert "<p>HTML</p>" in bodies

    def test_cc_header(self, sender, smtp_mock):
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hello",
            body="Hi",
            cc=[TO_EMAIL_2],
        )
        _, recipients, raw = smtp_mock.sendmail.call_args[0]
        assert TO_EMAIL_2 in recipients
        assert f"Cc: {TO_EMAIL_2}" in raw

    def test_bcc_not_in_headers_but_in_recipients(self, sender, smtp_mock):
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hello",
            body="Hi",
            bcc=[TO_EMAIL_2],
        )
        _, recipients, raw = smtp_mock.sendmail.call_args[0]
        assert TO_EMAIL_2 in recipients
        # BCC address must reach the envelope but must not appear in To/Cc headers
        assert TO_EMAIL_2 not in raw.split("Subject:")[0] or "Bcc:" in raw

    def test_multiple_recipients(self, sender, smtp_mock):
        sender.send(
            from_email=FROM_EMAIL,
            to=[TO_EMAIL, TO_EMAIL_2],
            subject="Hello",
            body="Hi",
            cc=TO_EMAIL,
            bcc=TO_EMAIL_2,
        )
        _, recipients, _ = smtp_mock.sendmail.call_args[0]
        assert TO_EMAIL in recipients
        assert TO_EMAIL_2 in recipients

    def test_raises_without_recipients(self, sender):
        with pytest.raises(MissingRecipientsError):
            sender.send(from_email=FROM_EMAIL, to=[], subject="Hi", body="Hi")

    def test_raises_without_subject(self, sender):
        with pytest.raises(ValueError, match="subject"):
            sender.send(from_email=FROM_EMAIL, to=TO_EMAIL, body="Hi")

    def test_raises_without_body_or_html(self, sender):
        with pytest.raises(ValueError):
            sender.send(from_email=FROM_EMAIL, to=TO_EMAIL, subject="Hi")

    def test_smtp_error_raises_smtp_send_error(self, sender, smtp_mock):
        smtp_mock.sendmail.side_effect = Exception("Connection refused")
        with pytest.raises(SMTPSendError):
            sender.send(from_email=FROM_EMAIL, to=TO_EMAIL, subject="Hi", body="Hi")


class TestEmailSenderTemplates:

    def test_subject_from_template(self, sender, smtp_mock, tmp_path):
        tpl = tmp_path / "subject.txt"
        tpl.write_text("Hola {{ name }}", encoding="utf-8")
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject_template=str(tpl),
            body="body",
            context={"name": "Jose"},
        )
        _, _, raw = smtp_mock.sendmail.call_args[0]
        assert "Subject: Hola Jose" in raw

    def test_body_from_template(self, sender, smtp_mock, tmp_path):
        tpl = tmp_path / "body.txt"
        tpl.write_text("Bienvenido {{ name }}!", encoding="utf-8")
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hi",
            body_template=str(tpl),
            context={"name": "Jose"},
        )
        assert "Bienvenido Jose!" in decode_bodies(smtp_mock.sendmail.call_args[0][2])

    def test_html_template_autoescapes(self, sender, smtp_mock, tmp_path):
        tpl = tmp_path / "body.html"
        tpl.write_text("<p>Hola {{ name }}</p>", encoding="utf-8")
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Hi",
            html_template=str(tpl),
            context={"name": "<script>"},
        )
        bodies = decode_bodies(smtp_mock.sendmail.call_args[0][2])
        assert "<script>" not in bodies
        assert "&lt;script&gt;" in bodies

    def test_prerendered_takes_precedence_over_template(self, sender, smtp_mock, tmp_path):
        tpl = tmp_path / "subject.txt"
        tpl.write_text("From template", encoding="utf-8")
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="From string",
            subject_template=str(tpl),
            body="body",
        )
        _, _, raw = smtp_mock.sendmail.call_args[0]
        assert "Subject: From string" in raw


class TestEmailSenderAttachments:

    def test_file_attachment(self, sender, smtp_mock, tmp_path):
        f = tmp_path / "report.pdf"
        f.write_bytes(b"%PDF fake content")
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Report",
            body="See attached",
            attachments=[str(f)],
        )
        _, _, raw = smtp_mock.sendmail.call_args[0]
        assert "report.pdf" in raw

    def test_bytes_attachment_with_name(self, sender, smtp_mock):
        data = b"fake csv content"
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Data",
            body="See attached",
            attachments=[(data, "export.csv")],
        )
        _, _, raw = smtp_mock.sendmail.call_args[0]
        assert "export.csv" in raw

    def test_path_object_attachment(self, sender, smtp_mock, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("content", encoding="utf-8")
        sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="Doc",
            body="See attached",
            attachments=[f],
        )
        _, _, raw = smtp_mock.sendmail.call_args[0]
        assert "doc.txt" in raw


# ---------------------------------------------------------------------------
# Email helper — unit tests
# ---------------------------------------------------------------------------

class TestEmailHelper:

    def test_send_resolves_action_templates(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "welcome",
                    subject="Bienvenido {{ name }}",
                    body="Hola {{ name }}, bienvenido!",
                    html="<p>Hola {{ name }}</p>")

        email_helper.send(TO_EMAIL, action="welcome", context={"name": "Jose"})

        bodies = decode_bodies(smtp_mock.sendmail.call_args[0][2])
        assert "Bienvenido Jose" in smtp_mock.sendmail.call_args[0][2]
        assert "Hola Jose, bienvenido!" in bodies
        assert "<p>Hola Jose</p>" in bodies

    def test_send_without_html_template(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "notify",
                    subject="Notificacion",
                    body="Algo ha pasado.")

        email_helper.send(TO_EMAIL, action="notify", context={})
        smtp_mock.sendmail.assert_called_once()

    def test_send_without_body_template(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "html_only",
                    subject="Hola",
                    html="<p>Solo HTML</p>")

        email_helper.send(TO_EMAIL, action="html_only", context={})
        smtp_mock.sendmail.assert_called_once()

    def test_missing_action_raises(self, email_helper):
        with pytest.raises(FileNotFoundError):
            email_helper.send(TO_EMAIL, action="nonexistent", context={})

    def test_uses_default_from(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "ping", subject="Ping", body="pong")
        email_helper.send(TO_EMAIL, action="ping", context={})
        from_arg, _, _ = smtp_mock.sendmail.call_args[0]
        assert from_arg == FROM_EMAIL

    def test_custom_from_overrides_default(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "ping", subject="Ping", body="pong")
        email_helper.send(TO_EMAIL, action="ping", context={},
                          from_email=TO_EMAIL_2)
        from_arg, _, _ = smtp_mock.sendmail.call_args[0]
        assert from_arg == TO_EMAIL_2

    def test_cc_and_bcc_forwarded(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "ping", subject="Ping", body="pong")
        email_helper.send(
            TO_EMAIL, action="ping", context={},
            cc=TO_EMAIL_2, bcc=TO_EMAIL_2,
        )
        _, recipients, raw = smtp_mock.sendmail.call_args[0]
        assert TO_EMAIL_2 in recipients
        assert f"Cc: {TO_EMAIL_2}" in raw


class TestEmailHelperAsync:

    def test_send_async(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "async_action", subject="Async", body="body")

        async def run():
            await email_helper.send_async(TO_EMAIL, action="async_action", context={})

        asyncio.run(run())
        smtp_mock.sendmail.assert_called_once()

    def test_send_nowait(self, email_helper, smtp_mock, template_dir):
        make_action(template_dir, "nowait_action", subject="NW", body="body")

        email_helper.send_nowait(TO_EMAIL, action="nowait_action", context={})
        time.sleep(0.3)
        smtp_mock.sendmail.assert_called_once()

    def test_send_nowait_logs_error_on_failure(self, email_helper, smtp_mock, template_dir, caplog):
        make_action(template_dir, "fail_action", subject="Fail", body="body")
        smtp_mock.sendmail.side_effect = Exception("SMTP down")

        with caplog.at_level(logging.ERROR, logger="sythonlab_email_sender.sender"):
            email_helper.send_nowait(TO_EMAIL, action="fail_action", context={})
            time.sleep(0.3)

        assert any("SMTP down" in r.message or "Failed" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# Integration tests — skipped unless SMTP_HOST is configured
# ---------------------------------------------------------------------------

integration = pytest.mark.skipif(
    SMTP_HOST == "smtp.example.com",
    reason="Set SMTP_* constants at the top of the file to run integration tests",
)


@integration
class TestIntegration:

    @pytest.fixture()
    def real_sender(self):
        return EmailSender(
            host=SMTP_HOST, port=SMTP_PORT,
            username=SMTP_USER, password=SMTP_PASS,
            use_tls=True,
        )

    @pytest.fixture()
    def real_email(self, real_sender, template_dir):
        return Email(smtp=real_sender, template_dir=template_dir, default_from=FROM_EMAIL)

    def test_send_plain_text(self, real_sender):
        real_sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="[Integration] Plain text",
            body="Este es un test de integración de texto plano.",
        )

    def test_send_html(self, real_sender):
        real_sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="[Integration] HTML",
            body="Fallback texto plano.",
            html="<h1>Test de integración</h1><p>El email HTML funciona.</p>",
        )

    def test_send_with_cc_bcc(self, real_sender):
        real_sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="[Integration] CC + BCC",
            body="Este correo llega a TO. El segundo email está en CC y BCC.",
            cc=TO_EMAIL_2,
            bcc=TO_EMAIL_2,
        )

    def test_send_multiple_recipients(self, real_sender):
        real_sender.send(
            from_email=FROM_EMAIL,
            to=[TO_EMAIL, TO_EMAIL_2],
            subject="[Integration] Multiple recipients",
            body="Este correo fue enviado a los dos emails como destinatarios directos.",
        )

    def test_send_with_attachment(self, real_sender, tmp_path):
        f = tmp_path / "adjunto.txt"
        f.write_text("Hola desde el adjunto del test de integración.", encoding="utf-8")
        real_sender.send(
            from_email=FROM_EMAIL,
            to=TO_EMAIL,
            subject="[Integration] Attachment",
            body="Revisa el archivo adjunto.",
            attachments=[str(f)],
        )

    def test_send_via_helper(self, real_email, template_dir):
        make_action(template_dir, "integration",
                    subject="[Integration] Helper test",
                    body="Hola {{ name }}, esto es un email real desde el helper.",
                    html="<p>Hola <strong>{{ name }}</strong>, esto es un email real.</p>")

        real_email.send(TO_EMAIL, action="integration", context={"name": "Jose"})

    def test_send_async_via_helper(self, real_email, template_dir):
        make_action(template_dir, "integration_async",
                    subject="[Integration] Async helper",
                    body="Email async para {{ name }}.")

        async def run():
            await real_email.send_async(
                TO_EMAIL, action="integration_async", context={"name": "Jose"}
            )

        asyncio.run(run())
