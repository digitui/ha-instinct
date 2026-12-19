"""Instinct: talk to the Instinct personal assistant over iMessage, WhatsApp or email."""

from __future__ import annotations

try:  # Home Assistant 2026.x+ replaced voluptuous with probatio
    import probatio as vol
except ImportError:  # pragma: no cover - older Home Assistant
    import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .bridge import InstinctBridge
from .channels import ChannelAuthError, ChannelError, channel_class
from .const import (
    CONF_CHANNEL,
    CONF_REPLY_WAIT,
    DEFAULT_REPLY_WAIT,
    DOMAIN,
    SERVICE_ASK,
    SERVICE_SEND,
)

PLATFORMS = [Platform.CONVERSATION, Platform.NOTIFY, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type InstinctConfigEntry = ConfigEntry[InstinctBridge]

ATTR_ENTRY = "config_entry_id"
ATTR_MESSAGE = "message"
ATTR_TIMEOUT = "timeout"

SEND_SCHEMA = vol.Schema(
    {vol.Required(ATTR_MESSAGE): cv.string, vol.Optional(ATTR_ENTRY): cv.string}
)
ASK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_MESSAGE): cv.string,
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional(ATTR_TIMEOUT): vol.All(vol.Coerce(float), vol.Range(min=1, max=600)),
    }
)


def _bridge(hass: HomeAssistant, entry_id: str | None) -> InstinctBridge:
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED and (entry_id is None or e.entry_id == entry_id)
    ]
    if not entries:
        raise ServiceValidationError("No loaded Instinct connection found")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the instinct.send and instinct.ask actions."""

    async def send(call: ServiceCall) -> None:
        bridge = _bridge(hass, call.data.get(ATTR_ENTRY))
        try:
            await bridge.async_send(call.data[ATTR_MESSAGE])
        except ChannelError as err:
            raise HomeAssistantError(f"Could not message Instinct: {err}") from err

    async def ask(call: ServiceCall) -> ServiceResponse:
        bridge = _bridge(hass, call.data.get(ATTR_ENTRY))
        timeout = call.data.get(
            ATTR_TIMEOUT, bridge.entry.options.get(CONF_REPLY_WAIT, DEFAULT_REPLY_WAIT)
        )
        try:
            reply = await bridge.async_ask(call.data[ATTR_MESSAGE], float(timeout))
        except ChannelError as err:
            raise HomeAssistantError(f"Could not message Instinct: {err}") from err
        return {"answered": reply is not None, "reply": reply}

    hass.services.async_register(DOMAIN, SERVICE_SEND, send, schema=SEND_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_ASK, ask, schema=ASK_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: InstinctConfigEntry) -> bool:
    """Set up an Instinct connection."""
    # Channel modules (e.g. Telethon for Telegram) are imported off the event loop
    cls = await hass.async_add_import_executor_job(channel_class, entry.data[CONF_CHANNEL])
    channel = cls(hass, entry.data, entry.options)
    try:
        await channel.async_validate()
    except ChannelAuthError as err:
        raise ConfigEntryError(
            f"{err}. Use Reconfigure to update the credentials."
        ) from err
    except ChannelError as err:
        raise ConfigEntryNotReady(str(err)) from err

    bridge = InstinctBridge(hass, entry, channel)
    channel._on_message = bridge.async_handle_message  # noqa: SLF001
    entry.runtime_data = bridge

    await channel.async_start()
    entry.async_on_unload(channel.async_stop)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: InstinctConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: InstinctConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
