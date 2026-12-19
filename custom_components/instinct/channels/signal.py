"""Signal channel via signal-cli-rest-api, linked to your own Signal account."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import aiohttp

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from ..const import (
    CHANNEL_SIGNAL,
    CONF_INSTINCT_ADDRESS,
    CONF_SCAN_INTERVAL,
    CONF_SERVER_URL,
    CONF_SIGNAL_NUMBER,
    DEFAULT_SCAN_INTERVAL,
    LOGGER,
)
from ..parsing import parse_signal_envelope, signal_sender_matches
from . import Channel, ChannelError

TIMEOUT = aiohttp.ClientTimeout(total=30)
MODE_JSON_RPC = "json-rpc"


class SignalNotLinked(ChannelError):
    """The server doesn't have the account linked yet."""


class SignalChannel(Channel):
    """Talk to Instinct on Signal as yourself (linked device)."""

    name = CHANNEL_SIGNAL

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._session = async_get_clientsession(self.hass)
        self._mode: str | None = None
        self._seen: list[str] = []
        self._task: asyncio.Task | None = None
        self._unsub = None
        self._polling = False

    @property
    def _base(self) -> str:
        return self.data[CONF_SERVER_URL].rstrip("/")

    @property
    def _account(self) -> str:
        return quote(self.data[CONF_SIGNAL_NUMBER], safe="")

    async def _get(self, path: str, **kwargs: Any) -> Any:
        try:
            async with self._session.get(
                f"{self._base}{path}", timeout=kwargs.pop("timeout", TIMEOUT), **kwargs
            ) as resp:
                body = await resp.json(content_type=None)
                if resp.status >= 400:
                    msg = body.get("error") if isinstance(body, dict) else body
                    raise ChannelError(f"signal-cli-rest-api error {resp.status}: {msg}")
                return body
        except aiohttp.ClientError as err:
            raise ChannelError(f"Cannot reach signal-cli-rest-api: {err}") from err
        except TimeoutError as err:
            raise ChannelError("Timed out talking to signal-cli-rest-api") from err

    async def async_about(self) -> dict[str, Any]:
        about = await self._get("/v1/about")
        self._mode = (about or {}).get("mode")
        return about or {}

    async def async_linked_accounts(self) -> list[str]:
        return list(await self._get("/v1/accounts") or [])

    def link_url(self, device_name: str) -> str:
        return f"{self._base}/v1/qrcodelink?device_name={quote(device_name)}"

    async def async_validate(self) -> None:
        await self.async_about()
        accounts = await self.async_linked_accounts()
        if self.data[CONF_SIGNAL_NUMBER] not in accounts:
            raise SignalNotLinked(
                f"{self.data[CONF_SIGNAL_NUMBER]} is not linked on this signal-cli-rest-api"
            )

    async def async_send(self, text: str) -> None:
        payload = {
            "message": text,
            "number": self.data[CONF_SIGNAL_NUMBER],
            "recipients": [self.data[CONF_INSTINCT_ADDRESS]],
        }
        try:
            async with self._session.post(
                f"{self._base}/v2/send", json=payload, timeout=TIMEOUT
            ) as resp:
                if resp.status >= 400:
                    body = await resp.json(content_type=None)
                    raise ChannelError(
                        f"Signal send failed ({resp.status}): {(body or {}).get('error')}"
                    )
        except aiohttp.ClientError as err:
            raise ChannelError(f"Cannot reach signal-cli-rest-api: {err}") from err
        except TimeoutError as err:
            raise ChannelError("Timed out sending on Signal") from err

    # ----- receiving -----

    def _handle_items(self, items: Any) -> None:
        if isinstance(items, dict):
            items = [items]
        for item in items or []:
            msg = parse_signal_envelope(item)
            if not msg or msg["group"]:
                continue
            if not signal_sender_matches(msg, self.data[CONF_INSTINCT_ADDRESS]):
                LOGGER.debug("Ignoring Signal message from %s", msg["source"])
                continue
            if msg["id"] in self._seen:
                continue
            self._seen = [*self._seen[-100:], msg["id"]]
            self._emit(msg["text"], message_id=msg["id"])

    async def async_poll(self, _now=None) -> None:
        """normal/native mode: fetch queued messages over REST."""
        if self._polling:
            return
        self._polling = True
        try:
            items = await self._get(
                f"/v1/receive/{self._account}",
                params={"timeout": "1", "ignore_attachments": "true", "ignore_stories": "true"},
                timeout=aiohttp.ClientTimeout(total=60),
            )
            self._handle_items(items)
        except ChannelError as err:
            LOGGER.warning("Instinct Signal receive failed: %s", err)
        finally:
            self._polling = False

    async def _websocket_loop(self) -> None:
        """json-rpc mode: stay subscribed to the receive websocket."""
        url = f"{self._base}/v1/receive/{self._account}".replace("http", "ws", 1)
        delay = 2
        while True:
            try:
                async with self._session.ws_connect(url, heartbeat=30) as ws:
                    LOGGER.debug("Connected to Signal receive websocket")
                    delay = 2
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                self._handle_items(msg.json())
                            except ValueError:
                                continue
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, TimeoutError) as err:
                LOGGER.warning("Signal websocket error: %s (retrying in %ss)", err, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def async_start(self) -> None:
        if self._mode is None:
            await self.async_about()
        if self._mode == MODE_JSON_RPC:
            self._task = self.hass.async_create_background_task(
                self._websocket_loop(), "instinct_signal_receive"
            )
        else:
            interval = int(self.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            self._unsub = async_track_time_interval(
                self.hass, self.async_poll, timedelta(seconds=max(2, interval)),
                cancel_on_shutdown=True,
            )

    async def async_stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        if self._unsub:
            self._unsub()
            self._unsub = None
