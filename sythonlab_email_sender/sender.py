# -*- coding: utf-8 -*-

from __future__ import annotations

import logging
import smtplib
import socket
from email import encoders
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from smtplib import SMTPException
from typing import Union

from jinja2 import Environment, FileSystemLoader

logger = logging.getLogger(__name__)

Recipient = Union[str, list[str]]
# An attachment can be:
#   - a Path / path string   →  (file_bytes, filename) derived automatically
#   - (path_or_bytes_or_file, display_name)
Attachment = Union[tuple[Union[str, bytes, Path], str], Path, str]


class EmailSender:
    """
    Standalone SMTP email sender with Jinja2 template support.

    Usage::

        sender = EmailSender(host="smtp.example.com", port=587,
                             username="user", password="pass")

        sender.send(
            from_email="noreply@example.com",
            to=["alice@example.com"],
            cc=["bob@example.com"],
            bcc=["audit@example.com"],
            subject_template="/path/to/subject.txt",
            body_template="/path/to/body.txt",
            html_template="/path/to/body.html",
            context={"name": "Alice"},
            attachments=["/path/to/invoice.pdf"],
        )

    All ``*_template`` params accept an absolute or relative path that will be
    rendered with Jinja2.  Pass pre-rendered strings via ``subject``, ``body``
    or ``html`` if you handle rendering yourself.
    """

    def __init__(
        self,
        host: str,
        port: int,
        username: str | None = None,
        password: str | None = None,
        use_tls: bool = True,
        use_ssl: bool = False,
    ) -> None:
        """
        :param host:      SMTP server hostname.
        :param port:      SMTP server port (587 for STARTTLS, 465 for SSL, 25 for plain).
        :param username:  SMTP auth username (optional).
        :param password:  SMTP auth password (optional).
        :param use_tls:   Upgrade connection with STARTTLS (port 587).
        :param use_ssl:   Use SMTP_SSL from the start (port 465).
        """
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.use_tls = use_tls
        self.use_ssl = use_ssl

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def send(
        self,
        from_email: str,
        to: Recipient,
        *,
        subject: str | None = None,
        subject_template: str | None = None,
        body: str | None = None,
        body_template: str | None = None,
        html: str | None = None,
        html_template: str | None = None,
        context: dict | None = None,
        cc: Recipient | None = None,
        bcc: Recipient | None = None,
        attachments: list[Attachment] | None = None,
        inline_images: list[Attachment] | None = None,
    ) -> None:
        """
        Build and send an email.

        Provide either a pre-rendered string (``subject``, ``body``, ``html``)
        or a template path (``subject_template``, ``body_template``,
        ``html_template``) plus a ``context`` dict.  Pre-rendered strings take
        precedence over templates when both are given.

        :param from_email:        Sender address.
        :param to:                Recipient(s) — string or list of strings.
        :param subject:           Pre-rendered subject line.
        :param subject_template:  Path to a Jinja2 subject template.
        :param body:              Pre-rendered plain-text body.
        :param body_template:     Path to a Jinja2 plain-text template.
        :param html:              Pre-rendered HTML body.
        :param html_template:     Path to a Jinja2 HTML template.
        :param context:           Variables passed to every Jinja2 template.
        :param cc:                CC recipient(s).
        :param bcc:               BCC recipient(s).
        :param attachments:       Files to attach. Each item can be a path
                                  string / Path, or a ``(source, filename)``
                                  tuple where *source* is a path, bytes, or
                                  file-like object.
        :param inline_images:     Images embedded in the HTML body with
                                  ``cid:`` references. Same format as
                                  ``attachments``.
        """
        ctx = context or {}
        to_list = self._to_list(to)
        cc_list = self._to_list(cc)
        bcc_list = self._to_list(bcc)

        if not to_list and not bcc_list:
            raise MissingRecipientsError(
                "At least one recipient in 'to' or 'bcc' is required."
            )

        resolved_subject = self._resolve(subject, subject_template, ctx, strip_newlines=True)
        resolved_body = self._resolve(body, body_template, ctx)
        resolved_html = self._resolve(html, html_template, ctx)

        if not resolved_subject:
            raise ValueError("A subject or subject_template is required.")
        if not resolved_body and not resolved_html:
            raise ValueError(
                "At least one of body/body_template or html/html_template is required."
            )

        msg = self._build_message(
            from_email=from_email,
            to=to_list,
            cc=cc_list,
            bcc=bcc_list,
            subject=resolved_subject,
            body=resolved_body,
            html=resolved_html,
            attachments=attachments or [],
            inline_images=inline_images or [],
        )

        all_recipients = to_list + cc_list + bcc_list
        self._smtp_send(from_email, all_recipients, msg)

    # ------------------------------------------------------------------
    # Message building
    # ------------------------------------------------------------------

    def _build_message(
        self,
        from_email: str,
        to: list[str],
        cc: list[str],
        bcc: list[str],
        subject: str,
        body: str | None,
        html: str | None,
        attachments: list[Attachment],
        inline_images: list[Attachment],
    ) -> MIMEMultipart:
        msg = MIMEMultipart("related")
        msg["Subject"] = subject
        msg["From"] = from_email
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        if bcc:
            msg["Bcc"] = ", ".join(bcc)

        alternative = MIMEMultipart("alternative")
        msg.attach(alternative)

        if body:
            alternative.attach(MIMEText(body, "plain", _charset="utf-8"))
        if html:
            alternative.attach(MIMEText(html, "html", _charset="utf-8"))

        for item in attachments:
            msg.attach(self._build_file_part(item))

        for item in inline_images:
            msg.attach(self._build_inline_image(item))

        return msg

    @staticmethod
    def _build_file_part(attachment: Attachment) -> MIMEBase:
        data, name = EmailSender._read_attachment(attachment)
        part = MIMEBase("application", "octet-stream")
        part.set_payload(data)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=name)
        return part

    @staticmethod
    def _build_inline_image(attachment: Attachment) -> MIMEImage:
        data, name = EmailSender._read_attachment(attachment)
        image = MIMEImage(data)
        image.add_header("Content-ID", f"<{name}>")
        image.add_header("Content-Disposition", "inline", filename=name)
        return image

    # ------------------------------------------------------------------
    # SMTP transport
    # ------------------------------------------------------------------

    def _smtp_send(
        self,
        from_email: str,
        recipients: list[str],
        msg: MIMEMultipart,
    ) -> None:
        try:
            if self.use_ssl:
                smtp_class = smtplib.SMTP_SSL
            else:
                smtp_class = smtplib.SMTP

            with smtp_class(self.host, self.port) as smtp:
                smtp.ehlo(socket.gethostname())
                if self.use_tls and not self.use_ssl:
                    smtp.starttls()
                    smtp.ehlo(socket.gethostname())
                if self.username and self.password:
                    smtp.login(self.username, self.password)
                smtp.sendmail(from_email, recipients, msg.as_string())

            logger.info("Email sent to %s", recipients)
        except Exception as exc:
            logger.error("Failed to send email: %s", exc)
            raise SMTPSendError(str(exc)) from exc

    # ------------------------------------------------------------------
    # Template rendering
    # ------------------------------------------------------------------

    @staticmethod
    def _render_template(template_path: str, context: dict) -> str:
        path = Path(template_path).resolve()
        autoescape = path.suffix in (".html", ".htm")
        env = Environment(
            loader=FileSystemLoader(str(path.parent)),
            autoescape=autoescape,
        )
        return env.get_template(path.name).render(context)

    @staticmethod
    def _resolve(
        value: str | None,
        template_path: str | None,
        context: dict,
        strip_newlines: bool = False,
    ) -> str | None:
        if value is not None:
            return value
        if template_path is not None:
            rendered = EmailSender._render_template(template_path, context)
            if strip_newlines:
                rendered = "".join(rendered.splitlines())
            return rendered
        return None

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _to_list(value: Recipient | None) -> list[str]:
        if value is None:
            return []
        return [value] if isinstance(value, str) else list(value)

    @staticmethod
    def _read_attachment(attachment: Attachment) -> tuple[bytes, str]:
        """Return (raw_bytes, display_name) for any supported attachment form."""
        if isinstance(attachment, Path):
            return attachment.read_bytes(), attachment.name
        if isinstance(attachment, str) and not isinstance(attachment, bytes):
            # Plain path string
            path = Path(attachment)
            return path.read_bytes(), path.name

        source, name = attachment
        if isinstance(source, (str, Path)):
            return Path(source).read_bytes(), name
        if hasattr(source, "read"):
            return source.read(), name
        return source, name  # already bytes


# ------------------------------------------------------------------
# Exceptions
# ------------------------------------------------------------------

class EmailSenderError(SMTPException):
    pass


class MissingRecipientsError(EmailSenderError):
    pass


class SMTPSendError(EmailSenderError):
    pass
