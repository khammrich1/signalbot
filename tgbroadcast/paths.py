"""Where the app keeps its files. Windows: %APPDATA%\\OwnerIT Telegram Broadcast."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def app_dir() -> Path:
    override = os.environ.get("TGB_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def db_path() -> Path:
    return app_dir() / "data.db"


def log_dir() -> Path:
    d = app_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def attachments_dir() -> Path:
    d = app_dir() / "attachments"
    d.mkdir(parents=True, exist_ok=True)
    return d


def backups_dir() -> Path:
    d = app_dir() / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d
