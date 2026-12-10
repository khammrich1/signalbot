# Installation

## Option A: Installer (recommended for the client)

1. Get **`TelegramBroadcast-Setup-1.1.0.exe`** from OwnerIT (built with
   [BUILD_WINDOWS_EXE.md](BUILD_WINDOWS_EXE.md)).
2. Double-click it. No administrator rights are needed; it installs just for
   the current Windows user.
3. If Windows SmartScreen says *"Windows protected your PC"*, click **More info →
   Run anyway**. This appears because the installer isn't code-signed yet (see
   BUILD_WINDOWS_EXE.md, "Code signing").
4. Tick **Create a desktop shortcut**, then click **Install**, then **Finish**.
5. Follow [TELEGRAM_API_SETUP.md](TELEGRAM_API_SETUP.md) once to get the api_id
   and api_hash, then [USER_GUIDE.md](USER_GUIDE.md).

The Start menu also gets a **Demo (practice, sends nothing)** shortcut.

**System requirements:** Windows 10 or 11 (64-bit), about 250 MB of disk space,
internet connection. The app must be **open** for messages to send (it doesn't
run as a background service).

## Option B: Portable folder

Copy the `TelegramBroadcast` folder (from `dist\` after a build) anywhere, e.g.
`Documents\TelegramBroadcast`, and double-click `TelegramBroadcast.exe`.

## Option C: Run from source (developers)

```bat
REM Python 3.12 or 3.13, 64-bit, from python.org
cd telegram-broadcast
py -3 -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python -m tgbroadcast            REM real mode
python -m tgbroadcast --demo     REM offline demo, sends nothing
python -m tgbroadcast --self-check
```

macOS/Linux also work from source (`python3 -m tgbroadcast`), but Windows is
the supported target. On Linux a keyring backend (e.g. GNOME Keyring /
SecretService) is required for real mode.

## Where things are stored

| What | Where |
|---|---|
| Chats list, last-reply times, opt-outs, YES list, groups, history, settings | `%APPDATA%\OwnerIT Telegram Broadcast\data.db` (SQLite) |
| Copies of sent attachments | `%APPDATA%\OwnerIT Telegram Broadcast\attachments\` |
| Automatic copies of network backups | `%APPDATA%\OwnerIT Telegram Broadcast\backups\` |
| Logs | `%APPDATA%\OwnerIT Telegram Broadcast\logs\app.log` (rotates at 1 MB, keeps 5) |
| api_hash and Telegram login session | **Windows Credential Manager** (*OwnerIT Telegram Broadcast* entries), not in any file |
| Demo-mode data | `%APPDATA%\OwnerIT Telegram Broadcast\demo\` (separate from real data) |

## Moving to a new computer

1. On the old PC: **Backup my network** (or copy `data.db` while the app is closed).
2. Install on the new PC, log in, and **People → Import CSV…** the backup. Opt-outs
   and the YES list come along. Then **🔄 Refresh from Telegram** to load the
   open chats and last-reply times. (Or copy `data.db` into the same folder.)
3. On the old PC: **Settings → Log out of Telegram**.

## Uninstall

Windows Settings → Apps → *OwnerIT Telegram Broadcast* → Uninstall. Your data
folder and Credential Manager entries are kept. To remove everything, first
**Settings → Log out of Telegram** in the app, then delete
`%APPDATA%\OwnerIT Telegram Broadcast`.
