# Architecture & Compliance Review (read before implementation)

**Project:** Telegram Broadcast Manager (OwnerIT client build)
**Goal:** let a non-technical person type one message and send it to the people
they already have open Telegram chats with (follow-ups, sales), without depending
on a Telegram channel (which can be taken down).

---

## 1. The two ways software can talk to Telegram

### A. Telegram Bot API (a bot made with @BotFather)

| | |
|---|---|
| Who sends | A separate bot account (`@SomethingBot`), not the client's own name |
| Can it start a conversation? | **No.** A bot can only message a user who has opened the bot and pressed **Start** (or messaged it first). It cannot see or reach the client's existing private chats at all. |
| Reaching existing contacts | Impossible until each contact opens the bot and presses Start |
| Rate limits | ~30 messages/second overall, ~1 message/second per chat; generous |
| Account risk | Low. A bot that only messages people who pressed Start is the use case Telegram designed bots for. Users can block the bot at any time. |
| Consent | Built in: pressing Start is an explicit, logged action. `/stop` is easy to implement. |
| Authentication | One bot token, no phone login |

### B. Telegram client API (MTProto) via Telethon, logged in as the client's own account

| | |
|---|---|
| Who sends | The client's own personal/business Telegram account, under their own name |
| Can it start a conversation? | Technically yes. It can message anyone in the account's dialog list and resolve usernames and phone contacts. |
| Reaching existing contacts | Yes. It sees every existing private chat (dialog). |
| Rate limits | Undocumented and stricter. Telegram responds with `FloodWaitError` ("wait N seconds") and, if it thinks the account is spamming, **`PEER_FLOOD`**, which blocks messaging non-mutual contacts for hours to days. Repeated reports lead to **permanent limits or account bans** (and @SpamBot restrictions). |
| Account risk | Real. Automated, identical, high-volume messages from a user account are what Telegram's anti-spam system looks for. If recipients press "Report spam", the account gets limited. |
| Consent | **Not built in.** Software has to track it. |
| Authentication | Official `api_id` / `api_hash` from <https://my.telegram.org>, then phone number, login code and (if set) 2FA password. This is an officially supported API; Telethon is a widely used open-source client library for it. |

### The rules that apply either way

* Telegram's Terms of Service and API Terms prohibit **sending spam, including
  mass unsolicited messages**, and prohibit using the API to flood or abuse users.
  Telegram enforces this automatically (FloodWait, PEER_FLOOD, account limits) and
  by user reports.
* Many jurisdictions (for example the EU's GDPR/ePrivacy rules and Canada's CASL)
  also require prior consent for commercial electronic messages and an easy
  opt-out. Keeping a record of *who agreed, when, and how* is the defense if anyone
  complains.

## 2. Decision history (read this)

* **v1.0 (Nov 27):** consent-gated. Announcements could only go to contacts
  marked *Subscribed* after a YES reply or a recorded note.
* **v1.1 (Nov 29, current):** Owner IT (Kyle) decided to build what the client
  actually asked for: **message everyone they already have an open 1:1 chat
  with**, plus a "gone quiet" filter for follow-ups. Consent is no longer a gate.
  The YES list, permission ask and backups stay as optional extras.

### Being honest about the risk

An open chat is not the same as the person asking for announcements, and
Telegram's Terms prohibit spam and unsolicited bulk messaging. Sending the same
message to hundreds of open chats from a personal account **can still get the
account limited (`PEER_FLOOD`) or banned**, especially if recipients tap
**"Report spam"**. That's the same mechanism that took the client's channels down.
Nothing in this app can guarantee that won't happen. What it does is keep the
risk down and avoid making it worse:

| Safeguard | Why |
|---|---|
| Only people with an **existing open 1:1 dialog** with this account | No scraping, no cold outreach, no groups/channels, no bots, no deleted accounts, no Telegram service account |
| **Preview + confirm** before anything is queued (enforced in storage and runner, not only the GUI) | No accidental blasts |
| One message at a time. **Automatic pacing** (v1.1.3): N messages over H hours, +/-25% jitter, a longer break every 15 to 20, never under 90 s apart (`pacing.py`). Daily cap continues next day | Doesn't fire hundreds of messages in seconds |
| `{first_name}` personalization | Messages are less identical |
| "Reply STOP to unsubscribe." footer (on by default) + automatic STOP/UNSUBSCRIBE opt-out | Gives people an alternative to "Report spam"; opted-out people are always left out and shown as left out |
| FloodWait honored (short waits automatically, long waits pause) | Telegram's own rate limit is respected, never worked around |
| `PEER_FLOOD` → immediate stop, configurable lockout (1 to 72 h, default 48 h), daily limit lowered to about half of that day's deliveries (min 10), earned back slowly after 3 clean days (`adaptive.py`) | Stops digging the hole deeper and backs off further each time |
| No duplicates per broadcast, no repeat of the same content within 7 days, resume never resends | No double messages |
| Optional "only people who said YES" switch, optional permission ask | For the most important messages, or if the account ever gets flagged |
| Backup my network (CSV) | The client keeps their network if the account is restricted |

