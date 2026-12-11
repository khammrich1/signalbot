# Building the Windows executable

**Build on Windows.** PyInstaller can't cross-compile, so a Windows `.exe` must be
built on Windows (a real PC, a VM, or a GitHub Actions `windows-latest` runner).

## Quick way

1. Install **Python 3.12 or 3.13 (64-bit)** from <https://www.python.org/downloads/windows/>.
   Tick **"Add python.exe to PATH"**.
2. *(Optional, for a setup wizard)* install **Inno Setup 6** from
   <https://jrsoftware.org/isinfo.php>.
3. Unzip the project, open the folder, and double-click **`build_windows.bat`**
   (or run it from a Command Prompt to see the output).

The script:
1. creates `venv-win\` and installs `requirements-dev.txt` (Telethon, keyring,
   PySide6-Essentials, PyInstaller, pytest)
2. runs the test suite (`pytest`, headless)
3. builds with `packaging\TelegramBroadcast.spec`, producing
   `dist\TelegramBroadcast\TelegramBroadcast.exe`
4. runs the built exe twice: `--demo --smoke-test` (window opens and closes) and
   `--self-check` (Telethon import OK, and **Windows Credential Manager** is
   available; the result is written to `%APPDATA%\OwnerIT Telegram Broadcast\self-check.txt`)
5. if Inno Setup is installed, builds
   `installer-output\TelegramBroadcast-Setup-1.1.1.exe`

## Manual way

```bat
py -3 -m venv venv-win
venv-win\Scripts\activate
pip install -r requirements-dev.txt
set QT_QPA_PLATFORM=offscreen && python -m pytest -q && set QT_QPA_PLATFORM=
pyinstaller --noconfirm --clean packaging\TelegramBroadcast.spec
start "" /wait dist\TelegramBroadcast\TelegramBroadcast.exe --self-check
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

## What's in the spec (`packaging/TelegramBroadcast.spec`)

* **One-folder** build (`dist\TelegramBroadcast\`) rather than `--onefile`: it
  starts faster, and antivirus tools flag it less often. Inno Setup turns the folder
  into a single installer.
* `console=False` (no black console window); logs go to `%APPDATA%`.
* Hidden imports for `keyring.backends.*` and `win32ctypes` (the Windows Credential
  Manager backend), and all `telethon` submodules (Telethon loads TL types dynamically).
* `copy_metadata("keyring")`: keyring discovers its backends through package
  metadata, so without it the frozen app would fall back to "no keyring".
* UPX disabled (UPX-packed executables cause antivirus false positives).
* Bundles `assets/` (icon) and `docs/` (user guide, opened from the Help menu).
* Windows version resource from `packaging/version_info.txt`.

Expected size: about 190 MB unpacked, about 70 MB installer.

## Installer (`packaging/installer.iss`)

* Per-user install to `%LOCALAPPDATA%\Programs\OwnerIT Telegram Broadcast`
  (`PrivilegesRequired=lowest`, no admin prompt)
* Start-menu shortcuts: app, **Demo (practice, sends nothing)**, User Guide,
  Uninstall; optional desktop shortcut
* Uninstall keeps the user's data and credential entries (documented in INSTALL.md)
* Change `AppVersion` in both `installer.iss` and `version_info.txt` for new releases.
  Keep the `AppId` GUID the same so upgrades replace the old version.

## Code signing (recommended before giving it to clients)

Unsigned apps trigger SmartScreen ("Windows protected your PC"). To avoid that,
sign both `TelegramBroadcast.exe` and the setup file with a code-signing
certificate (e.g. via Azure Trusted Signing or an OV/EV certificate):

```bat
signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /a dist\TelegramBroadcast\TelegramBroadcast.exe
signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /a installer-output\TelegramBroadcast-Setup-1.1.1.exe
```

(Inno Setup can also sign automatically with a `SignTool=` directive.) This costs
money, so it wasn't done here.

## Building in CI (optional)

A GitHub Actions job on `windows-latest` can run the same steps:
`actions/setup-python@v5` (3.12), `pip install -r requirements-dev.txt`,
`pytest`, `pyinstaller packaging/TelegramBroadcast.spec`, then
`choco install innosetup` and `iscc packaging/installer.iss`, and upload
`installer-output/*.exe` as an artifact.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `--self-check` says credential store **NOT AVAILABLE** | keyring metadata or win32ctypes missing from the bundle. Make sure you built with the provided spec (not a bare `pyinstaller run_app.py`). |
| Exe opens and closes immediately | Run `TelegramBroadcast.exe --self-check`, then look in `%APPDATA%\OwnerIT Telegram Broadcast\logs\app.log`. |
| Antivirus quarantines the exe | One-folder + no UPX already reduces this. Code-sign it, or submit a false-positive report to the AV vendor. |
| `qt.qpa.plugin: Could not load the Qt platform plugin "windows"` | Rebuild with `--clean`. Don't move single files out of the `dist\TelegramBroadcast` folder. |
