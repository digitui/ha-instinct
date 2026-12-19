"""Shared logic: send to Instinct, collect replies, announce late answers."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .channels import Channel
from .const import (
    CONF_ANNOUNCE_ENTITIES,
    CONF_ANNOUNCE_LATE,
    CONF_PREFIX,
    EVENT_MESSAGE,
    LOGGER,
    REPLY_SETTLE_SECONDS,
    SIGNAL_MESSAGE,
)

LATE_TARGET_TTL = 30 * 60  # announce late replies to a satellite for 30 min


@dataclass
class InstinctMessage:
    text: str
    received: datetime
    direction: str  # "in" or "out"
    meta: dict[str, Any] = field(default_factory=dict)


class InstinctBridge:
    """One per config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, channel: Channel) -> None:
        self.hass = hass
        self.entry = entry
        self.channel = channel
        self.history: deque[InstinctMessage] = deque(maxlen=20)
        self.last_received: InstinctMessage | None = None
        self.last_sent: InstinctMessage | None = None
        self._listeners: list[asyncio.Queue[str]] = []
        self._late_targets: dict[str, float] = {}  # satellite entity_id -> expiry

    @property
    def signal(self) -> str:
        return SIGNAL_MESSAGE.format(self.entry.entry_id)

    async def async_send(self, text: str) -> None:
        prefix = self.entry.options.get(CONF_PREFIX) or ""
        await self.channel.async_send(f"{prefix}{text}")
        self.last_sent = InstinctMessage(text, dt_util.utcnow(), "out")
        self.history.append(self.last_sent)
        async_dispatcher_send(self.hass, self.signal)

    async def async_ask(
        self, text: str, timeout: float, device_id: str | None = None
    ) -> str | None:
        """Send and wait up to `timeout` seconds for Instinct's reply.

        Returns the reply (follow-up texts that arrive in quick succession are
        joined), or None if Instinct hasn't answered yet. In that case the asking
        satellite (if any) will have the reply announced when it arrives.
        """
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._listeners.append(queue)
        try:
            await self.async_send(text)
            try:
                first = await asyncio.wait_for(queue.get(), timeout)
            except TimeoutError:
                self._remember_late_target(device_id)
                return None
            parts = [first]
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    parts.append(await asyncio.wait_for(queue.get(), REPLY_SETTLE_SECONDS))
                except TimeoutError:
                    break
            return "\n".join(parts)
        finally:
            self._listeners.remove(queue)

    def _remember_late_target(self, device_id: str | None) -> None:
        if not device_id or not self.entry.options.get(CONF_ANNOUNCE_LATE, True):
            return
        registry = er.async_get(self.hass)
        for ent in er.async_entries_for_device(registry, device_id):
            if ent.domain == "assist_satellite":
                self._late_targets[ent.entity_id] = time.monotonic() + LATE_TARGET_TTL

    @callback
    def async_handle_message(self, text: str, meta: dict[str, Any]) -> None:
        """Called by the channel for every message from Instinct."""
        LOGGER.debug("Message from Instinct: %s", text)
        msg = InstinctMessage(text, dt_util.utcnow(), "in", meta)
        self.last_received = msg
        self.history.append(msg)
        self.hass.bus.async_fire(
            EVENT_MESSAGE,
            {"entry_id": self.entry.entry_id, "message": text, **meta},
        )
        async_dispatcher_send(self.hass, self.signal)

        if self._listeners:
            for queue in self._listeners:
                queue.put_nowait(text)
            return
        self._announce(text)

    def _announce(self, text: str) -> None:
        """Speak an unsolicited/late reply on satellites."""
        now = time.monotonic()
        self._late_targets = {e: t for e, t in self._late_targets.items() if t > now}
        targets = set(self._late_targets) | set(
            self.entry.options.get(CONF_ANNOUNCE_ENTITIES) or []
        )
        if not targets or not self.hass.services.has_service("assist_satellite", "announce"):
            return
        self.hass.async_create_task(
            self.hass.services.async_call(
                "assist_satellite",
                "announce",
                {"message": f"Instinct says: {text}"},
                target={"entity_id": sorted(targets)},
                blocking=False,
            )
        )
