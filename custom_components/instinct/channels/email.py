"""Email channel: SMTP to send, IMAP polling to receive."""

from __future__ import annotations

from datetime import timedelta
import email
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import imaplib
import smtplib
import ssl
from typing import Any

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.event import async_track_time_interval

from ..const import (
    CHANNEL_EMAIL,
    CONF_EMAIL_FROM,
    CONF_IMAP_HOST,
    CONF_IMAP_PORT,
    CONF_INSTINCT_ADDRESS,
    CONF_SCAN_INTERVAL,
    CONF_SMTP_HOST,
    CONF_SMTP_PORT,
    CONF_SMTP_SECURITY,
    CONF_SUBJECT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SUBJECT,
    LOGGER,
    SECURITY_SSL,
    SECURITY_STARTTLS,
)
from ..parsing import email_body_text, email_sender, same_address
from . import Channel, ChannelAuthError, ChannelError

TIMEOUT = 20


class EmailChannel(Channel):
    """Talk to Instinct by email."""

    name = CHANNEL_EMAIL

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._seen_uids: set[bytes] = set()
        self._primed = False
        self._unsub = None
        self._last_message_id: str | None = None
        self._polling = False

    @property
    def _instinct(self) -> str:
        return self.data[CONF_INSTINCT_ADDRESS].strip().lower()

    @property
    def _from(self) -> str:
        return self.data.get(CONF_EMAIL_FROM) or self.data[CONF_USERNAME]

    # ----- blocking helpers (run in executor) -----

    def _smtp(self) -> smtplib.SMTP:
        host, port = self.data[CONF_SMTP_HOST], int(self.data[CONF_SMTP_PORT])
        security = self.data.get(CONF_SMTP_SECURITY, SECURITY_STARTTLS)
        context = ssl.create_default_context()
        try:
            if security == SECURITY_SSL:
                server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context)
            else:
                server = smtplib.SMTP(host, port, timeout=TIMEOUT)
                if security == SECURITY_STARTTLS:
                    server.starttls(context=context)
            server.login(self.data[CONF_USERNAME], self.data[CONF_PASSWORD])
        except smtplib.SMTPAuthenticationError as err:
            raise ChannelAuthError(f"SMTP login failed: {err}") from err
        except (OSError, smtplib.SMTPException) as err:
            raise ChannelError(f"SMTP error: {err}") from err
        return server

    def _imap(self) -> imaplib.IMAP4_SSL:
        try:
            client = imaplib.IMAP4_SSL(
                self.data[CONF_IMAP_HOST], int(self.data[CONF_IMAP_PORT]), timeout=TIMEOUT
            )
            client.login(self.data[CONF_USERNAME], self.data[CONF_PASSWORD])
        except imaplib.IMAP4.error as err:
            raise ChannelAuthError(f"IMAP login failed: {err}") from err
        except OSError as err:
            raise ChannelError(f"IMAP error: {err}") from err
        return client

    def _validate(self) -> None:
        self._smtp().quit()
        imap = self._imap()
        try:
            imap.select("INBOX", readonly=True)
        finally:
            imap.logout()

    def _send(self, text: str) -> None:
        msg = EmailMessage()
        msg["From"] = self._from
        msg["To"] = self._instinct
        msg["Subject"] = self.data.get(CONF_SUBJECT) or DEFAULT_SUBJECT
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="home-assistant.local")
        if self._last_message_id:
            msg["In-Reply-To"] = self._last_message_id
            msg["References"] = self._last_message_id
        msg.set_content(text)
        server = self._smtp()
        try:
            server.send_message(msg)
        except smtplib.SMTPException as err:
            raise ChannelError(f"SMTP send failed: {err}") from err
        finally:
            try:
                server.quit()
            except smtplib.SMTPException:
                pass

    def _poll(self) -> list[tuple[str, dict[str, Any]]]:
        imap = self._imap()
        found: list[tuple[str, dict[str, Any]]] = []
        try:
            imap.select("INBOX")
            status, data = imap.uid("search", None, "FROM", f'"{self._instinct}"')
            if status != "OK":
                return found
            uids = data[0].split() if data and data[0] else []
            if not self._primed:
                # Don't replay old mail on startup
                self._seen_uids.update(uids)
                self._primed = True
                return found
            for uid in uids:
                if uid in self._seen_uids:
                    continue
                self._seen_uids.add(uid)
                status, parts = imap.uid("fetch", uid, "(BODY.PEEK[])")
                if status != "OK" or not parts or not isinstance(parts[0], tuple):
                    continue
                msg = email.message_from_bytes(parts[0][1])
                if not same_address(email_sender(msg), self._instinct):
                    continue
                imap.uid("store", uid, "+FLAGS", "(\\Seen)")
                if msg_id := msg.get("Message-ID"):
                    self._last_message_id = msg_id
                text = email_body_text(msg)
                if text:
                    found.append(
                        (text, {"subject": msg.get("Subject", ""), "message_id": msg_id})
                    )
        finally:
            try:
                imap.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
        return found

    # ----- async API -----

    async def async_validate(self) -> None:
        await self.hass.async_add_executor_job(self._validate)

    async def async_send(self, text: str) -> None:
        await self.hass.async_add_executor_job(self._send, text)

    async def async_poll(self, _now=None) -> None:
        if self._polling:
            return
        self._polling = True
        try:
            for text, meta in await self.hass.async_add_executor_job(self._poll):
                self._emit(text, **meta)
        except ChannelError as err:
            LOGGER.warning("Instinct email poll failed: %s", err)
        finally:
            self._polling = False

    async def async_start(self) -> None:
        await self.async_poll()
        interval = int(self.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        self._unsub = async_track_time_interval(
            self.hass, self.async_poll, timedelta(seconds=interval), cancel_on_shutdown=True
        )

    async def async_stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
