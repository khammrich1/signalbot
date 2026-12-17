# OwnerIT Telegram Broadcast

A simple Windows app for sending **one message to everyone you already have an
open Telegram chat with**, one person at a time, from your own Telegram account.
No channel needed. Built by Owner IT (itfortheowner.com) for a client whose
channels kept getting taken down.

**Workflow:** open the app → type a message → choose who (everyone, or a "gone
quiet" filter) → **Preview** → **Send**.

![Send tab](docs/img/04_send_tab.png)

## What it does

* **Default recipients = every open 1:1 chat with a real person** (no groups,
  channels, bots, yourself, deleted accounts or the Telegram service account),
  all ticked. Consent is **not** required to send.
* **Stale-conversation filters:** *They haven't replied in N days*, *No messages
  either way in N days*, *I haven't messaged them in N days* (N = 7/14/30/60/90 or
  custom), plus *Only people who said YES*. Each person shows "last reply" and
  "last message" age.
* **Text, photos, videos, files**, with `{first_name}` personalization and an
  automatic "Reply STOP to unsubscribe." line (on by default).
* **Formatting buttons** (Bold, Italic, Underline, Strikethrough, Clear formatting) on the
  Send and Ask tabs, v1.1.2. Formatting is sent as Telegram formatting entities, never as
  parsed HTML/Markdown, so `<`, `>`, `&`, `*`, `_` typed in a message are always literal.
* **v1.1.2:** **Monospace** button (Telegram code entity), **Font ▾** menu (Normal, Serif Bold,
  Serif Italic, Sans Bold, Script, Small Caps, Double-Struck as Unicode styled letters; `{first_name}`
  is never changed), **😊 Emoji** picker, **Estimated send time** on the Send/Ask tabs, in the preview
  and as **Est. time remaining** while sending, and a **Sort by:** dropdown (recent activity, replies,
  name) whose order is also the send order. History highlights the newest row automatically.
* **v1.1.6:** Fixes "Can't reach this person (ValueError)" for people you can message normally in Telegram. The app now saves each person's Telegram access_hash when it loads your chats, loads the chats before every send, and tries once more after reloading the chats if a person can't be identified. People who still can't be identified get a clearer message. **History → Retry 'not delivered' (unreachable)** puts only those ValueError failures back in line and sends to them; people who already got the message are never messaged again. The recipient-list **Clear** button now unticks everyone even when a search is typed in, and **Clear pause…** is always clickable and says so when sending isn't paused.
* **v1.1.5:** **Hot / Cold** choice on the Send and Ask tabs: **All / Hot only / Cold only**. Hot = they've messaged you before; Cold = they never have; **Unknown** = the app couldn't check yet (reply lookup skipped, e.g. after a FloodWait). Unknown people are labelled Unknown, counted separately, and left out of Hot only / Cold only. Works together with the Show filters, Sort by and opt-out exclusion. Each person shows a Hot / Cold / Unknown tag in the recipient lists and in the preview. Multi-select in the recipient lists (Send and Ask): Ctrl+click, Shift+click and Ctrl+A highlight rows; Space or the right-click menu (**Tick selected / Untick selected / Tick all visible / Untick all visible**) ticks or unticks them together, and ticking one highlighted row applies to all highlighted rows. Opted-out people stay left out. In Settings, the **Limit in force now** lines (one for Announcements, one for Permission requests) follow the Messages per day boxes and the automatic-lowering checkbox as you change them, and say "Not saved yet" until you click **Save settings**; a green "Settings saved" note next to the button confirms the save. **Use my own daily limit again** saves unsaved Settings edits and clears the automatic limit straight away, and unsaved Settings edits are saved when you leave the Settings tab, open the preview, or close the app. A limit you cleared yourself is never re-applied from History.
* **v1.1.4:** **Send over (hours)** can now be set from 1 to **24** hours (it stopped at 16 before). The default is still 8.
* **v1.1.3:** **Automatic pacing** in Settings (messages per day + send over N hours, default 40 a day
  over 8 h, never under 90 s between messages) with a live readout; **adaptive daily limit** that
  halves after a Telegram PEER_FLOOD (minimum 10) and climbs back about 20% a day after 3 clean days;
  configurable **cooldown** (1 to 72 h, default 48 h) with a **Clear pause** button; plain-language
  help explaining that Telegram, not the app, sets the limit; a **Telegram flag log** (Settings) that records every PEER_FLOOD in full (time, broadcast, counts, timing, last OK / failed recipient, pacing, raw error, cooldown, new cap) with a summary line and **Export CSV**. All send-time estimates use the automatic pacing.
* **Preview → confirm → one Send button** (confirmation enforced in code). Live
  progress with delivered/failed lists, **pause, resume, cancel**.
* **Opt-outs:** STOP/UNSUBSCRIBE replies opt people out automatically (live, plus
  a catch-up scan on refresh). Opted-out people are always left out and shown
  greyed out in the list and in the preview.
