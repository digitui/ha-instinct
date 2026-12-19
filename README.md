# Instinct for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)

Talk to [Instinct](https://instinct.com), the personal assistant you text, from Home Assistant, including **by voice**. Home Assistant messages Instinct for you over **Telegram**, **Signal**, **iMessage**, **email** or **WhatsApp**, and reads its replies back.

> Instinct has no public API. This integration messages it the same way you would, as a contact. It is not affiliated with Instinct.

## What you get

| | |
|---|---|
| 🎙️ **Voice agent** | Pick *Instinct* as the conversation agent in a voice assistant. What you say is sent to Instinct, and its reply is spoken. |
| 🗣️ **"Ask Instinct…" blueprint** | Keep your normal voice assistant and say *"ask Instinct to book a table for Friday"*. Only that request goes to Instinct. |
| ⏳ **Late replies announced** | If Instinct takes a while, the satellite you asked from says *"Instinct says: …"* when the answer comes in. |
| 📣 **Actions** | `instinct.ask` sends a message and returns the reply. `instinct.send` just sends one. A `notify` entity is included too. |
| 📊 **Sensors and event** | *Last reply* and *Last sent* sensors (with history), plus an `instinct_message` event for automations. |

## Install

**HACS:** HACS → ⋮ → *Custom repositories* → add this repo's URL as **Integration** → install **Instinct** → restart Home Assistant.

**Manual:** copy `custom_components/instinct` into `config/custom_components/` and restart.

Then go to **Settings → Devices & services → Add integration → Instinct** and pick a channel.

## Choose a channel

Instinct knows you by the account you signed up with. **Send from that same identity** if you want Instinct to treat messages as coming from you.

| Channel | Sends as you? | Needs | Reply speed |
|---|---|---|---|
| **Telegram** ⭐ | ✅ your account (official API) | API ID and hash from my.telegram.org | instant |
| **Signal** ⭐ | ✅ linked device | signal-cli-rest-api (Docker or add-on) | instant (json-rpc mode) or polled |
| **iMessage** | ✅ your Apple ID | An always-on Mac running BlueBubbles | ~seconds (polled) |
| **Email** | ✅ your mailbox | IMAP/SMTP access (app password) | ~seconds (polled) |
| **WhatsApp** | ⚠️ a separate business number | Meta developer app, public HTTPS URL | instant |

> **WhatsApp note:** since 14 December 2026, Meta has blocked general-purpose AI assistants from the WhatsApp Business Platform. Instinct now stays on WhatsApp only in Europe, Brazil and Turkey. Elsewhere, use Telegram or Signal.

### Telegram (recommended)

Home Assistant signs in to your own Telegram account through Telegram's official API (using [Telethon](https://github.com/LonamiWebs/Telethon)), the same way Telegram Desktop does.

1. Go to [my.telegram.org](https://my.telegram.org) → **API development tools** and create an app. Copy the **API ID** and **API hash**.
2. In Home Assistant choose **Telegram**, then enter Instinct's **@username** (or `t.me/...` link), your phone number, and the API ID and hash.
3. Enter the login code Telegram sends you. If you use two-step verification, enter your cloud password. It's sent to Telegram only and is never stored.
4. A **Home Assistant** session appears under Telegram → Settings → Devices, where you can revoke it at any time.

Replies arrive instantly. Nothing runs outside Home Assistant.

### Signal (recommended)

Signal has no official API, so this uses [signal-cli-rest-api](https://github.com/bbernhard/signal-cli-rest-api), the same server Home Assistant's built-in Signal Messenger integration uses. Home Assistant becomes a **linked device** on your own account, like Signal Desktop, so your phone stays your main device.

1. Run signal-cli-rest-api, for example:
   ```bash
   docker run -d --name signal-api -p 8080:8080 \
     -v $HOME/.local/share/signal-api:/home/.local/share/signal-cli \
     -e MODE=json-rpc bbernhard/signal-cli-rest-api
   ```
   `MODE=json-rpc` gives instant replies over a websocket. Other modes work too, but replies are polled.
2. In Home Assistant choose **Signal** and enter Instinct's Signal number, your Signal number and the server URL.
3. If your number isn't linked yet, Home Assistant shows a QR code. On your phone open Signal → **Settings → Linked devices → Link new device**, scan it, then press **Submit**.

Don't also set `AUTO_RECEIVE_SCHEDULE` on the server, or it may consume Instinct's replies before Home Assistant sees them.

### iMessage

1. On a Mac signed in to your Apple ID, install the [BlueBubbles server](https://bluebubbles.app/install/) and set a server password.
2. Make sure Home Assistant can reach it, e.g. `http://192.168.1.20:1234`.
3. In Home Assistant enter:
   - **Instinct's phone number**: the number you text Instinct on
   - **BlueBubbles server URL** and **password**
   - **Send method**: *AppleScript* works on every setup. *Private API* is faster but needs the Private API enabled in BlueBubbles.
4. Text Instinct from the Mac at least once so the conversation exists. The integration finds it automatically. If it doesn't, enter the chat GUID shown in BlueBubbles.

No webhooks or port forwarding are needed. Replies are fetched by polling.

### Email

1. Ask Instinct for its email address (or check its signature in an email from it).
2. Use the mailbox that's linked to your Instinct account. For Gmail, iCloud or Outlook, create an **app password**.
3. Enter the SMTP and IMAP details. Common settings:

| Provider | SMTP | IMAP |
|---|---|---|
| Gmail | smtp.gmail.com : 587 STARTTLS | imap.gmail.com : 993 |
| iCloud | smtp.mail.me.com : 587 STARTTLS | imap.mail.me.com : 993 |
| Outlook | smtp-mail.outlook.com : 587 STARTTLS | outlook.office365.com : 993 |

Only new mail from Instinct's address is read. Each one is marked as read, and quoted text is stripped. Mail already in your inbox when Home Assistant starts is ignored.

### WhatsApp

**Check first that Instinct is still on WhatsApp in your region (see the note above).**

This uses Meta's official **WhatsApp Cloud API**, which needs a **WhatsApp Business phone number** of its own (not your personal WhatsApp). Before choosing it, know that:

- Instinct sees that number as a **different person** from you. It may need its own Instinct invite, or Instinct may not reply to it.
- Meta only allows free-form messages within **24 hours** of the last message Instinct sent to that number. Outside that window, Meta requires pre-approved template messages, which this integration doesn't send.

Setup:

1. Create an app at [developers.facebook.com](https://developers.facebook.com), add **WhatsApp**, and register your business number.
2. Copy the **Phone number ID** and create a permanent **System User access token**. The **App secret** (App settings → Basic) is recommended.
3. Add the integration. The last step shows a **Callback URL** and **Verify token**. Paste them into *WhatsApp → Configuration → Webhook* and subscribe to **messages**.
4. Home Assistant must be reachable over public HTTPS, e.g. through Home Assistant Cloud or a reverse proxy.

## Voice

### Option A: Instinct as the conversation agent

**Settings → Voice assistants → Add assistant** → set the conversation agent to **Instinct**, pick any speech-to-text and text-to-speech engines, and assign it to a satellite or the Companion app. Everything you say goes to Instinct.

### Option B: keep your assistant, add "ask Instinct…"

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdigitui%2Fha-instinct%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Finstinct%2Fask_instinct.yaml)

Import `blueprints/automation/instinct/ask_instinct.yaml` and create an automation from it. *"Ask Instinct to order more coffee"* then goes to Instinct, and *"turn off the lights"* still works locally.

### Options

**Settings → Devices & services → Instinct → Configure**

- **Wait for reply**: how long voice waits before saying *"I'll tell you when it replies"* (default 30 s; Instinct is often slower for real tasks).
- **Announce late replies**: speaks the reply on the satellite you asked from when it arrives.
- **Always announce on**: satellites that speak *every* message Instinct sends.
- **Message prefix**: e.g. `[Home] `, so you can tell these messages apart in your chat history.
- **Check for replies every**: polling interval for iMessage, email and Signal (non-json-rpc).

Use **Reconfigure** on the integration to change servers or passwords.

## Automation examples

```yaml
# Ask and use the answer
- action: instinct.ask
  data:
    message: "What time is my dentist appointment this week?"
    timeout: 60
  response_variable: instinct
- action: notify.mobile_app_phone
  data:
    message: "{{ instinct.reply if instinct.answered else 'Instinct is still working on it' }}"

# React to anything Instinct says
triggers:
  - trigger: event
    event_type: instinct_message
actions:
  - action: persistent_notification.create
    data:
      title: Instinct
      message: "{{ trigger.event.data.message }}"

# Hand off chores
triggers:
  - trigger: state
    entity_id: binary_sensor.coffee_low
    to: "on"
actions:
  - action: instinct.send
    data:
      message: "We're nearly out of coffee beans, please reorder the usual."
```

## Privacy

Whatever you send goes to Instinct and is handled under [Instinct's privacy policy](https://instinct.com). Credentials are stored in Home Assistant's config entry storage.

## Development

```bash
pip install -r requirements_test.txt
pytest tests/test_parsing.py
pytest tests/ha -o asyncio_mode=auto
```

## License

MIT
