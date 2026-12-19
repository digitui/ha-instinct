"""Messaging channels used to reach Instinct."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from homeassistant.core import HomeAssistant

from ..const import (
    CHANNEL_EMAIL,
    CHANNEL_IMESSAGE,
    CHANNEL_SIGNAL,
    CHANNEL_TELEGRAM,
    CHANNEL_WHATSAPP,
)

# on_message(text, metadata)
MessageCallback = Callable[[str, dict[str, Any]], None]


class ChannelError(Exception):
    """Generic channel failure (network, server)."""


class ChannelAuthError(ChannelError):
    """Credentials rejected."""


class Channel:
    """Base class for a way of talking to Instinct."""

    name = "base"

    def __init__(
        self,
        hass: HomeAssistant,
        data: Mapping[str, Any],
        options: Mapping[str, Any],
        on_message: MessageCallback | None = None,
    ) -> None:
        self.hass = hass
        self.data = data
        self.options = options
        self._on_message = on_message or (lambda text, meta: None)

    async def async_validate(self) -> None:
        """Check credentials/connectivity. Raise ChannelError/ChannelAuthError."""
        raise NotImplementedError

    async def async_start(self) -> None:
        """Start listening for Instinct's messages."""

    async def async_stop(self) -> None:
        """Stop listening."""

    async def async_send(self, text: str) -> None:
        """Send a message to Instinct."""
        raise NotImplementedError

    def _emit(self, text: str, **meta: Any) -> None:
        meta.setdefault("channel", self.name)
        self._on_message(text, meta)


def channel_class(channel: str) -> type[Channel]:
    if channel == CHANNEL_EMAIL:
        from .email import EmailChannel

        return EmailChannel
    if channel == CHANNEL_IMESSAGE:
        from .imessage import IMessageChannel

        return IMessageChannel
    if channel == CHANNEL_WHATSAPP:
        from .whatsapp import WhatsAppChannel

        return WhatsAppChannel
    if channel == CHANNEL_SIGNAL:
        from .signal import SignalChannel

        return SignalChannel
    if channel == CHANNEL_TELEGRAM:
        from .telegram import TelegramChannel

        return TelegramChannel
    raise ValueError(f"Unknown channel {channel}")
