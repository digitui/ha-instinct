"""WhatsApp channel via the WhatsApp Business Cloud API."""

from __future__ import annotations

from typing import Any

import aiohttp
from aiohttp import web

from homeassistant.components import webhook
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..const import (
    CHANNEL_WHATSAPP,
    CONF_ACCESS_TOKEN,
    CONF_APP_SECRET,
    CONF_INSTINCT_ADDRESS,
    CONF_PHONE_NUMBER_ID,
    CONF_VERIFY_TOKEN,
    CONF_WEBHOOK_ID,
    DOMAIN,
    LOGGER,
    WHATSAPP_GRAPH_URL,
)
from ..parsing import parse_whatsapp_webhook, same_address, verify_meta_signature
from . import Channel, ChannelAuthError, ChannelError

TIMEOUT = aiohttp.ClientTimeout(total=30)


class WhatsAppChannel(Channel):
    """Talk to Instinct on WhatsApp."""

    name = CHANNEL_WHATSAPP

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._session = async_get_clientsession(self.hass)
        self._seen: list[str] = []

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.data[CONF_ACCESS_TOKEN]}"}

    async def _graph(self, method: str, path: str, **kwargs: Any) -> dict:
        try:
            async with self._session.request(
                method, f"{WHATSAPP_GRAPH_URL}{path}", headers=self._headers,
                timeout=TIMEOUT, **kwargs,
            ) as resp:
                body = await resp.json(content_type=None) or {}
                if resp.status in (401, 403) or (body.get("error") or {}).get("code") == 190:
                    raise ChannelAuthError(f"WhatsApp token rejected: {body.get('error')}")
                if resp.status >= 400:
                    raise ChannelError(f"WhatsApp API error {resp.status}: {body.get('error')}")
                return body
        except aiohttp.ClientError as err:
            raise ChannelError(f"Cannot reach WhatsApp API: {err}") from err
        except TimeoutError as err:
            raise ChannelError("Timed out talking to WhatsApp") from err

    async def async_validate(self) -> None:
        await self._graph(
            "GET", f"/{self.data[CONF_PHONE_NUMBER_ID]}",
            params={"fields": "display_phone_number"},
        )

    async def async_send(self, text: str) -> None:
        to = "".join(c for c in self.data[CONF_INSTINCT_ADDRESS] if c.isdigit())
        await self._graph(
            "POST",
            f"/{self.data[CONF_PHONE_NUMBER_ID]}/messages",
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                "text": {"preview_url": False, "body": text},
            },
        )

    async def async_start(self) -> None:
        webhook.async_register(
            self.hass,
            DOMAIN,
            "Instinct WhatsApp",
            self.data[CONF_WEBHOOK_ID],
            self._handle_webhook,
            local_only=False,
            allowed_methods=["GET", "POST"],
        )

    async def async_stop(self) -> None:
        webhook.async_unregister(self.hass, self.data[CONF_WEBHOOK_ID])

    async def _handle_webhook(self, hass, webhook_id: str, request: web.Request) -> web.Response:
        if request.method == "GET":
            # Meta's subscription handshake
            q = request.query
            if (
                q.get("hub.mode") == "subscribe"
                and q.get("hub.verify_token") == self.data[CONF_VERIFY_TOKEN]
            ):
                return web.Response(text=q.get("hub.challenge", ""))
            return web.Response(status=403)

        body = await request.read()
        if secret := self.data.get(CONF_APP_SECRET):
            if not verify_meta_signature(secret, body, request.headers.get("X-Hub-Signature-256")):
                LOGGER.warning("Rejected WhatsApp webhook with a bad signature")
                return web.Response(status=401)
        try:
            payload = await request.json()
        except ValueError:
            return web.Response(status=400)

        for msg in parse_whatsapp_webhook(payload):
            if not same_address(msg["from"], self.data[CONF_INSTINCT_ADDRESS]):
                LOGGER.debug("Ignoring WhatsApp message from %s", msg["from"])
                continue
            if msg["id"] in self._seen:  # Meta retries deliveries
                continue
            self._seen = [*self._seen[-100:], msg["id"]]
            self._emit(msg["text"], message_id=msg["id"])
        return web.Response(status=200)
