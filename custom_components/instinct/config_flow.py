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
    CHANNEL_SIGNAL,
    CHANNEL_TELEGRAM,
    CHANNEL_WHATSAPP,
    CHANNELS,
    CONF_ACCESS_TOKEN,
    CONF_API_HASH,
    CONF_API_ID,
    CONF_CODE,
    CONF_PHONE,
    CONF_SESSION,
    CONF_SIGNAL_NUMBER,
    SIGNAL_DEVICE_NAME,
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

TITLES = {
    CHANNEL_TELEGRAM: "Telegram",
    CHANNEL_SIGNAL: "Signal",
    CHANNEL_IMESSAGE: "iMessage",
    CHANNEL_WHATSAPP: "WhatsApp",
    CHANNEL_EMAIL: "Email",
}
PLACEHOLDERS = {
    CHANNEL_TELEGRAM: {"api_url": "https://my.telegram.org"},
    CHANNEL_SIGNAL: {"docs_url": "https://github.com/bbernhard/signal-cli-rest-api"},
}
SECRET_KEYS = (CONF_PASSWORD, CONF_ACCESS_TOKEN, CONF_APP_SECRET, CONF_API_HASH, CONF_SESSION)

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


def _signal_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_INSTINCT_ADDRESS): TextSelector(),
            vol.Required(CONF_SIGNAL_NUMBER): TEL,
            vol.Required(CONF_SERVER_URL, default="http://localhost:8080"): URL,
        }
    )


def _telegram_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_INSTINCT_ADDRESS): TextSelector(),
            vol.Required(CONF_PHONE): TEL,
            vol.Required(CONF_API_ID): TextSelector(),
            vol.Required(CONF_API_HASH): PASSWORD,
        }
    )


SCHEMAS = {
    CHANNEL_SIGNAL: _signal_schema,
    CHANNEL_TELEGRAM: _telegram_schema,
    CHANNEL_IMESSAGE: _imessage_schema,
    CHANNEL_WHATSAPP: _whatsapp_schema,
    CHANNEL_EMAIL: _email_schema,
}


class InstinctConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._tg_client: Any = None
        self._tg_hash: str | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick how to reach Instinct."""
        return self.async_show_menu(step_id="user", menu_options=CHANNELS)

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

    async def async_step_signal(self, user_input=None) -> ConfigFlowResult:
        return await self._async_channel_step(CHANNEL_SIGNAL, user_input)

    async def async_step_telegram(self, user_input=None) -> ConfigFlowResult:
        return await self._async_channel_step(CHANNEL_TELEGRAM, user_input)

    # ----- Signal: link Home Assistant as a device if needed -----

    async def async_step_signal_link(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a QR code to link signal-cli as a device of the user's Signal account."""
        from .channels.signal import SignalNotLinked

        cls = await self.hass.async_add_import_executor_job(channel_class, CHANNEL_SIGNAL)
        channel = cls(self.hass, self._data, {})
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await channel.async_validate()
            except SignalNotLinked:
                errors["base"] = "signal_not_linked"
            except ChannelError:
                errors["base"] = "cannot_connect"
            else:
                return await self._async_finish()
        return self.async_show_form(
            step_id="signal_link",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "qr_url": channel.link_url(SIGNAL_DEVICE_NAME),
                "number": self._data[CONF_SIGNAL_NUMBER],
            },
        )

    # ----- Telegram: log in with a code (and 2FA password if set) -----

    async def _async_telegram_start(self) -> ConfigFlowResult:
        from .channels import telegram as tg

        if self._tg_client is not None:
            await self._tg_client.disconnect()
        self._tg_client = tg.new_client(self._data[CONF_API_ID], self._data[CONF_API_HASH])
        self._tg_hash = await tg.async_send_code(self._tg_client, self._data[CONF_PHONE])
        return await self.async_step_telegram_code()

    async def async_step_telegram_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        from .channels import telegram as tg

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                session = await tg.async_sign_in_code(
                    self._tg_client, self._data[CONF_PHONE], user_input[CONF_CODE], self._tg_hash
                )
            except tg.TelegramPasswordNeeded:
                return await self.async_step_telegram_password()
            except tg.TelegramCodeInvalid:
                errors["base"] = "invalid_code"
            except ChannelError:
                errors["base"] = "cannot_connect"
            else:
                return await self._async_telegram_done(session)
        return self.async_show_form(
            step_id="telegram_code",
            data_schema=vol.Schema({vol.Required(CONF_CODE): TextSelector()}),
            errors=errors,
            description_placeholders={"phone": self._data[CONF_PHONE]},
        )

    async def async_step_telegram_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        from .channels import telegram as tg

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                session = await tg.async_sign_in_password(
                    self._tg_client, user_input[CONF_PASSWORD]
                )
            except ChannelAuthError:
                errors["base"] = "invalid_auth"
            except ChannelError:
                errors["base"] = "cannot_connect"
            else:
                return await self._async_telegram_done(session)
        return self.async_show_form(
            step_id="telegram_password",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
            errors=errors,
        )

    async def _async_telegram_done(self, session: str) -> ConfigFlowResult:
        await self._tg_client.disconnect()
        self._tg_client = None
        self._data[CONF_SESSION] = session
        # Check Instinct can be found with the new session
        cls = await self.hass.async_add_import_executor_job(channel_class, CHANNEL_TELEGRAM)
        channel = cls(self.hass, self._data, {})
        try:
            await channel.async_validate()
        except ChannelError as err:
            LOGGER.warning("Telegram logged in but Instinct not found: %s", err)
            return self.async_abort(
                reason="telegram_peer_not_found",
                description_placeholders={"peer": self._data[CONF_INSTINCT_ADDRESS]},
            )
        finally:
            await channel.async_stop()
        return await self._async_finish()

    async def _async_finish(self) -> ConfigFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data=self._data
            )
        return self._create()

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
            if channel == CHANNEL_EMAIL:
                data[CONF_INSTINCT_ADDRESS] = address.lower()
            elif channel == CHANNEL_TELEGRAM:
                data[CONF_INSTINCT_ADDRESS] = address.removeprefix("https://t.me/")
            elif "@" in address or address.startswith("+") or address.replace(" ", "").replace("-", "").replace("(", "").replace(")", "").isdigit():
                data[CONF_INSTINCT_ADDRESS] = normalize_phone(address)
            else:  # Signal UUID
                data[CONF_INSTINCT_ADDRESS] = address.lower()
            for key in (CONF_SIGNAL_NUMBER, CONF_PHONE):
                if key in data:
                    data[key] = normalize_phone(data[key])
            if CONF_API_ID in data:
                data[CONF_API_ID] = str(data[CONF_API_ID]).strip()

            await self.async_set_unique_id(f"{channel}_{data[CONF_INSTINCT_ADDRESS]}")
            if reconfiguring:
                self._abort_if_unique_id_mismatch()
            else:
                self._abort_if_unique_id_configured()

            if channel == CHANNEL_TELEGRAM:
                self._data = data
                try:
                    return await self._async_telegram_start()
                except ChannelAuthError:
                    errors["base"] = "invalid_auth"
                except ChannelError as err:
                    LOGGER.debug("Telegram login failed: %s", err)
                    errors["base"] = "cannot_connect"
                return self.async_show_form(
                    step_id=channel,
                    data_schema=self.add_suggested_values_to_schema(
                        SCHEMAS[channel](), user_input
                    ),
                    errors=errors,
                    description_placeholders=PLACEHOLDERS.get(channel),
                )

            cls = await self.hass.async_add_import_executor_job(channel_class, channel)
            try:
                await cls(self.hass, data, {}).async_validate()
            except ChannelAuthError:
                errors["base"] = "invalid_auth"
            except ChannelError as err:
                if channel == CHANNEL_SIGNAL and type(err).__name__ == "SignalNotLinked":
                    self._data = data
                    return await self.async_step_signal_link()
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
            k: v for k, v in existing.items() if k not in SECRET_KEYS
        }
        return self.async_show_form(
            step_id=channel,
            data_schema=self.add_suggested_values_to_schema(SCHEMAS[channel](), suggested),
            errors=errors,
            description_placeholders=PLACEHOLDERS.get(channel),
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
        if self.config_entry.data[CONF_CHANNEL] in (CHANNEL_EMAIL, CHANNEL_IMESSAGE, CHANNEL_SIGNAL):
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
