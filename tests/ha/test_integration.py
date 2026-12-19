"""End-to-end tests inside a real Home Assistant core."""

import asyncio
import hashlib
import hmac
import json
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from homeassistant import config_entries
from homeassistant.components import conversation
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, intent
from homeassistant.setup import async_setup_component

from custom_components.instinct.channels import Channel, ChannelAuthError
from custom_components.instinct.const import (
    CONF_ACCESS_TOKEN,
    CONF_ANNOUNCE_LATE,
    CONF_APP_SECRET,
    CONF_CHANNEL,
    CONF_IMAP_HOST,
    CONF_IMAP_PORT,
    CONF_INSTINCT_ADDRESS,
    CONF_PHONE_NUMBER_ID,
    CONF_REPLY_WAIT,
    CONF_SERVER_URL,
    CONF_SMTP_HOST,
    CONF_SMTP_PORT,
    CONF_SMTP_SECURITY,
    CONF_VERIFY_TOKEN,
    CONF_WEBHOOK_ID,
    DOMAIN,
    EVENT_MESSAGE,
)

AGENT = "conversation.instinct_imessage"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def fast_settle():
    with patch("custom_components.instinct.bridge.REPLY_SETTLE_SECONDS", 0.2):
        yield


class FakeChannel(Channel):
    """Stands in for iMessage; replies are scripted per test."""

    name = "imessage"
    sent: list[str] = []
    replies: list[tuple[float, str]] = []

    async def async_validate(self):
        return None

    async def async_send(self, text):
        FakeChannel.sent.append(text)
        for delay, reply in FakeChannel.replies:
            asyncio.get_running_loop().call_later(delay, self._emit, reply)


@pytest.fixture
async def entry(hass: HomeAssistant):
    FakeChannel.sent, FakeChannel.replies = [], []
    for comp in ("homeassistant", "conversation", "intent"):
        assert await async_setup_component(hass, comp, {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Instinct (iMessage)",
        data={CONF_CHANNEL: "imessage", CONF_INSTINCT_ADDRESS: "+14155550100"},
        options={CONF_REPLY_WAIT: 1, CONF_ANNOUNCE_LATE: True},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.instinct.channel_class", return_value=FakeChannel):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _converse(hass, text, device_id=None):
    return await conversation.async_converse(
        hass, text, None, Context(), agent_id=AGENT, device_id=device_id
    )


async def test_voice_reply_spoken(hass: HomeAssistant, entry) -> None:
    FakeChannel.replies = [(0.05, "On it!"), (0.1, "Booked for 7pm Friday.")]
    events = []
    hass.bus.async_listen(EVENT_MESSAGE, events.append)

    result = await _converse(hass, "book a table for two on Friday")

    assert FakeChannel.sent == ["book a table for two on Friday"]
    assert result.response.speech["plain"]["speech"] == "On it!\nBooked for 7pm Friday."
    await hass.async_block_till_done()
    assert [e.data["message"] for e in events] == ["On it!", "Booked for 7pm Friday."]
    state = hass.states.get("sensor.instinct_imessage_last_reply")
    assert state.state == "Booked for 7pm Friday."
    assert hass.states.get("sensor.instinct_imessage_last_sent").state.startswith("book a table")


async def test_voice_timeout_then_late_announce(hass: HomeAssistant, entry) -> None:
    # A voice satellite device with an assist_satellite entity
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "kitchen")}, name="Kitchen"
    )
    er.async_get(hass).async_get_or_create(
        "assist_satellite", "test", "kitchen_sat", device_id=dev.id
    )
    sat_id = er.async_get(hass).async_get_entity_id("assist_satellite", "test", "kitchen_sat")
    announces = async_mock_service(hass, "assist_satellite", "announce")
    FakeChannel.replies = [(1.6, "Flowers ordered for Mum.")]

    result = await _converse(hass, "send flowers to mum", device_id=dev.id)
    assert "I'll tell you when it replies" in result.response.speech["plain"]["speech"]

    await asyncio.sleep(1.0)
    await hass.async_block_till_done()
    assert len(announces) == 1
    assert announces[0].data["message"] == "Instinct says: Flowers ordered for Mum."
    assert announces[0].data["entity_id"] == [sat_id]


