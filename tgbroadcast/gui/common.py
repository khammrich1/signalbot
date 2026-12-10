"""Qt helpers: run coroutines on the Telegram worker thread and get results back on the GUI thread."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QWidget

from ..storage import parse_iso

log = logging.getLogger("tgb.gui")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}

STYLE = """
QWidget { font-size: 10.5pt; }
QPushButton { padding: 6px 12px; }
QPushButton#primary { background: #2AABEE; color: white; font-weight: bold; font-size: 12pt;
                      padding: 10px 22px; border-radius: 6px; border: none; }
QPushButton#primary:disabled { background: #9fd6f2; }
QPushButton#danger { color: #b00020; }
QLabel#hint { color: #555; }
QLabel#banner { background: #fff4ce; border: 1px solid #e0c060; padding: 6px; border-radius: 4px; }
QLabel#bad { background: #fde7e9; border: 1px solid #d13438; padding: 6px; border-radius: 4px; }
QLabel#h1 { font-size: 14pt; font-weight: bold; }
"""


class Bridge(QObject):
    """Thread-safe: emit from any thread, the callable runs on the GUI thread."""
    call = Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._invoke)

    @Slot(object)
    def _invoke(self, fn):
        try:
            fn()
        except Exception:
            log.exception("GUI callback failed")


def run_async(bridge: Bridge, service, coro, on_ok: Optional[Callable] = None,
              on_err: Optional[Callable[[Exception], None]] = None):
    fut = service.submit(coro)

    def done(f):
        try:
            res = f.result()
        except Exception as e:  # noqa
            log.warning("async op failed: %s: %s", type(e).__name__, e)
            if on_err:
                bridge.call.emit(lambda: on_err(e))
            return
        if on_ok:
            bridge.call.emit(lambda: on_ok(res))

    fut.add_done_callback(done)
    return fut


def attachment_kind(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return "file"


def local_time(iso_str: str, fmt: str = "%b %d %Y, %I:%M %p") -> str:
    dt = parse_iso(iso_str)
    if not dt:
        return ""
    return dt.astimezone().strftime(fmt)


def error_box(parent: QWidget, title: str, text: str):
    QMessageBox.critical(parent, title, text)


def info_box(parent: QWidget, title: str, text: str):
    QMessageBox.information(parent, title, text)


def ask(parent: QWidget, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes


STATUS_LABELS = {
    "none": "Open chat",
    "subscribed": "Said YES ✓",
    "opted_out": "Opted out",
}

BROADCAST_LABELS = {
    "running": "Sending…",
    "paused": "Paused",
    "waiting_daily_cap": "Continues tomorrow",
    "cancelled": "Cancelled",
    "completed": "Done",
    "stopped": "Stopped by Telegram limit",
}


def now_local_str() -> str:
    return datetime.now().strftime("%b %d, %I:%M %p")