* **Account protection (v1.1.3):** **automatic pacing** is the default: you type *messages per day* and
  *send over N hours* (1 to 24, default 8) and the app spreads the messages evenly with +/-25% random
  jitter and a longer break every 15 to 20 messages, never closer than **90 s** apart (numbers that
  don't fit are lowered with a warning). **Manual (advanced)** keeps the old delay/break fields.
  After a `PEER_FLOOD` the app stops, pauses sending for a configurable cooldown (1 to 72 h, default
  48 h, **Clear pause** button with an @SpamBot reminder) and **lowers the daily limit to about half of
  what was delivered that day (minimum 10)**; after 3 clean days it earns it back about 20% a day, never
  above your own setting. FloodWait honored. No account rotation, no device spoofing, no limit evasion.
* **No duplicates:** nobody is queued twice in a broadcast, resumes never resend,
  and the same content isn't resent to someone within 7 days.
* **Optional extras:** one-time "Ask for permission" (reply YES/STOP), a "said
  YES" list and an off-by-default "only people who said YES" switch, saved
  groups, message history, **Backup my network** CSV export/import.
* **Security:** official API (api_id/api_hash), login with phone + code + 2FA;
  the session and api_hash live in Windows Credential Manager. SQLite data and
  rotating logs live in `%APPDATA%`, and the logs never contain secrets.
* **Demo mode** (`--demo`) with fake contacts for training. Sends nothing and
  never loads the Telegram library.

> **Risk, stated plainly:** sending the same message to many open chats can
> still get a Telegram account limited, especially if people tap "Report spam".
> The pacing, STOP line, opt-outs and preview reduce that risk; they can't remove
> it. See [ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Documents

| Doc | For |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Bot API vs client API, consent and anti-spam reasoning, design |
| [INSTALL.md](docs/INSTALL.md) | Installing / running / where data lives |
| [TELEGRAM_API_SETUP.md](docs/TELEGRAM_API_SETUP.md) | Getting api_id / api_hash from my.telegram.org |
| [USER_GUIDE.md](docs/USER_GUIDE.md) | Step-by-step guide for the (non-technical) client |
| [BUILD_WINDOWS_EXE.md](docs/BUILD_WINDOWS_EXE.md) | PyInstaller + Inno Setup build |

## Project layout

```
telegram-broadcast/
  run_app.py                 PyInstaller entry
  build_windows.bat          one-click Windows build (tests → exe → installer)
  requirements.txt           runtime deps (Telethon, keyring, PySide6-Essentials)
  requirements-dev.txt       + pytest, pyinstaller
  tgbroadcast/
    app.py                   entry point (--demo, --smoke-test, --self-check)
    storage.py               SQLite: contacts, consent_log, groups, broadcasts, deliveries, settings
    formatting.py            stored format for bold/italic/underline/strikethrough + entity spans
    sender.py                BroadcastRunner: queue, throttle, pause/resume/cancel, FloodWait/PEER_FLOOD
    throttle.py              jitter, rests, daily caps, time estimates
    telegram_service.py      Telethon login/dialogs/send/STOP-YES listener, error mapping
    consent.py, keywords.py  reply → opt-in/opt-out rules
    filters.py               stale-conversation filters + age labels
    csv_io.py                export/import/backup
    secrets_store.py         keyring (Windows Credential Manager) wrapper
    demo_service.py          offline fake Telegram for demo + tests
    paths.py, logging_setup.py
    gui/                     PySide6 main window + dialogs
  tests/                     pytest suite (storage, filters, dedupe, opt-out, throttle, sender, Telethon mocks, demo, headless GUI)
  packaging/                 PyInstaller spec, version info, Inno Setup script
  tools/make_screenshots.py  regenerates docs/img from demo mode
  assets/                    icon
```

## Developer quick start

```bash
python -m venv venv && venv/bin/pip install -r requirements-dev.txt   # Windows: venv\Scripts\...
QT_QPA_PLATFORM=offscreen venv/bin/python -m pytest -q
venv/bin/python -m tgbroadcast --demo
```

## Known limits

* The app must be open to send and to catch STOP/YES replies live. Replies that
  arrive while it's closed are caught at the next refresh, but only if that
  reply is still the **latest message** in the chat.
* "Last reply from them" for chats where *your* message is the latest needs one
  lookup per changed chat on refresh. If Telegram asks to slow down, the rest of
  those lookups are skipped until the next refresh (those chats keep their old
  value or show "never").
* Only 1:1 chats with real users are listed (no groups, channels, or bots).
* Telegram's anti-spam rules aren't public. No setting can guarantee an account
  will never be limited, especially if recipients press "Report spam".
* For lists in the many hundreds or thousands, or if the account gets flagged,
  add an opt-in **bot** (see ARCHITECTURE.md, "Upgrade path").