async def test_question_keeps_listening(hass: HomeAssistant, entry) -> None:
    FakeChannel.replies = [(0.05, "Which day works for you?")]
    result = await _converse(hass, "book a haircut")
    assert result.continue_conversation is True


async def test_ask_and_send_actions(hass: HomeAssistant, entry) -> None:
    FakeChannel.replies = [(0.05, "Milk added.")]
    resp = await hass.services.async_call(
        DOMAIN, "ask", {"message": "add milk", "timeout": 2},
        blocking=True, return_response=True,
    )
    assert resp == {"answered": True, "reply": "Milk added."}

    FakeChannel.replies = []
    resp = await hass.services.async_call(
        DOMAIN, "ask", {"message": "anything?", "timeout": 1},
        blocking=True, return_response=True,
    )
    assert resp == {"answered": False, "reply": None}

    await hass.services.async_call(
        "notify", "send_message",
        {"entity_id": "notify.instinct_imessage_message", "message": "hello", "title": "HA"},
        blocking=True,
    )
    await hass.services.async_call(DOMAIN, "send", {"message": "plain"}, blocking=True)
    assert FakeChannel.sent[-2:] == ["HA\nhello", "plain"]


async def test_config_flow_imessage_and_email(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == "menu"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "imessage"}
    )
    assert result["step_id"] == "imessage"
    path = "custom_components.instinct.channels.imessage.IMessageChannel.async_validate"
    with patch(path, return_value=None), patch(
        "custom_components.instinct.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_INSTINCT_ADDRESS: "+1 (415) 555-0100", CONF_SERVER_URL: "http://mac:1234/",
             CONF_PASSWORD: "pw", "send_method": "apple-script"},
        )
    assert result["type"] == "create_entry"
    assert result["title"] == "Instinct (iMessage)"
    assert result["data"][CONF_INSTINCT_ADDRESS] == "+14155550100"
    assert result["data"][CONF_SERVER_URL] == "http://mac:1234"

    # Email with bad credentials
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "email"}
    )
    email_data = {
        CONF_INSTINCT_ADDRESS: "Hi@Instinct.com", CONF_USERNAME: "me@example.com",
        CONF_PASSWORD: "x", CONF_SMTP_HOST: "smtp.example.com", CONF_SMTP_PORT: 587,
        CONF_SMTP_SECURITY: "starttls", CONF_IMAP_HOST: "imap.example.com", CONF_IMAP_PORT: 993,
    }
    epath = "custom_components.instinct.channels.email.EmailChannel.async_validate"
    with patch(epath, side_effect=ChannelAuthError("nope")):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], email_data)
    assert result["errors"] == {"base": "invalid_auth"}
    with patch(epath, return_value=None), patch(
        "custom_components.instinct.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], email_data)
    assert result["type"] == "create_entry"
    assert result["data"][CONF_INSTINCT_ADDRESS] == "hi@instinct.com"


async def test_whatsapp_flow_and_webhook(hass: HomeAssistant, hass_client_no_auth) -> None:
    for comp in ("homeassistant", "conversation", "http", "webhook"):
        assert await async_setup_component(hass, comp, {})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "whatsapp"}
    )
    vpath = "custom_components.instinct.channels.whatsapp.WhatsAppChannel.async_validate"
    with patch(vpath, return_value=None):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_INSTINCT_ADDRESS: "+1 415 555 0100", CONF_PHONE_NUMBER_ID: "123",
             CONF_ACCESS_TOKEN: "tok", CONF_APP_SECRET: "shh"},
        )
        assert result["step_id"] == "whatsapp_webhook"
        assert "/api/webhook/" in result["description_placeholders"]["webhook_url"]
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    data = result["data"]

    client = await hass_client_no_auth()
    url = f"/api/webhook/{data[CONF_WEBHOOK_ID]}"

    # Meta verification handshake
    resp = await client.get(url, params={"hub.mode": "subscribe",
                                         "hub.verify_token": data[CONF_VERIFY_TOKEN],
                                         "hub.challenge": "42"})
    assert resp.status == 200 and await resp.text() == "42"
    resp = await client.get(url, params={"hub.mode": "subscribe", "hub.verify_token": "bad",
                                         "hub.challenge": "42"})
    assert resp.status == 403

    events = []
    hass.bus.async_listen(EVENT_MESSAGE, events.append)

    def payload(sender, mid, text):
        return json.dumps({"entry": [{"changes": [{"value": {"messages": [
            {"from": sender, "id": mid, "timestamp": "1", "type": "text", "text": {"body": text}}
        ]}}]}]}).encode()

    def sign(body):
        return {"X-Hub-Signature-256": "sha256=" + hmac.new(b"shh", body, hashlib.sha256).hexdigest(),
                "Content-Type": "application/json"}

    body = payload("14155550100", "w1", "Train booked")
    assert (await client.post(url, data=body, headers=sign(body))).status == 200
    assert (await client.post(url, data=body, headers=sign(body))).status == 200  # retry, deduped
    other = payload("19995550000", "w2", "spam")
    assert (await client.post(url, data=other, headers=sign(other))).status == 200
    bad = payload("14155550100", "w3", "forged")
    assert (await client.post(url, data=bad, headers={"X-Hub-Signature-256": "sha256=00"})).status == 401
    await hass.async_block_till_done()
    assert [e.data["message"] for e in events] == ["Train booked"]

    # Sending uses the Cloud API
    sent = {}

    async def fake_graph(self, method, path, **kw):
        sent.update(method=method, path=path, json=kw.get("json"))
        return {}

    with patch("custom_components.instinct.channels.whatsapp.WhatsAppChannel._graph", fake_graph):
        await hass.services.async_call(DOMAIN, "send", {"message": "hi"}, blocking=True)
    assert sent["path"] == "/123/messages"
    assert sent["json"]["to"] == "14155550100" and sent["json"]["text"]["body"] == "hi"


