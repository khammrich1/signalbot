"""Recipient filters for the Send tab: everyone, stale conversations, said-YES only."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, Optional

from .storage import STATUS_SUBSCRIBED, Contact, parse_iso, utcnow

F_ALL = "all"                  # everyone with an open 1:1 chat
F_NO_REPLY = "no_reply"        # they haven't messaged me in N days (or never)
F_QUIET = "quiet"              # no message either way in N days
F_NOT_MESSAGED = "not_messaged"  # I haven't messaged them in N days (or never)
F_SUBSCRIBED = "subscribed"    # said YES (optional list)

FILTERS = [
    (F_ALL, "Everyone in my chats"),
    (F_NO_REPLY, "They haven't replied in…"),
    (F_QUIET, "No messages either way in…"),
    (F_NOT_MESSAGED, "I haven't messaged them in…"),
    (F_SUBSCRIBED, "Only people who said YES"),
]
NEEDS_DAYS = {F_NO_REPLY, F_QUIET, F_NOT_MESSAGED}
DAY_PRESETS = [7, 14, 30, 60, 90]


def _older_than(ts: str, cutoff: datetime) -> bool:
    """True if the timestamp is missing (never) or older than the cutoff."""
    dt = parse_iso(ts)
    return dt is None or dt < cutoff


def apply_filter(contacts: Iterable[Contact], mode: str, days: int = 30,
                 now: Optional[datetime] = None) -> list[Contact]:
    now = now or utcnow()
    cutoff = now - timedelta(days=max(0, int(days)))
    out = []
    for c in contacts:
        if mode == F_ALL:
            ok = True
        elif mode == F_NO_REPLY:
            ok = _older_than(c.last_in_at, cutoff)
        elif mode == F_QUIET:
            ok = _older_than(c.last_msg_at, cutoff)
        elif mode == F_NOT_MESSAGED:
            ok = _older_than(c.last_out_at, cutoff)
        elif mode == F_SUBSCRIBED:
            ok = c.status == STATUS_SUBSCRIBED
        else:
            raise ValueError(f"unknown filter {mode}")
        if ok:
            out.append(c)
    return out


def age(ts: str, now: Optional[datetime] = None) -> str:
    """'today', '3 d', '5 wk', '7 mo', '2 yr' or 'never'."""
    dt = parse_iso(ts)
    if dt is None:
        return "never"
    d = ((now or utcnow()) - dt).days
    if d <= 0:
        return "today"
    if d < 21:
        return f"{d} d"
    if d < 90:
        return f"{d // 7} wk"
    if d < 730:
        return f"{d // 30} mo"
    return f"{d // 365} yr"


def age_days(ts: str, now: Optional[datetime] = None) -> Optional[int]:
    dt = parse_iso(ts)
    return None if dt is None else max(0, ((now or utcnow()) - dt).days)