What the app does **not** do: rotate accounts, spoof devices, bypass
FloodWait/PEER_FLOOD, message people without an open dialog, or message groups or
channels.

## 3. Chosen architecture

**Send from the client's own account through the official client API (Telethon,
api_id/api_hash from my.telegram.org) to their existing open 1:1 chats, with
conservative pacing and automatic opt-outs.**

* A **bot can't do this job**: it can't see or start conversations with the
  client's existing chats.
* The **recipient list is built from the account's own dialog list** on each
  refresh. Chats that disappear are marked closed and are no longer sendable.
* **Stale-conversation data** comes from the same refresh: the last message in
  each dialog gives "last message either way" and its direction. When the last
  message is ours, one small lookup (`get_messages(from_user=them, limit=1)`)
  finds their last reply. It only runs when the chat changed since the last
  refresh, with a short pause between lookups, and lookups stop for the rest of
  the refresh at the first FloodWait. Live incoming messages update "last reply"
  while the app is open; our own sends update "last message from me".
* **Filters:** everyone; they haven't replied in N days; no message either way
  in N days; I haven't messaged them in N days; only people who said YES.
  Presets are 7/14/30/60/90 days or a custom number. "Never" counts as stale.
* **Upgrade path** if volume grows or the account gets flagged: an opt-in bot
  (`/start` = subscribe, `/stop` = unsubscribe). Bot subscribers can be messaged
  at much higher volume with far less account risk. The YES list data carries over.

## 4. Component design

```
+-------------------- GUI (PySide6, main thread) -------------------+
|  Send tab: message, attachment, recipients, groups, Preview/Send  |
|  People tab: consent marking, opt-outs, CSV import/export         |
|  History tab: past broadcasts, per-recipient results, resume      |
|  Settings: delays, daily cap, footer, logout                      |
+---------------------------+---------------------------------------+
                            | Qt signals (thread-safe)
+---------------------------v---------------------------------------+
|  Asyncio worker thread                                           |
|   TelegramService (Telethon)  <- login, dialogs, send, STOP listener|
|   BroadcastRunner  <- queue, dedupe, throttle, pause/resume/cancel |
|   Throttle         <- jitter, rests, daily cap                     |
+---------------------------+---------------------------------------+
                            |
+---------------------------v---------------------------------------+
| Storage (SQLite, %APPDATA%\OwnerIT Telegram Broadcast\data.db)    |
|  contacts, consent_log, groups, broadcasts, deliveries, settings  |
| Secrets (Windows Credential Manager via keyring):                 |
|  api_hash, Telethon session string. Never written to disk in clear|
| Logs: %APPDATA%\...\logs\app.log (rotating, no secrets)           |
+-------------------------------------------------------------------+
```

* **Dedupe:** `deliveries` has primary key `(broadcast_id, contact_id)`, so a
  contact can only be queued once per broadcast, and a resumed broadcast never
  re-sends to someone already marked sent. Across broadcasts, the same message
  content (hash of text + attachment) is skipped for anyone who received it in
  the last 7 days. A broadcast row must carry `confirmed_at` (set only by the
  preview's Send button) or the runner refuses it.
* **Opt-out:** manual button, automatic on a reply that is `STOP`,
  `UNSUBSCRIBE`, `OPT OUT`, etc. (live while the app is open, and checked
  against each chat's latest message on every refresh). Opted-out contacts can't
  be selected (shown greyed out as "left out"), and they're re-checked right
  before each individual send, along with whether the chat is still open.
* **Crash safety:** every delivery is written to SQLite as it happens. If the app
  closes mid-broadcast, it shows as *Paused* in History and can be resumed
  without duplicates.

## 5. Technology choices

| Need | Choice | Why |
|---|---|---|
| Telegram | **Telethon 1.x** (MTProto client API) | Official API with your own api_id/api_hash; mature, pure Python, packages cleanly |
| GUI | **PySide6 (Qt)** | Native-looking on Windows, well supported by PyInstaller, and it can run headless (offscreen) so the GUI can be tested automatically. tkinter was considered: smaller, but harder to test and looks dated. |
| Storage | **SQLite** (WAL) in `%APPDATA%\OwnerIT Telegram Broadcast\data.db` | Zero setup, survives crashes, single file to back up |
| Secrets | **keyring**, which uses Windows Credential Manager | api_hash + Telethon session string never touch disk in plain text; protected by the Windows login (DPAPI) |
| Logs | `logging` RotatingFileHandler, 1 MB × 5, in `%APPDATA%\...\logs` | No codes, passwords, api_hash or session data are logged |
| Packaging | **PyInstaller** one-folder build + **Inno Setup** installer | Per-user install, no admin rights, Start-menu shortcut; one-folder starts faster and trips antivirus less than one-file |

## 6. What this app will not do (on purpose)

* Message anyone who doesn't have an existing open 1:1 chat with this account.
* Message groups, channels, or bots, or scrape member lists.
* Send without a preview and confirmation.
* Message people who opted out.
* Use multiple accounts, rotate accounts, spoof devices, or work around FloodWait/PEER_FLOOD.
* Send more than the daily cap without the user raising it in Settings (with a warning).
