"""Offline demo / test double for TelegramService. Sends NOTHING to Telegram.

Run with:  python -m tgbroadcast --demo
"""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Callable, Optional

from .sender import RecipientError
from .storage import Contact, Storage
from .telegram_service import AsyncWorker

log = logging.getLogger("tgb.demo")

DEMO_PEOPLE = [
    ("Alicia", "Gomez"), ("Ben", "Carter"), ("Chloe", "Nguyen"), ("Darius", "Reed"), ("Elena", "Petrova"),
    ("Frank", "Miller"), ("Grace", "Lee"), ("Hassan", "Ali"), ("Ivy", "Chen"), ("Jamal", "Brooks"),
    ("Kara", "Olsen"), ("Luis", "Ortega"), ("Maya", "Singh"), ("Noah", "Kim"), ("Olivia", "Hart"),
    ("Priya", "Patel"), ("Quinn", "Hayes"), ("Rosa", "Diaz"), ("Sam", "Wright"), ("Tara", "Byrne"),
]


class DemoTelegramService:
    demo = True

    def __init__(self, storage: Storage, secrets=None, worker: Optional[AsyncWorker] = None,
                 fail_rate: float = 0.08):
        self.storage = storage
        self.worker = worker or AsyncWorker()
        self.fail_rate = fail_rate
        self._cb: Optional[Callable[[str, str], None]] = None
        self.sent: list[tuple[int, str]] = []
        self.sent_formatting: list[list] = []   # formatting spans per demo "send" (demo only)

    def submit(self, coro):
        return self.worker.submit(coro)

    def has_saved_credentials(self) -> bool:
        return True

    def save_api_credentials(self, api_id, api_hash):
        pass

    async def connect(self) -> bool:
        return True

    async def send_code(self, phone):
        pass

    async def sign_in_code(self, code):
        return "ok"

    async def sign_in_password(self, pw):
        pass

    async def me_name(self) -> str:
        return "Demo Shop (offline demo - nothing is sent)"

    async def logout(self):
        pass

    async def disconnect(self):
        pass

    def set_reply_callback(self, cb):
        self._cb = cb

    # (days since their last reply, days since my last message); None = never
    DEMO_ACTIVITY = [(2, 1), (5, 5), (9, 3), (12, 12), (16, 15), (20, 2), (25, 25), (33, 30), (40, 8), (47, 47),
                     (55, 50), (62, 61), (70, 4), (80, 79), (95, 90), (120, 120), (150, 20), (200, 199), (None, 30),
                     (None, None)]

    def set_activity_callback(self, cb):
        pass

    async def sync_dialogs(self, progress=None) -> dict:
        from datetime import timedelta
        from .storage import utcnow
        added, seen = 0, []
        now = utcnow()
        for i, (f, l) in enumerate(DEMO_PEOPLE):
            tg = 900000 + i
            seen.append(tg)
            if self.storage.find_contact(tg_id=tg) is None:
                added += 1
            cid = self.storage.upsert_telegram_contact(tg, f, l, f"{f.lower()}_{l.lower()}", "")
            din, dout = self.DEMO_ACTIVITY[i % len(self.DEMO_ACTIVITY)]
            self.storage.set_activity(
                cid,
                last_in=(now - timedelta(days=din, hours=3)) if din is not None else None,
                last_out=(now - timedelta(days=dout, hours=1)) if dout is not None else None)
            self.storage.mark_reply_checked(cid)      # demo data is complete: never "Unknown"
        closed = self.storage.mark_open_dialogs(seen)
        return {"added": added, "open": len(seen), "closed": closed, "opted_out": 0, "subscribed": 0, "declined": 0}

    async def send(self, contact: Contact, text: str, attachment_path: str = "", attachment_kind: str = ""):
        await asyncio.sleep(0.05)
        from . import formatting as fmt
        spans = []
        if fmt.is_formatted(text):   # same conversion as the real service, so the demo shows what would be sent
            text, spans = fmt.to_plain_and_spans(text)
        if random.random() < self.fail_rate:
            raise RecipientError("Their privacy settings don't allow messages (demo)")
        self.sent.append((contact.id, text))
        self.sent_formatting.append(spans)
        log.info("[DEMO] would send to %s: %r (+%s)", contact.display_name, text[:40], attachment_kind or "text")
        return len(self.sent)
