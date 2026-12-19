"""Notify entity: send a message to Instinct."""

from __future__ import annotations

from homeassistant.components.notify import NotifyEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import InstinctConfigEntry
from .channels import ChannelError
from .entity import InstinctEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: InstinctConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([InstinctNotifyEntity(entry)])


class InstinctNotifyEntity(InstinctEntity, NotifyEntity):
    _attr_translation_key = "message"

    def __init__(self, entry: InstinctConfigEntry) -> None:
        super().__init__(entry, "notify")

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        text = f"{title}\n{message}" if title else message
        try:
            await self.bridge.async_send(text)
        except ChannelError as err:
            raise HomeAssistantError(f"Could not message Instinct: {err}") from err
