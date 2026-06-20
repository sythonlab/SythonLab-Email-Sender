# -*- coding: utf-8 -*-

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .sender import Attachment, EmailSender, Recipient

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(thread_name_prefix="email-sender")


class Email:
    """
    High-level email helper built on top of EmailSender.

    Resolves Jinja2 templates by convention from an *action* name::

        {template_dir}/{action}/subject.txt   (required)
        {template_dir}/{action}/body.txt      (plain text, optional)
        {template_dir}/{action}/body.html     (HTML, optional)

    At least one of body.txt or body.html must exist for each action.

    Example setup::

        from sythonlab_email_sender.sender import EmailSender
        from sythonlab_email_sender.emails import Email

        smtp = EmailSender(host="smtp.example.com", port=587,
                           username="user", password="secret")

        email = Email(smtp=smtp,
                      template_dir="/app/templates/emails",
                      default_from="noreply@example.com")

    Sending::

        # Sync
        email.send("alice@example.com", action="welcome", context={"name": "Alice"})

        # Async (inside an async function)
        await email.send_async("alice@example.com", action="welcome", context={"name": "Alice"})

        # Fire-and-forget from sync code
        email.send_nowait("alice@example.com", action="welcome", context={"name": "Alice"})
    """

    def __init__(
        self,
        smtp: EmailSender,
        template_dir: str | Path,
        default_from: str,
    ) -> None:
        """
        :param smtp:          Configured EmailSender instance.
        :param template_dir:  Root directory that contains action sub-folders.
        :param default_from:  Default sender address used when from_email is omitted.
        """
        self._smtp = smtp
        self._template_dir = Path(template_dir)
        self._default_from = default_from

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def send(
        self,
        to: Recipient,
        action: str,
        context: dict,
        *,
        from_email: str | None = None,
        cc: Recipient | None = None,
        bcc: Recipient | None = None,
        attachments: list[Attachment] | None = None,
        inline_images: list[Attachment] | None = None,
    ) -> None:
        """Send synchronously — blocks until the SMTP handshake completes."""
        self._smtp.send(
            from_email=from_email or self._default_from,
            to=to,
            subject_template=self._require_tpl(action, "subject.txt"),
            body_template=self._optional_tpl(action, "body.txt"),
            html_template=self._optional_tpl(action, "body.html"),
            context=context,
            cc=cc,
            bcc=bcc,
            attachments=attachments,
            inline_images=inline_images,
        )

    async def send_async(
        self,
        to: Recipient,
        action: str,
        context: dict,
        *,
        from_email: str | None = None,
        cc: Recipient | None = None,
        bcc: Recipient | None = None,
        attachments: list[Attachment] | None = None,
        inline_images: list[Attachment] | None = None,
    ) -> None:
        """
        Send asynchronously — awaitable, non-blocking.

        Runs the blocking SMTP call on a thread-pool so the event loop is
        never stalled.  Exceptions propagate to the caller as normal.
        """
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            _executor,
            lambda: self.send(
                to, action, context,
                from_email=from_email,
                cc=cc,
                bcc=bcc,
                attachments=attachments,
                inline_images=inline_images,
            ),
        )

    def send_nowait(
        self,
        to: Recipient,
        action: str,
        context: dict,
        *,
        from_email: str | None = None,
        cc: Recipient | None = None,
        bcc: Recipient | None = None,
        attachments: list[Attachment] | None = None,
        inline_images: list[Attachment] | None = None,
    ) -> None:
        """
        Fire-and-forget from synchronous code.

        Submits the send to the thread-pool and returns immediately.
        Failures are logged but never raised — use send() or send_async()
        if you need error propagation.
        """
        future = _executor.submit(
            self.send,
            to, action, context,
            from_email=from_email,
            cc=cc,
            bcc=bcc,
            attachments=attachments,
            inline_images=inline_images,
        )
        future.add_done_callback(self._on_send_done)

    # ------------------------------------------------------------------
    # Template resolution
    # ------------------------------------------------------------------

    def _require_tpl(self, action: str, filename: str) -> str:
        path = self._template_dir / action / filename
        if not path.exists():
            raise FileNotFoundError(f"Required email template not found: {path}")
        return str(path)

    def _optional_tpl(self, action: str, filename: str) -> str | None:
        path = self._template_dir / action / filename
        return str(path) if path.exists() else None

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    @staticmethod
    def _on_send_done(future) -> None:
        exc = future.exception()
        if exc:
            logger.error("Background email send failed: %s", exc, exc_info=exc)
