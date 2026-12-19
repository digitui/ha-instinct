"""iMessage channel via a BlueBubbles server running on a Mac."""

from __future__ import annotations

from datetime import timedelta
import time
from typing import Any
from urllib.parse import quote
import uuid

import aiohttp

from homeassistant.const import CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from ..const import (
    CHANNEL_IMESSAGE,
    CONF_CHAT_GUID,
    CONF_INSTINCT_ADDRESS,
    CONF_SCAN_INTERVAL,
    CONF_SEND_METHOD,
    CONF_SERVER_URL,
    DEFAULT_SCAN_INTERVAL,
    LOGGER,
    METHOD_APPLESCRIPT,
)
from ..parsing import normalize_phone, parse_bluebubbles_messages
from . import Channel, ChannelAuthError, ChannelError

TIMEOUT = aiohttp.ClientTimeout(total=30)


class IMessageChannel(Channel):
    """Talk to Instinct over iMessage through BlueBubbles."""

    name = CHANNEL_IMESSAGE

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._session = async_get_clientsession(self.hass)
        self._chat_guid: str | None = self.data.get(CONF_CHAT_GUID) or None
        self._seen: set[str] = set()
        self._since_ms = 0
        self._unsub = None
        self._polling = False

    @property
    def _base(self) -> str:
        return self.data[CONF_SERVER_URL].rstrip("/")

    @property
    def _params(self) -> dict[str, str]:
        return {"password": self.data[CONF_PASSWORD]}

    @property
    def _handle(self) -> str:
        return normalize_phone(self.data[CONF_INSTINCT_ADDRESS])

    async def _request(self, method: str, path: str, **kwargs: Any) -> tuple[int, dict]:
        params = {**self._params, **kwargs.pop("params", {})}
        try:
            async with self._session.request(
                method, f"{self._base}{path}", params=params, timeout=TIMEOUT, **kwargs
            ) as resp:
                try:
                    body = await resp.json(content_type=None)
                except ValueError:
                    body = {}
                if resp.status == 401:
                    raise ChannelAuthError("BlueBubbles rejected the server password")
                return resp.status, body or {}
        except aiohttp.ClientError as err:
            raise ChannelError(f"Cannot reach BlueBubbles: {err}") from err
        except TimeoutError as err:
            raise ChannelError("Timed out talking to BlueBubbles") from err

    async def _resolve_chat(self) -> str:
        """Find the existing 1:1 chat with Instinct (prefix varies by macOS version)."""
        if self._chat_guid:
            return self._chat_guid
        for prefix in ("iMessage", "any", "SMS"):
            guid = f"{prefix};-;{self._handle}"
            status, _ = await self._request("GET", f"/api/v1/chat/{quote(guid, safe='')}")
            if status == 200:
                self._chat_guid = guid
                LOGGER.debug("Using iMessage chat %s", guid)
                return guid
        # No chat yet: AppleScript sending creates it on first message
        return f"iMessage;-;{self._handle}"

    async def async_validate(self) -> None:
        status, body = await self._request("GET", "/api/v1/ping")
        if status != 200:
            raise ChannelError(f"BlueBubbles ping failed ({status}): {body.get('message')}")

    async def async_send(self, text: str) -> None:
        chat = await self._resolve_chat()
        payload = {
            "chatGuid": chat,
            "tempGuid": f"temp-{uuid.uuid4()}",
            "message": text,
            "method": self.data.get(CONF_SEND_METHOD, METHOD_APPLESCRIPT),
        }
        status, body = await self._request("POST", "/api/v1/message/text", json=payload)
        if status != 200:
            err = (body.get("error") or {}).get("error") or body.get("message")
            raise ChannelError(f"BlueBubbles could not send ({status}): {err}")
        # Remember our own sent message so it is never treated as a reply
        if guid := (body.get("data") or {}).get("guid"):
            self._seen.add(guid)

    async def async_poll(self, _now=None) -> None:
        if self._polling:
            return
        self._polling = True
        try:
            chat = await self._resolve_chat()
            status, body = await self._request(
                "GET",
                f"/api/v1/chat/{quote(chat, safe='')}/message",
                params={
                    "limit": "25",
                    "sort": "DESC",
                    "after": str(self._since_ms),
                    "with": "attachment",
                },
            )
            if status == 404:
                self._chat_guid = self.data.get(CONF_CHAT_GUID) or None
                return
            if status != 200:
                LOGGER.debug("BlueBubbles poll returned %s", status)
                return
            new = parse_bluebubbles_messages(body.get("data") or [], self._seen, self._since_ms)
            for msg in new:
                self._seen.add(msg["id"])
                self._emit(msg["text"], message_id=msg["id"])
            if len(self._seen) > 500:
                self._seen = set(list(self._seen)[-200:])
        except ChannelError as err:
            LOGGER.warning("Instinct iMessage poll failed: %s", err)
        finally:
            self._polling = False

    async def async_start(self) -> None:
        # Only messages that arrive after Home Assistant starts count as replies
        self._since_ms = int(time.time() * 1000) - 5000
        interval = int(self.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        self._unsub = async_track_time_interval(
            self.hass, self.async_poll, timedelta(seconds=max(2, interval)), cancel_on_shutdown=True
        )

    async def async_stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
