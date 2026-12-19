"""Pure helpers for parsing inbound messages (no Home Assistant imports)."""

from __future__ import annotations

from email.message import Message
from email.utils import parseaddr
import hashlib
import hmac
from html.parser import HTMLParser
import re
from typing import Any

_QUOTE_HEADERS = [
    re.compile(r"^On .{3,200} wrote:\s*$", re.IGNORECASE),
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}", re.IGNORECASE),
    re.compile(r"^From:\s.+", re.IGNORECASE),
    re.compile(r"^Sent from my ", re.IGNORECASE),
    re.compile(r"^_{5,}\s*$"),
]


def normalize_phone(value: str) -> str:
    """Return a phone number as +digits (or the trimmed lowercase value if not a phone)."""
    value = (value or "").strip()
    if "@" in value:
        return value.lower()
    digits = re.sub(r"\D", "", value)
    return f"+{digits}" if digits else value


def same_address(a: str, b: str) -> bool:
    """Compare two phone numbers/emails loosely (WhatsApp drops the '+')."""
    na, nb = normalize_phone(a), normalize_phone(b)
    if na == nb:
        return True
    # Tolerate local vs international formats by comparing the last 9 digits
    da, db = re.sub(r"\D", "", na), re.sub(r"\D", "", nb)
    return bool(da and db and len(da) >= 9 and len(db) >= 9 and da[-9:] == db[-9:])


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "blockquote"):
            self._skip += 1
        elif tag in ("br", "p", "div", "li", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "blockquote") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def strip_quoted_reply(text: str) -> str:
    """Drop the quoted original and signatures from an email reply."""
    kept: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if any(p.match(stripped) for p in _QUOTE_HEADERS):
            break
        if stripped == "--":  # signature delimiter
            break
        kept.append(line)
    return "\n".join(kept).strip()


def email_body_text(msg: Message) -> str:
    """Extract the reply text from an email message."""
    plain, html = None, None
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        if part.get_content_maintype() == "multipart":
            continue
        if part.get("Content-Disposition", "").lower().startswith("attachment"):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, errors="replace")
        except LookupError:
            text = payload.decode("utf-8", errors="replace")
        ctype = part.get_content_type()
        if ctype == "text/plain" and plain is None:
            plain = text
        elif ctype == "text/html" and html is None:
            html = text
    body = plain if plain is not None else html_to_text(html or "")
    return strip_quoted_reply(body)


def email_sender(msg: Message) -> str:
    return parseaddr(msg.get("From", ""))[1].lower()


def parse_whatsapp_webhook(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Return inbound WhatsApp messages as dicts with id, from, text, timestamp."""
    messages: list[dict[str, Any]] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for msg in value.get("messages") or []:
                mtype = msg.get("type")
                if mtype == "text":
                    text = (msg.get("text") or {}).get("body", "")
                elif mtype == "button":
                    text = (msg.get("button") or {}).get("text", "")
                elif mtype == "interactive":
                    inter = msg.get("interactive") or {}
                    reply = inter.get("button_reply") or inter.get("list_reply") or {}
                    text = reply.get("title", "")
                elif mtype in ("image", "video", "document", "audio"):
                    text = (msg.get(mtype) or {}).get("caption") or f"[{mtype}]"
                else:
                    text = f"[{mtype}]"
                messages.append(
                    {
                        "id": msg.get("id"),
                        "from": msg.get("from", ""),
                        "text": text,
                        "timestamp": int(msg.get("timestamp") or 0),
                    }
                )
    return messages


def verify_meta_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Check Meta's X-Hub-Signature-256 header."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:].strip().lower())


def parse_bluebubbles_messages(
    data: list[dict[str, Any]], seen: set[str], since_ms: int
) -> list[dict[str, Any]]:
    """Return new inbound iMessages (oldest first) not already seen."""
    out = []
    for msg in data or []:
        guid = msg.get("guid")
        if not guid or guid in seen or msg.get("isFromMe"):
            continue
        created = msg.get("dateCreated") or 0
        if created and created < since_ms:
            continue
        text = (msg.get("text") or "").replace("\ufffc", "").strip()
        if not text:
            atts = msg.get("attachments") or []
            if not atts:
                continue
            text = "[attachment]"
        out.append({"id": guid, "text": text, "timestamp": created})
    return sorted(out, key=lambda m: m["timestamp"])


def parse_signal_envelope(item: dict[str, Any]) -> dict[str, Any] | None:
    """Turn one signal-cli-rest-api receive item into a message dict.

    Returns None for receipts, typing indicators, sync copies of our own
    messages and anything without text.
    """
    env = item.get("envelope") if isinstance(item, dict) else None
    if not isinstance(env, dict):
        return None
    data = env.get("dataMessage")
    if not isinstance(data, dict):
        return None
    text = (data.get("message") or "").strip()
    if not text:
        if data.get("attachments"):
            text = "[attachment]"
        else:
            return None
    return {
        "id": f"{env.get('sourceUuid') or env.get('source')}:{env.get('timestamp')}",
        "number": env.get("sourceNumber") or "",
        "uuid": env.get("sourceUuid") or "",
        "source": env.get("source") or "",
        "name": env.get("sourceName") or "",
        "text": text,
        "timestamp": env.get("timestamp") or data.get("timestamp") or 0,
        "group": bool(data.get("groupInfo") or data.get("groupV2")),
    }


def signal_sender_matches(msg: dict[str, Any], instinct: str) -> bool:
    """Match Instinct by phone number or Signal UUID."""
    instinct = (instinct or "").strip()
    if not instinct:
        return False
    if msg.get("uuid") and msg["uuid"].lower() == instinct.lower():
        return True
    for key in ("number", "source"):
        value = msg.get(key) or ""
        if value and value.startswith("+") and same_address(value, instinct):
            return True
        if value and value.lower() == instinct.lower():
            return True
    return False
