"""Signal and Telegram channels inside a real Home Assistant core."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import WSMsgType, web
import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.instinct.const import (
    CONF_API_HASH,
    CONF_API_ID,
    CONF_INSTINCT_ADDRESS,
    CONF_PHONE,
    CONF_SERVER_URL,
    CONF_SESSION,
    CONF_SIGNAL_NUMBER,
    DOMAIN,
)

ME = "+64211234567"
INSTINCT = "+14155550100"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _env(text, source=INSTINCT, ts=1):
    return {"envelope": {"source": source, "sourceNumber": source, "sourceUuid": "u-1",
                         "timestamp": ts, "dataMessage": {"timestamp": ts, "message": text}},
            "account": ME}


# ---------------- Signal ----------------


async def test_signal_rest_mode(hass: HomeAssistant, aioclient_mock) -> None:
    """normal/native mode: REST polling, sending, link detection."""
    from custom_components.instinct.channels.signal import SignalChannel, SignalNotLinked

    base = "http://signal:8080"
    aioclient_mock.get(f"{base}/v1/about", json={"versions": ["v1", "v2"], "mode": "normal"})
    aioclient_mock.get(f"{base}/v1/accounts", json=[ME])
    aioclient_mock.post(f"{base}/v2/send", status=201, json={"timestamp": "1"})
    aioclient_mock.get(
        f"{base}/v1/receive/%2B64211234567",
        json=[
            _env("On it"),
            _env("spam", source="+19995550000", ts=2),
            {"envelope": {"source": INSTINCT, "timestamp": 3, "receiptMessage": {}}},
            _env("On it"),  # duplicate delivery
        ],
    )
    got = []
    data = {CONF_SERVER_URL: base, CONF_SIGNAL_NUMBER: ME, CONF_INSTINCT_ADDRESS: INSTINCT}
    ch = SignalChannel(hass, data, {}, lambda t, m: got.append(t))
    await ch.async_validate()
    await ch.async_send("book a ride home")
    post = [c for c in aioclient_mock.mock_calls if c[0] == "POST"][0]
    assert post[2] == {"message": "book a ride home", "number": ME, "recipients": [INSTINCT]}
    await ch.async_poll()
    assert got == ["On it"]

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{base}/v1/about", json={"mode": "normal"})
    aioclient_mock.get(f"{base}/v1/accounts", json=[])
    with pytest.raises(SignalNotLinked):
        await ch.async_validate()
    assert ch.link_url("Home Assistant") == f"{base}/v1/qrcodelink?device_name=Home%20Assistant"


async def test_signal_json_rpc_websocket(hass: HomeAssistant, socket_enabled) -> None:
    """json-rpc mode: live websocket against a real local server."""
    from custom_components.instinct.channels.signal import SignalChannel

    sockets: list[web.WebSocketResponse] = []

    async def about(request):
        return web.json_response({"mode": "json-rpc"})

    async def receive(request):
        assert request.match_info["number"] == ME
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        sockets.append(ws)
        await ws.send_str(json.dumps(_env("Table booked at 7")))
        await ws.send_str(json.dumps(_env("not instinct", source="+19995550000")))
        async for _ in ws:
            pass
        return ws

    app = web.Application()
    app.router.add_get("/v1/about", about)
    app.router.add_get("/v1/receive/{number}", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    got = []
    ch = SignalChannel(
        hass,
        {CONF_SERVER_URL: f"http://127.0.0.1:{port}", CONF_SIGNAL_NUMBER: ME,
         CONF_INSTINCT_ADDRESS: INSTINCT},
        {}, lambda t, m: got.append(t),
    )
    await ch.async_start()
    for _ in range(50):
        if got:
            break
        await asyncio.sleep(0.05)
    await ch.async_stop()
    for ws in sockets:
        await ws.close()
    await runner.cleanup()
    assert got == ["Table booked at 7"]


async def test_signal_flow_with_linking(hass: HomeAssistant) -> None:
    from custom_components.instinct.channels.signal import SignalNotLinked

    assert await async_setup_component(hass, "homeassistant", {})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert "signal" in result["menu_options"] and result["menu_options"][0] == "telegram"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "signal"}
    )
    path = "custom_components.instinct.channels.signal.SignalChannel.async_validate"
    with patch(path, side_effect=SignalNotLinked("not linked")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_INSTINCT_ADDRESS: "+1 415 555 0100", CONF_SIGNAL_NUMBER: "+64 21 123 4567",
             CONF_SERVER_URL: "http://signal:8080/"},
        )
        assert result["step_id"] == "signal_link"
        assert "qrcodelink" in result["description_placeholders"]["qr_url"]
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["errors"] == {"base": "signal_not_linked"}
    with patch(path, return_value=None), patch(
        "custom_components.instinct.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["title"] == "Instinct (Signal)"
    assert result["data"][CONF_SIGNAL_NUMBER] == ME
    assert result["data"][CONF_INSTINCT_ADDRESS] == INSTINCT
    assert result["data"][CONF_SERVER_URL] == "http://signal:8080"


# ---------------- Telegram ----------------


async def test_telegram_flow_code_and_2fa(hass: HomeAssistant) -> None:
    from custom_components.instinct.channels import telegram as tg

    assert await async_setup_component(hass, "homeassistant", {})
    client = MagicMock()
    client.disconnect = AsyncMock()
    client.session.save.return_value = "SESSION-STRING"

    sign_in = AsyncMock(side_effect=[
        tg.TelegramCodeInvalid("bad"),
        tg.TelegramPasswordNeeded("2fa"),
    ])
    with patch.object(tg, "new_client", return_value=client), patch.object(
        tg, "async_send_code", AsyncMock(return_value="HASH")
    ) as send_code, patch.object(tg, "async_sign_in_code", sign_in), patch.object(
        tg, "async_sign_in_password", AsyncMock(return_value="SESSION-STRING")
    ), patch.object(tg.TelegramChannel, "async_validate", AsyncMock()), patch.object(
        tg.TelegramChannel, "async_stop", AsyncMock()
    ), patch("custom_components.instinct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "telegram"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_INSTINCT_ADDRESS: "https://t.me/instinct", CONF_PHONE: "+64 21 123 4567",
             CONF_API_ID: " 12345 ", CONF_API_HASH: "abc"},
        )
        send_code.assert_awaited_once_with(client, ME)
        assert result["step_id"] == "telegram_code"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "000"})
        assert result["errors"] == {"base": "invalid_code"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "12345"})
        assert result["step_id"] == "telegram_password"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "cloudpw"}
        )
    assert result["type"] == "create_entry"
    assert result["title"] == "Instinct (Telegram)"
    data = result["data"]
    assert data[CONF_SESSION] == "SESSION-STRING"
    assert data[CONF_INSTINCT_ADDRESS] == "instinct"
    assert data[CONF_API_ID] == "12345"
    assert "password" not in data  # 2FA password is never stored


async def test_telegram_channel(hass: HomeAssistant) -> None:
    """Channel sends to Instinct and turns incoming Telegram messages into replies."""
    from custom_components.instinct.channels import telegram as tg

    client = MagicMock()
    client.is_connected.return_value = False
    client.connect = AsyncMock()
    client.is_user_authorized = AsyncMock(return_value=True)
    client.get_input_entity = AsyncMock(return_value="PEER")
    client.send_message = AsyncMock()
    client.get_me = AsyncMock()
    client.disconnect = AsyncMock()
    handlers = []
    client.add_event_handler.side_effect = lambda fn, ev: handlers.append((fn, ev))

    got = []
    with patch.object(tg, "new_client", return_value=client) as new:
        ch = tg.TelegramChannel(
            hass,
            {CONF_API_ID: "1", CONF_API_HASH: "h", CONF_SESSION: "S",
             CONF_INSTINCT_ADDRESS: "instinct"},
            {}, lambda t, m: got.append((t, m)),
        )
        await ch.async_start()
        new.assert_called_once_with("1", "h", "S")
        client.get_input_entity.assert_awaited_once_with("@instinct")
        client.is_connected.return_value = True
        await ch.async_send("order flowers for Mum")
        client.send_message.assert_awaited_once_with("PEER", "order flowers for Mum")

        fn, _ = handlers[0]
        event = MagicMock(raw_text="Flowers ordered 💐")
        event.message.id = 42
        await fn(event)
        assert got == [("Flowers ordered 💐", {"message_id": "42", "channel": "telegram"})]

        await ch.async_stop()
        client.disconnect.assert_awaited()

    # Logged-out session is an auth error
    from custom_components.instinct.channels import ChannelAuthError

    client.is_user_authorized = AsyncMock(return_value=False)
    with patch.object(tg, "new_client", return_value=client):
        ch = tg.TelegramChannel(
            hass, {CONF_API_ID: "1", CONF_API_HASH: "h", CONF_SESSION: "S",
                   CONF_INSTINCT_ADDRESS: "@instinct"}, {},
        )
        with pytest.raises(ChannelAuthError):
            await ch.async_validate()


def test_telegram_peer_normalisation():
    from custom_components.instinct.channels.telegram import _peer

    assert _peer("instinct") == "@instinct"
    assert _peer("@instinct") == "@instinct"
    assert _peer("https://t.me/instinct_ai") == "@instinct_ai"
    assert _peer("+14155550100") == "+14155550100"