async def test_imessage_channel_against_bluebubbles(hass: HomeAssistant, aioclient_mock) -> None:
    """Real IMessageChannel talking to a mocked BlueBubbles server."""
    from custom_components.instinct.channels.imessage import IMessageChannel

    base = "http://mac:1234"
    aioclient_mock.get(f"{base}/api/v1/ping", json={"status": 200, "data": "pong"})
    aioclient_mock.get(f"{base}/api/v1/chat/iMessage%3B-%3B%2B14155550100", status=404, json={})
    aioclient_mock.get(f"{base}/api/v1/chat/any%3B-%3B%2B14155550100", json={"status": 200, "data": {}})
    aioclient_mock.post(f"{base}/api/v1/message/text", json={"status": 200, "data": {"guid": "mine"}})
    aioclient_mock.get(
        f"{base}/api/v1/chat/any%3B-%3B%2B14155550100/message",
        json={"status": 200, "data": [
            {"guid": "mine", "text": "book train", "isFromMe": True, "dateCreated": 9e12},
            {"guid": "r1", "text": "Train booked, 8:15 from Wellington", "isFromMe": False,
             "dateCreated": 9e12},
        ]},
    )
    got = []
    ch = IMessageChannel(
        hass,
        {CONF_SERVER_URL: base, CONF_PASSWORD: "pw", CONF_INSTINCT_ADDRESS: "+14155550100"},
        {}, lambda t, m: got.append(t),
    )
    await ch.async_validate()
    await ch.async_send("book train")
    send_call = [c for c in aioclient_mock.mock_calls if c[0] == "POST"][0]
    assert send_call[2]["chatGuid"] == "any;-;+14155550100"
    assert send_call[2]["message"] == "book train" and send_call[2]["tempGuid"]
    assert send_call[1].query["password"] == "pw"
    await ch.async_poll()
    await ch.async_poll()  # no duplicates
    assert got == ["Train booked, 8:15 from Wellington"]

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{base}/api/v1/ping", status=401, json={})
    with pytest.raises(ChannelAuthError):
        await ch.async_validate()


