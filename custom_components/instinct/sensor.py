"""Sensors showing the latest messages to and from Instinct."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import InstinctConfigEntry
from .entity import InstinctEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: InstinctConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(
        [InstinctMessageSensor(entry, "in"), InstinctMessageSensor(entry, "out")]
    )


class InstinctMessageSensor(InstinctEntity, SensorEntity):
    """Last message received from (or sent to) Instinct."""

    _attr_should_poll = False

    def __init__(self, entry: InstinctConfigEntry, direction: str) -> None:
        self._direction = direction
        key = "last_reply" if direction == "in" else "last_sent"
        super().__init__(entry, key)
        self._attr_translation_key = key
        self._attr_icon = "mdi:message-reply-text" if direction == "in" else "mdi:message-arrow-right"

    @property
    def _msg(self):
        b = self.bridge
        return b.last_received if self._direction == "in" else b.last_sent

    @property
    def native_value(self) -> str | None:
        if (msg := self._msg) is None:
            return None
        return msg.text if len(msg.text) <= 255 else msg.text[:252] + "..."

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if (msg := self._msg) is None:
            return None
        attrs: dict[str, Any] = {"full_text": msg.text, "time": msg.received.isoformat()}
        if self._direction == "in":
            attrs["history"] = [
                {"direction": m.direction, "text": m.text, "time": m.received.isoformat()}
                for m in list(self.bridge.history)[-10:]
            ]
        return attrs

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.bridge.signal, self._updated)
        )

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()
