"""Config flow for Instinct: choose iMessage, WhatsApp or email."""

from __future__ import annotations

import secrets
from typing import Any

try:  # Home Assistant 2026.x+ replaced voluptuous with probatio
    import probatio as vol
except ImportError:  # pragma: no cover - older Home Assistant
    import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .channels import ChannelAuthError, ChannelError, channel_class
from .const import (
    CHANNEL_EMAIL,
    CHANNEL_IMESSAGE,
    CHANNEL_WHATSAPP,
    CONF_ACCESS_TOKEN,
    CONF_ANNOUNCE_ENTITIES,
    CONF_ANNOUNCE_LATE,
    CONF_APP_SECRET,
    CONF_CHANNEL,
    CONF_CHAT_GUID,
    CONF_EMAIL_FROM,
    CONF_IMAP_HOST,
    CONF_IMAP_PORT,
    CONF_INSTINCT_ADDRESS,
    CONF_PHONE_NUMBER_ID,
    CONF_PREFIX,
    CONF_REPLY_WAIT,
    CONF_SCAN_INTERVAL,
    CONF_SEND_METHOD,
    CONF_SERVER_URL,
    CONF_SMTP_HOST,
    CONF_SMTP_PORT,
    CONF_SMTP_SECURITY,
    CONF_SUBJECT,
    CONF_VERIFY_TOKEN,
    CONF_WEBHOOK_ID,
    DEFAULT_REPLY_WAIT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SUBJECT,
    DOMAIN,
    LOGGER,
    METHOD_APPLESCRIPT,
    METHOD_PRIVATE_API,
    SECURITY_NONE,
    SECURITY_SSL,
    SECURITY_STARTTLS,
)
from .parsing import normalize_phone

TITLES = {CHANNEL_IMESSAGE: "iMessage", CHANNEL_WHATSAPP: "WhatsApp", CHANNEL_EMAIL: "Email"}

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
EMAIL = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))
TEL = TextSelector(TextSelectorConfig(type=TextSelectorType.TEL))


def _port() -> NumberSelector:
    return NumberSelector(NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX))


def _imessage_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_INSTINCT_ADDRESS): TextSelector(),
            vol.Required(CONF_SERVER_URL): URL,
            vol.Required(CONF_PASSWORD): PASSWORD,
            vol.Required(CONF_SEND_METHOD, default=METHOD_APPLESCRIPT): SelectSelector(
                SelectSelectorConfig(
                    options=[METHOD_APPLESCRIPT, METHOD_PRIVATE_API],
                    translation_key="send_method",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_CHAT_GUID): TextSelector(),
        }
    )


def _whatsapp_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_INSTINCT_ADDRESS): TEL,
            vol.Required(CONF_PHONE_NUMBER_ID): TextSelector(),
            vol.Required(CONF_ACCESS_TOKEN): PASSWORD,
            vol.Optional(CONF_APP_SECRET): PASSWORD,
        }
    )


def _email_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_INSTINCT_ADDRESS): EMAIL,
            vol.Required(CONF_USERNAME): TextSelector(),
            vol.Required(CONF_PASSWORD): PASSWORD,
            vol.Optional(CONF_EMAIL_FROM): EMAIL,
            vol.Required(CONF_SMTP_HOST): TextSelector(),
            vol.Required(CONF_SMTP_PORT, default=587): _port(),
            vol.Required(CONF_SMTP_SECURITY, default=SECURITY_STARTTLS): SelectSelector(
                SelectSelectorConfig(
                    options=[SECURITY_STARTTLS, SECURITY_SSL, SECURITY_NONE],
                    translation_key="smtp_security",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_IMAP_HOST): TextSelector(),
            vol.Required(CONF_IMAP_PORT, default=993): _port(),
            vol.Optional(CONF_SUBJECT, default=DEFAULT_SUBJECT): TextSelector(),
        }
    )


SCHEMAS = {
    CHANNEL_IMESSAGE: _imessage_schema,
    CHANNEL_WHATSAPP: _whatsapp_schema,
    CHANNEL_EMAIL: _email_schema,
}


class InstinctConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick how to reach Instinct."""
        return self.async_show_menu(
            step_id="user", menu_options=[CHANNEL_IMESSAGE, CHANNEL_WHATSAPP, CHANNEL_EMAIL]
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the connection details of an existing entry."""
        entry = self._get_reconfigure_entry()
        return await self._async_channel_step(entry.data[CONF_CHANNEL], None)

    async def async_step_imessage(self, user_input=None) -> ConfigFlowResult:
        return await self._async_channel_step(CHANNEL_IMESSAGE, user_input)

    async def async_step_whatsapp(self, user_input=None) -> ConfigFlowResult:
        return await self._async_channel_step(CHANNEL_WHATSAPP, user_input)

    async def async_step_email(self, user_input=None) -> ConfigFlowResult:
        return await self._async_channel_step(CHANNEL_EMAIL, user_input)

    async def _async_channel_step(
        self, channel: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        reconfiguring = self.source == SOURCE_RECONFIGURE
        existing = self._get_reconfigure_entry().data if reconfiguring else {}

        if user_input is not None:
            data: dict[str, Any] = {**existing, **user_input, CONF_CHANNEL: channel}
            for key in (CONF_SMTP_PORT, CONF_IMAP_PORT):
                if key in data:
                    data[key] = int(data[key])
            if CONF_SERVER_URL in data:
                data[CONF_SERVER_URL] = data[CONF_SERVER_URL].rstrip("/")
            address = data[CONF_INSTINCT_ADDRESS].strip()
            data[CONF_INSTINCT_ADDRESS] = (
                address.lower() if channel == CHANNEL_EMAIL else normalize_phone(address)
            )

            await self.async_set_unique_id(f"{channel}_{data[CONF_INSTINCT_ADDRESS]}")
            if reconfiguring:
                self._abort_if_unique_id_mismatch()
            else:
                self._abort_if_unique_id_configured()

            try:
                await channel_class(channel)(self.hass, data, {}).async_validate()
            except ChannelAuthError:
                errors["base"] = "invalid_auth"
            except ChannelError as err:
                LOGGER.debug("Instinct validation failed: %s", err)
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected error validating Instinct connection")
                errors["base"] = "unknown"
            else:
                if channel == CHANNEL_WHATSAPP:
                    data.setdefault(CONF_WEBHOOK_ID, webhook.async_generate_id())
                    data.setdefault(CONF_VERIFY_TOKEN, secrets.token_urlsafe(16))
                if reconfiguring:
                    return self.async_update_reload_and_abort(
                        self._get_reconfigure_entry(), data=data
                    )
                self._data = data
                if channel == CHANNEL_WHATSAPP:
                    return await self.async_step_whatsapp_webhook()
                return self._create()

        suggested = user_input or {
            k: v for k, v in existing.items() if k not in (CONF_PASSWORD, CONF_ACCESS_TOKEN, CONF_APP_SECRET)
        }
        return self.async_show_form(
            step_id=channel,
            data_schema=self.add_suggested_values_to_schema(SCHEMAS[channel](), suggested),
            errors=errors,
        )

    async def async_step_whatsapp_webhook(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the callback URL and verify token to paste into Meta."""
        if user_input is not None:
            return self._create()
        try:
            url = webhook.async_generate_url(self.hass, self._data[CONF_WEBHOOK_ID])
        except Exception:  # noqa: BLE001  NoURLAvailableError
            url = f"https://<your-home-assistant-url>{webhook.async_generate_path(self._data[CONF_WEBHOOK_ID])}"
        return self.async_show_form(
            step_id="whatsapp_webhook",
            data_schema=vol.Schema({}),
            description_placeholders={
                "webhook_url": url,
                "verify_token": self._data[CONF_VERIFY_TOKEN],
            },
        )

    def _create(self) -> ConfigFlowResult:
        channel = self._data[CONF_CHANNEL]
        return self.async_create_entry(
            title=f"Instinct ({TITLES[channel]})",
            data=self._data,
            options={
                CONF_REPLY_WAIT: DEFAULT_REPLY_WAIT,
                CONF_ANNOUNCE_LATE: True,
                CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return InstinctOptionsFlow()


class InstinctOptionsFlow(OptionsFlow):
    """Voice and polling behaviour."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            for key in (CONF_REPLY_WAIT, CONF_SCAN_INTERVAL):
                if key in user_input:
                    user_input[key] = int(user_input[key])
            return self.async_create_entry(title="", data=user_input)

        opts = self.config_entry.options
        fields: dict[Any, Any] = {
            vol.Required(
                CONF_REPLY_WAIT, default=opts.get(CONF_REPLY_WAIT, DEFAULT_REPLY_WAIT)
            ): NumberSelector(
                NumberSelectorConfig(min=0, max=120, step=1, unit_of_measurement="s")
            ),
            vol.Required(
                CONF_ANNOUNCE_LATE, default=opts.get(CONF_ANNOUNCE_LATE, True)
            ): BooleanSelector(),
            vol.Optional(
                CONF_ANNOUNCE_ENTITIES,
                description={"suggested_value": opts.get(CONF_ANNOUNCE_ENTITIES)},
            ): EntitySelector(EntitySelectorConfig(domain="assist_satellite", multiple=True)),
            vol.Optional(
                CONF_PREFIX, description={"suggested_value": opts.get(CONF_PREFIX)}
            ): TextSelector(),
        }
        if self.config_entry.data[CONF_CHANNEL] != CHANNEL_WHATSAPP:
            fields[
                vol.Required(
                    CONF_SCAN_INTERVAL, default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                )
            ] = NumberSelector(
                NumberSelectorConfig(
                    min=2, max=600, step=1, unit_of_measurement="s", mode=NumberSelectorMode.BOX
                )
            )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))
