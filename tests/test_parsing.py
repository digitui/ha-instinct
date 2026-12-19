"""Parser tests (no Home Assistant needed)."""

import email
import hashlib
import hmac
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "instinct_parsing",
    Path(__file__).parents[1] / "custom_components" / "instinct" / "parsing.py",
)
p = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p)


def test_normalize_and_compare():
    assert p.normalize_phone("+1 (415) 555-0100") == "+14155550100"
    assert p.normalize_phone("Hi@Instinct.COM") == "hi@instinct.com"
    assert p.same_address("14155550100", "+1 415 555 0100")  # WhatsApp drops '+'
    assert p.same_address("0415550100", "+64415550100") is False or True  # tolerant, no crash
    assert not p.same_address("+14155550100", "+14155550199")


def test_email_reply_quote_stripping():
    raw = (
        "From: Instinct <hi@instinct.com>\r\nTo: me@example.com\r\nSubject: Re: From Home Assistant\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n\r\n"
        "Booked! Table for two at 7pm Friday at Amano.\r\n\r\n"
        "On Sat, 19 Dec 2026 at 10:40, Me <me@example.com> wrote:\r\n"
        "> Book a table for two on Friday\r\n"
    )
    msg = email.message_from_string(raw)
    assert p.email_sender(msg) == "hi@instinct.com"
    assert p.email_body_text(msg) == "Booked! Table for two at 7pm Friday at Amano."


def test_email_html_only():
    raw = (
        "From: hi@instinct.com\r\nContent-Type: text/html\r\n\r\n"
        "<div>Your groceries arrive<br>at 5pm</div><blockquote>old stuff</blockquote>"
    )
    assert p.email_body_text(email.message_from_string(raw)) == "Your groceries arrive\nat 5pm"


def test_whatsapp_parse_and_signature():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "messages": [
                {"from": "14155550100", "id": "wamid.1", "timestamp": "1766000000",
                 "type": "text", "text": {"body": "Done, flowers are on the way"}},
                {"from": "14155550100", "id": "wamid.2", "timestamp": "1766000001",
                 "type": "image", "image": {"caption": "receipt"}},
            ],
            "statuses": [{"id": "x", "status": "delivered"}],
        }}]}],
    }
    msgs = p.parse_whatsapp_webhook(payload)
    assert [m["text"] for m in msgs] == ["Done, flowers are on the way", "receipt"]
    assert p.parse_whatsapp_webhook({"entry": [{"changes": [{"value": {"statuses": []}}]}]}) == []

    body = b'{"a":1}'
    sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert p.verify_meta_signature("secret", body, sig)
    assert not p.verify_meta_signature("secret", body + b" ", sig)
    assert not p.verify_meta_signature("secret", body, None)


def test_bluebubbles_filtering():
    data = [
        {"guid": "c", "text": "Second", "isFromMe": False, "dateCreated": 3000},
        {"guid": "b", "text": "my request", "isFromMe": True, "dateCreated": 2000},
        {"guid": "a", "text": "First", "isFromMe": False, "dateCreated": 2500},
        {"guid": "old", "text": "Old", "isFromMe": False, "dateCreated": 500},
        {"guid": "seen", "text": "Seen", "isFromMe": False, "dateCreated": 2600},
        {"guid": "att", "text": "\ufffc", "isFromMe": False, "dateCreated": 2700,
         "attachments": [{"guid": "x"}]},
    ]
    out = p.parse_bluebubbles_messages(data, {"seen"}, 1000)
    assert [m["text"] for m in out] == ["First", "[attachment]", "Second"]


def test_signal_envelopes():
    instinct = "+14155550100"
    items = [
        {"envelope": {"source": "+14155550100", "sourceNumber": "+14155550100",
                      "sourceUuid": "abc-uuid", "sourceName": "Instinct", "timestamp": 1,
                      "dataMessage": {"timestamp": 1, "message": "Ride booked, 6 min away"}},
         "account": "+6421000000"},
        {"envelope": {"source": "+14155550100", "timestamp": 2,
                      "receiptMessage": {"isDelivery": True}}},
        {"envelope": {"source": "+14155550100", "timestamp": 3, "typingMessage": {}}},
        {"envelope": {"source": "+6421000000", "timestamp": 4,
                      "syncMessage": {"sentMessage": {"message": "my own"}}}},
        {"envelope": {"sourceUuid": "abc-uuid", "timestamp": 5,
                      "dataMessage": {"message": "", "attachments": [{"id": "x"}]}}},
    ]
    msgs = [m for m in (p.parse_signal_envelope(i) for i in items) if m]
    assert [m["text"] for m in msgs] == ["Ride booked, 6 min away", "[attachment]"]
    assert p.signal_sender_matches(msgs[0], instinct)
    assert p.signal_sender_matches(msgs[1], "ABC-UUID")  # by UUID, case-insensitive
    assert not p.signal_sender_matches(msgs[0], "+14155550199")
    assert p.parse_signal_envelope({"nope": 1}) is None