async def test_email_channel_poll_and_send(hass: HomeAssistant) -> None:
    """Real EmailChannel with fake IMAP/SMTP servers."""
    from custom_components.instinct.channels import email as email_mod

    reply = (
        b"From: Instinct <hi@instinct.com>\r\nMessage-ID: <abc@instinct>\r\nSubject: Re: hi\r\n"
        b"Content-Type: text/plain\r\n\r\nGroceries ordered.\r\n\r\nOn Sat, Me wrote:\r\n> order\r\n"
    )

    class FakeIMAP:
        uids = [b"1"]
        flagged = []

        def __init__(self, *a, **k): pass
        def login(self, *a): pass
        def select(self, *a, **k): return ("OK", [b"1"])
        def logout(self): pass

        def uid(self, cmd, *args):
            if cmd == "search":
                return ("OK", [b" ".join(FakeIMAP.uids)])
            if cmd == "fetch":
                return ("OK", [(b"2 (BODY[] {n}", reply), b")"])
            if cmd == "store":
                FakeIMAP.flagged.append(args[0])
                return ("OK", [])

    sent_msgs = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, msg): sent_msgs.append(msg)
        def quit(self): pass

    got = []
    data = {
        CONF_INSTINCT_ADDRESS: "hi@instinct.com", CONF_USERNAME: "me@example.com",
        CONF_PASSWORD: "x", CONF_SMTP_HOST: "s", CONF_SMTP_PORT: 587,
        CONF_SMTP_SECURITY: "starttls", CONF_IMAP_HOST: "i", CONF_IMAP_PORT: 993,
    }
    with patch.object(email_mod.imaplib, "IMAP4_SSL", FakeIMAP), patch.object(
        email_mod.smtplib, "SMTP", FakeSMTP
    ):
        ch = email_mod.EmailChannel(hass, data, {}, lambda t, m: got.append(t))
        await ch.async_poll()  # primes: existing mail is ignored
        assert got == []
        FakeIMAP.uids = [b"1", b"2"]
        await ch.async_poll()
        assert got == ["Groceries ordered."]
        assert FakeIMAP.flagged == [b"2"]
        await ch.async_send("thanks")
    assert sent_msgs[0]["To"] == "hi@instinct.com"
    assert sent_msgs[0]["In-Reply-To"] == "<abc@instinct>"
    assert sent_msgs[0].get_content().strip() == "thanks"


async def test_options_and_reconfigure(hass: HomeAssistant, entry) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    with patch("custom_components.instinct.channel_class", return_value=FakeChannel):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_REPLY_WAIT: 45, CONF_ANNOUNCE_LATE: False, "scan_interval": 5,
             "message_prefix": "[Home] "},
        )
        await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    assert entry.options[CONF_REPLY_WAIT] == 45

    FakeChannel.replies = []
    await hass.services.async_call(DOMAIN, "send", {"message": "x"}, blocking=True)
    assert FakeChannel.sent[-1] == "[Home] x"

    # Reconfigure: change BlueBubbles server, keep everything else
    entry2 = MockConfigEntry(
        domain=DOMAIN, unique_id="imessage_+14155550100",
        data={CONF_CHANNEL: "imessage", CONF_INSTINCT_ADDRESS: "+14155550100",
              CONF_SERVER_URL: "http://old:1234", CONF_PASSWORD: "old"},
    )
    entry2.add_to_hass(hass)
    result = await entry2.start_reconfigure_flow(hass)
    assert result["step_id"] == "imessage"
    path = "custom_components.instinct.channels.imessage.IMessageChannel.async_validate"
    with patch(path, return_value=None), patch(
        "custom_components.instinct.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_INSTINCT_ADDRESS: "+14155550100", CONF_SERVER_URL: "http://new:1234",
             CONF_PASSWORD: "new", "send_method": "private-api"},
        )
    assert result["reason"] == "reconfigure_successful"
    assert entry2.data[CONF_SERVER_URL] == "http://new:1234"
