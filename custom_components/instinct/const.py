"""Constants for the Instinct integration."""

import logging

DOMAIN = "instinct"
LOGGER = logging.getLogger(__package__)

CONF_CHANNEL = "channel"
CHANNEL_EMAIL = "email"
CHANNEL_IMESSAGE = "imessage"
CHANNEL_WHATSAPP = "whatsapp"
CHANNEL_SIGNAL = "signal"
CHANNEL_TELEGRAM = "telegram"
CHANNELS = [
    CHANNEL_TELEGRAM,
    CHANNEL_SIGNAL,
    CHANNEL_IMESSAGE,
    CHANNEL_EMAIL,
    CHANNEL_WHATSAPP,
]

# Who Instinct is on the chosen channel (phone number, Apple ID email or email address)
CONF_INSTINCT_ADDRESS = "instinct_address"

# Email
CONF_SMTP_HOST = "smtp_host"
CONF_SMTP_PORT = "smtp_port"
CONF_SMTP_SECURITY = "smtp_security"
CONF_IMAP_HOST = "imap_host"
CONF_IMAP_PORT = "imap_port"
CONF_EMAIL_FROM = "email_from"
CONF_SUBJECT = "subject"
SECURITY_SSL = "ssl"
SECURITY_STARTTLS = "starttls"
SECURITY_NONE = "none"
DEFAULT_SUBJECT = "From Home Assistant"

# iMessage (BlueBubbles)
CONF_SERVER_URL = "server_url"
CONF_CHAT_GUID = "chat_guid"
CONF_SEND_METHOD = "send_method"
METHOD_APPLESCRIPT = "apple-script"
METHOD_PRIVATE_API = "private-api"

# WhatsApp Cloud API
CONF_ACCESS_TOKEN = "access_token"
CONF_PHONE_NUMBER_ID = "phone_number_id"
CONF_VERIFY_TOKEN = "verify_token"
CONF_APP_SECRET = "app_secret"
CONF_WEBHOOK_ID = "webhook_id"
WHATSAPP_GRAPH_URL = "https://graph.facebook.com/v26.0"

# Signal (signal-cli-rest-api)
CONF_SIGNAL_NUMBER = "signal_number"  # your own Signal number, linked on the server
SIGNAL_DEVICE_NAME = "Home Assistant"

# Telegram (Telethon, your own account)
CONF_API_ID = "api_id"
CONF_API_HASH = "api_hash"
CONF_PHONE = "phone"
CONF_SESSION = "session"
CONF_CODE = "code"

# Options
CONF_REPLY_WAIT = "reply_wait"
CONF_ANNOUNCE_LATE = "announce_late_replies"
CONF_ANNOUNCE_ENTITIES = "announce_entities"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_PREFIX = "message_prefix"

DEFAULT_REPLY_WAIT = 30
DEFAULT_SCAN_INTERVAL = 10
# Instinct often answers in a burst of short texts; gather follow-ups for this long
REPLY_SETTLE_SECONDS = 4

EVENT_MESSAGE = "instinct_message"
SERVICE_ASK = "ask"
SERVICE_SEND = "send"
SIGNAL_MESSAGE = "instinct_message_{}"
