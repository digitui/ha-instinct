"""Base entity for Instinct."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import Entity

from .const import CONF_CHANNEL, DOMAIN

if TYPE_CHECKING:
    from . import InstinctConfigEntry
    from .bridge import InstinctBridge

CHANNEL_NAMES = {
    "imessage": "iMessage",
    "whatsapp": "WhatsApp",
    "email": "Email",
    "signal": "Signal",
    "telegram": "Telegram",
}


class InstinctEntity(Entity):
    """Shared device info."""

    _attr_has_entity_name = True

    def __init__(self, entry: InstinctConfigEntry, key: str) -> None:
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Instinct",
            model=f"Personal assistant via {CHANNEL_NAMES.get(entry.data[CONF_CHANNEL], '')}",
            entry_type=dr.DeviceEntryType.SERVICE,
            configuration_url="https://app.instinct.com",
        )

    @property
    def bridge(self) -> InstinctBridge:
        return self.entry.runtime_data
