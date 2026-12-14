"""Broadcast queue runner: throttling, dedupe, pause/resume/cancel, FloodWait / PEER_FLOOD handling.

Telegram-library agnostic: the client only needs `async send(contact, text, attachment_path, attachment_kind)`
and must raise the exceptions below. `telegram_service.py` maps Telethon errors onto them.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Awaitable, Callable, Optional, Protocol

from .storage import (B_CANCELLED, B_COMPLETED, B_PAUSED, B_RUNNING, B_STOPPED, B_WAITING_CAP,
                      KIND_ANNOUNCEMENT, KIND_INVITE, STATUS_OPTED_OUT, STATUS_SUBSCRIBED, Contact, Storage, utcnow)
from .throttle import Throttle, ThrottlePolicy, human_duration

log = logging.getLogger("tgb.sender")

MAX_TEXT = 4096
MAX_CAPTION = 1024
MAX_CONSECUTIVE_UNKNOWN_ERRORS = 5
MAX_FLOODWAIT_RETRIES = 3


class SendError(Exception):
    pass


class FloodWait(SendError):
    def __init__(self, seconds: int):
        super().__init__(f"Telegram asked to wait {seconds} seconds")
        self.seconds = int(seconds)


class PeerFlood(SendError):
    """Telegram flagged the account for spam-like sending. Stop everything."""


class AccountRestricted(SendError):
    """Account banned / logged out / deactivated. Stop everything."""


class RecipientError(SendError):
    """Permanent failure for this one recipient (blocked us, deleted account, privacy...)."""


class MessagingClient(Protocol):
    async def send(self, contact: Contact, text: str, attachment_path: str, attachment_kind: str) -> Optional[int]:
        ...


def render(text: str, contact: Contact) -> str:
    first = (contact.first_name or "").strip() or "there"
    full = contact.display_name if (contact.first_name or contact.last_name) else first
    from .formatting import render_stored
    return render_stored(text or "", first, full)


class BroadcastRunner:
    """Runs one broadcast inside an asyncio loop. Control methods are thread-safe."""

    def __init__(self, storage: Storage, client: MessagingClient, broadcast_id: int,
                 policy: Optional[ThrottlePolicy] = None, throttle: Optional[Throttle] = None,
                 on_event: Optional[Callable[[dict], None]] = None,
                 sleep: Optional[Callable[[float], Awaitable[None]]] = None,
                 tick: float = 0.5):
        self.storage = storage
        self.client = client
        self.bid = broadcast_id
        b = storage.get_broadcast(broadcast_id)
        if b is None:
            raise ValueError(f"broadcast {broadcast_id} not found")
        self.kind = b["kind"]
        self.policy = policy or ThrottlePolicy.from_settings(storage, self.kind)
        self.throttle = throttle or Throttle(self.policy)
        self.on_event = on_event or (lambda e: None)
        self._sleep_fn = sleep or asyncio.sleep
        self.tick = tick
        self._paused = threading.Event()
        self._cancelled = threading.Event()
        self.final_status: Optional[str] = None

    # ---- control (call from any thread)
    def pause(self):
        self._paused.set()
        self._emit("status", status=B_PAUSED, text="Paused. Click Resume to continue.")

    def resume(self):
        self._paused.clear()
        self._emit("status", status=B_RUNNING, text="Resumed.")

    def cancel(self):
        self._cancelled.set()
        self._paused.clear()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    # ---- helpers
    def _emit(self, type_: str, **kw):
        ev = {"type": type_, "broadcast_id": self.bid, **kw}
        try:
            self.on_event(ev)
        except Exception:
            log.exception("event callback failed")

    async def _sleep(self, seconds: float, reason: str = "") -> bool:
        """Interruptible sleep. Returns False if cancelled. Pause extends the wait."""
        if seconds > 0:
            self._emit("waiting", seconds=seconds, text=reason)
        remaining = float(seconds)
        while remaining > 0:
            if self._cancelled.is_set():
                return False
            step = min(self.tick, remaining)
            await self._sleep_fn(step)
            remaining -= step
        return await self._wait_if_paused()

    async def _wait_if_paused(self) -> bool:
        while self._paused.is_set():
            if self._cancelled.is_set():
                return False
            await self._sleep_fn(self.tick)
        return not self._cancelled.is_set()

    def _finish(self, status: str, detail: str = "") -> str:
        self.storage.set_broadcast_status(self.bid, status, detail)
        self.final_status = status
        counts = self.storage.broadcast_counts(self.bid)
        self._emit("finished", status=status, text=detail, **counts)
        log.info("broadcast %s finished: %s %s %s", self.bid, status, detail, counts)
        return status

    def _eligible(self, c: Optional[Contact]) -> Optional[str]:
        """Return a skip reason, or None if OK to send."""
        if c is None:
            return "contact deleted"
        if c.status == STATUS_OPTED_OUT:
            return "opted out"
        if not (c.in_telegram and c.tg_id):
            return "no open chat with you"
        if (self.kind == KIND_ANNOUNCEMENT and self.storage.get_bool("require_subscribed")
                and c.status != STATUS_SUBSCRIBED):
            return "hasn't said YES (Settings: 'only people who said YES' is on)"
        if self.kind == KIND_INVITE and (c.status == STATUS_SUBSCRIBED or c.invited_at):
            return "already subscribed or already asked"
        return None

    # ---- main loop
    async def run(self) -> str:
        st = self.storage
        b = st.get_broadcast(self.bid)
        if not b.get("confirmed_at"):
            return self._finish(B_CANCELLED, "Not sent: this message was never confirmed in the preview.")
        lock = st.peer_flood_lockout()
        if lock:
            return self._finish(B_PAUSED, "Sending is locked until "
                                f"{lock.astimezone():%a %I:%M %p} because Telegram limited the account (PEER_FLOOD).")
        st.set_broadcast_status(self.bid, B_RUNNING)
        self._run_sent = 0                      # for the flag log: what this run delivered
        self._run_first_sent = None
        self._last_ok = ("", None)
        pending = st.pending_deliveries(self.bid)
        self._emit("started", total=b["total"], pending=len(pending))
        unknown_streak = 0

        for i, cid in enumerate(pending):
            if not await self._wait_if_paused():
                break
            if st.delivery_status(self.bid, cid) != "pending":
                continue  # e.g. opted out while queued
            if st.sent_today(self.kind) >= self.policy.daily_cap:
                return self._finish(B_WAITING_CAP,
                                    f"Daily limit of {self.policy.daily_cap} reached. "
                                    "It will continue automatically tomorrow while the app is open.")
            contact = st.get_contact(cid)
            reason = self._eligible(contact)
            if reason:
                st.record_delivery(self.bid, cid, "skipped", reason)
                self._emit("skipped", contact_id=cid, name=contact.display_name if contact else str(cid), error=reason)
                continue

            text = render(b["text"], contact)
            attempts = 0
            while True:
                if self._cancelled.is_set():
                    break
                attempts += 1
                try:
                    msg_id = await self.client.send(contact, text, b["attachment_path"], b["attachment_kind"])
                except FloodWait as e:
                    log.warning("FloodWait %ss (attempt %s)", e.seconds, attempts)
                    if e.seconds > self.policy.max_auto_floodwait or attempts > MAX_FLOODWAIT_RETRIES:
                        return self._finish(B_PAUSED, f"Telegram asked us to wait {human_duration(e.seconds)}. "
                                            "Paused; resume later from History.")
                    if not await self._sleep(e.seconds + 5, f"Telegram asked to slow down; waiting {human_duration(e.seconds)}"):
                        break
                    continue
                except PeerFlood as pf:
                    from . import adaptive
                    ctx = adaptive.FloodContext(
                        broadcast_id=self.bid, kind=self.kind, run_delivered=self._run_sent,
                        run_started=self._run_first_sent,
                        last_ok_name=self._last_ok[0] or "", last_ok_chat_id=self._last_ok[1],
                        failed_name=contact.display_name, failed_chat_id=contact.tg_id,
                        policy=self.policy, error=str(pf) or "PEER_FLOOD")
                    # lowers the daily limit, starts the cooldown, and logs every detail
                    info = adaptive.record_flood(st, ctx=ctx)
                    until = st.peer_flood_lockout()
                    log.error("PEER_FLOOD after %s delivered today: stopping all sending until %s; %s",
                              info.delivered, until, info.message)
                    self._emit("alert", text=f"Telegram has limited this account for sending too many messages "
                               f"(PEER_FLOOD). {info.message} Sending stopped for {info.hours} hours. "
                               "Check @SpamBot in Telegram.")
                    return self._finish(B_STOPPED, f"Stopped: Telegram limited the account (PEER_FLOOD). "
                                        f"{info.message} Locked for {info.hours} hours to protect the account.")
                except AccountRestricted as e:
                    return self._finish(B_STOPPED, f"Stopped: account problem: {e}")
                except RecipientError as e:
                    st.record_delivery(self.bid, cid, "failed", str(e))
                    self._emit("failed", contact_id=cid, name=contact.display_name, error=str(e))
                    unknown_streak = 0
                    break
                except Exception as e:  # network or unexpected
                    log.exception("send to contact %s failed", cid)
                    st.record_delivery(self.bid, cid, "failed", f"{type(e).__name__}: {e}")
                    self._emit("failed", contact_id=cid, name=contact.display_name, error=f"{type(e).__name__}: {e}")
                    unknown_streak += 1
                    if unknown_streak >= MAX_CONSECUTIVE_UNKNOWN_ERRORS:
                        return self._finish(B_PAUSED, f"{unknown_streak} errors in a row (internet down?). Paused.")
                    break
                else:
                    unknown_streak = 0
                    st.record_delivery(self.bid, cid, "sent", tg_message_id=msg_id)
                    self._run_sent += 1
                    self._run_first_sent = self._run_first_sent or utcnow()
                    self._last_ok = (contact.display_name, contact.tg_id)
                    st.set_activity(cid, last_out=utcnow())
                    if self.kind == KIND_INVITE:
                        st.mark_invited(cid)
                    self._emit("sent", contact_id=cid, name=contact.display_name)
                    more = any(st.delivery_status(self.bid, x) == "pending" for x in pending[i + 1:])
                    if more and not await self._sleep(self.throttle.delay_after_send(), "Pausing between messages"):
                        break
                    break
            if self._cancelled.is_set():
                break

        if self._cancelled.is_set():
            with st.tx() as c:
                c.execute("UPDATE deliveries SET status='skipped', error='cancelled' "
                          "WHERE broadcast_id=? AND status='pending'", (self.bid,))
            return self._finish(B_CANCELLED, "Cancelled by you.")
        if st.pending_deliveries(self.bid):
            return self._finish(B_PAUSED, "Paused.")
        return self._finish(B_COMPLETED, "Done.")
