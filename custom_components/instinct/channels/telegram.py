"""Telegram channel using Telegram's official API as your own account (Telethon)."""

from __future__ import annotations

from typing import Any

from telethon import TelegramClient, errors, events
from telethon.sessions import StringSession

from ..const import (
    CHANNEL_TELEGRAM,
    CONF_API_HASH,
    CONF_API_ID,
    CONF_INSTINCT_ADDRESS,
    CONF_SESSION,
    LOGGER,
)
from . import Channel, ChannelAuthError, ChannelError

DEVICE_MODEL = "Home Assistant"


class TelegramPasswordNeeded(ChannelError):
    """The account has two-step verification enabled."""


class TelegramCodeInvalid(ChannelError):
    """The login code was wrong or expired."""


def new_client(api_id: int | str, api_hash: str, session: str | None = None) -> TelegramClient:
    return TelegramClient(
        StringSession(session or ""),
        int(api_id),
        api_hash,
        device_model=DEVICE_MODEL,
        app_version="instinct-ha",
        receive_updates=True,
    )


def _peer(value: str) -> str:
    """Accept @username, t.me links or phone numbers."""
    value = value.strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if value.lower().startswith(prefix):
            value = value[len(prefix):]
    if value and not value.startswith(("@", "+")) and not value.lstrip("-").isdigit():
        value = f"@{value}"
    return value


# ----- login helpers used by the config flow -----


async def async_send_code(client: TelegramClient, phone: str) -> str:
    """Connect and ask Telegram to send a login code; returns phone_code_hash."""
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
    except (errors.ApiIdInvalidError, errors.PhoneNumberInvalidError) as err:
        raise ChannelAuthError(str(err)) from err
    except errors.FloodWaitError as err:
        raise ChannelError(f"Telegram asked to wait {err.seconds}s before retrying") from err
    except (OSError, ConnectionError) as err:
        raise ChannelError(f"Cannot reach Telegram: {err}") from err
    return sent.phone_code_hash


async def async_sign_in_code(
    client: TelegramClient, phone: str, code: str, phone_code_hash: str
) -> str:
    """Sign in with the code; returns the session string."""
    try:
        await client.sign_in(phone=phone, code=code.strip(), phone_code_hash=phone_code_hash)
    except errors.SessionPasswordNeededError as err:
        raise TelegramPasswordNeeded("Two-step verification password required") from err
    except (errors.PhoneCodeInvalidError, errors.PhoneCodeExpiredError) as err:
        raise TelegramCodeInvalid(str(err)) from err
    return client.session.save()


async def async_sign_in_password(client: TelegramClient, password: str) -> str:
    try:
        await client.sign_in(password=password)
    except errors.PasswordHashInvalidError as err:
        raise ChannelAuthError("Wrong two-step verification password") from err
    return client.session.save()


# ----- channel -----


class TelegramChannel(Channel):
    """Talk to Instinct on Telegram as yourself."""

    name = CHANNEL_TELEGRAM

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._client: TelegramClient | None = None
        self._peer = None

    async def _async_connect(self) -> TelegramClient:
        if self._client and self._client.is_connected():
            return self._client
        client = new_client(
            self.data[CONF_API_ID], self.data[CONF_API_HASH], self.data.get(CONF_SESSION)
        )
        try:
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                raise ChannelAuthError("Telegram session expired or was logged out")
            self._peer = await client.get_input_entity(_peer(self.data[CONF_INSTINCT_ADDRESS]))
        except ChannelError:
            raise
        except (ValueError, errors.UsernameInvalidError, errors.UsernameNotOccupiedError) as err:
            await client.disconnect()
            raise ChannelError(
                f"Couldn't find {self.data[CONF_INSTINCT_ADDRESS]} on Telegram. "
                "Use Instinct's @username, or message it once from your phone first."
            ) from err
        except errors.AuthKeyError as err:
            raise ChannelAuthError("Telegram session revoked") from err
        except (OSError, ConnectionError) as err:
            raise ChannelError(f"Cannot reach Telegram: {err}") from err
        self._client = client
        return client

    async def async_validate(self) -> None:
        await self._async_connect()

    async def async_send(self, text: str) -> None:
        client = await self._async_connect()
        try:
            await client.send_message(self._peer, text)
        except errors.FloodWaitError as err:
            raise ChannelError(f"Telegram rate limit, wait {err.seconds}s") from err
        except errors.RPCError as err:
            raise ChannelError(f"Telegram send failed: {err}") from err
        except (OSError, ConnectionError) as err:
            raise ChannelError(f"Cannot reach Telegram: {err}") from err

    async def _on_new_message(self, event: Any) -> None:
        text = (event.raw_text or "").strip()
        if not text and getattr(event.message, "media", None):
            text = "[attachment]"
        if text:
            self._emit(text, message_id=str(event.message.id))

    async def async_start(self) -> None:
        client = await self._async_connect()
        client.add_event_handler(
            self._on_new_message, events.NewMessage(chats=[self._peer], incoming=True)
        )
        # Make sure Telegram starts pushing updates to this session
        await client.get_me()
        LOGGER.debug("Listening for Instinct on Telegram")

    async def async_stop(self) -> None:
        if self._client:
            self._client.remove_event_handler(self._on_new_message)
            await self._client.disconnect()
            self._client = None
