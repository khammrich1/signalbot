# PyInstaller spec - build on Windows with:  pyinstaller --noconfirm packaging\TelegramBroadcast.spec
# Output: dist\TelegramBroadcast\TelegramBroadcast.exe  (one-folder build; wrap with Inno Setup for an installer)
import os
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

hidden = (collect_submodules("keyring.backends")
          + collect_submodules("telethon")
          + ["win32ctypes.core", "win32ctypes.pywin32.win32cred"])

datas = [
    (os.path.join(ROOT, "assets"), "assets"),
    (os.path.join(ROOT, "docs"), "docs"),
] + copy_metadata("keyring")

a = Analysis(
    [os.path.join(ROOT, "run_app.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtQuick",
              "PySide6.QtQml", "PySide6.QtPdf", "PySide6.QtCharts", "PySide6.QtMultimedia"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TelegramBroadcast",
    debug=False,
    strip=False,
    upx=False,          # UPX-packed exes trigger more antivirus false positives
    console=False,      # windowed app; logs go to %APPDATA%\OwnerIT Telegram Broadcast\logs
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    version=os.path.join(ROOT, "packaging", "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="TelegramBroadcast")
