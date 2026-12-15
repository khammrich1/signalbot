"""Adaptive daily limit: lower it when Telegram flags the account (PEER_FLOOD), earn it back slowly.

* On PEER_FLOOD the number delivered that day (all kinds of messages together) is recorded and the
  daily limit drops to about half of it (never below 10).
* Each later day with sending and no PEER_FLOOD is a clean day. After 3 clean days in a row the limit
  grows about 20% per clean day, never above what the user set in Settings.
* The user can switch this off, or reset the limit to their own setting, at any time.

Telegram, not this app, decides the real limit; this only backs off when Telegram says "too much".
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from .storage import KIND_ANNOUNCEMENT, KIND_INVITE, Storage, iso, parse_iso, utcnow

MIN_CAP = 10
CLEAN_DAYS_NEEDED = 3
RAMP = 1.2
LOCK_MIN_HOURS, LOCK_MAX_HOURS, LOCK_DEFAULT_HOURS = 1, 72, 48


def lowered_cap(delivered: int, current_limit: int) -> int:
    """New limit after a flood: about half of what was delivered that day, minimum 10."""
    return max(1, min(int(current_limit), max(MIN_CAP, int(delivered) // 2)))


def raised_cap(current: int, ceiling: int) -> int:
    """One clean-day step up: about +20%, at least +1, never above the ceiling."""
    return min(int(ceiling), max(int(current) + 1, math.ceil(int(current) * RAMP)))


def lock_hours(storage: Storage) -> int:
    try:
        h = int(float(storage.get_setting("peer_flood_hours")))
    except ValueError:
        h = LOCK_DEFAULT_HOURS
    return max(LOCK_MIN_HOURS, min(LOCK_MAX_HOURS, h))


def _prefix(kind: str) -> str:
    return "announce" if kind == "announcement" else "invite"


def user_cap(storage: Storage, kind: str) -> int:
    return max(1, storage.get_int(f"{_prefix(kind)}_daily_cap"))


def ceiling(storage: Storage) -> int:
    return max(user_cap(storage, "announcement"), user_cap(storage, "invite"))


def enabled(storage: Storage) -> bool:
    return storage.get_bool("adaptive_enabled")


def adaptive_limit(storage: Storage) -> int:
    """Current automatic limit, or 0 if none is active."""
    return max(0, storage.get_int("adaptive_cap")) if enabled(storage) else 0


def effective_cap(storage: Storage, kind: str, now: Optional[datetime] = None) -> int:
    """The daily limit actually used: the user's number, or the lower automatic one."""
    update(storage, now)
    u = user_cap(storage, kind)
    a = adaptive_limit(storage)
    return min(u, a) if a > 0 else u


# ------------------------------------------------------------------ days
def local_day(dt: Optional[datetime] = None) -> date:
    return (dt or utcnow()).astimezone().date()


def _day_bounds(d: date) -> tuple[str, str]:
    start = datetime(d.year, d.month, d.day).astimezone(timezone.utc)
    n = d + timedelta(days=1)
    end = datetime(n.year, n.month, n.day).astimezone(timezone.utc)
    return iso(start), iso(end)


def sent_on(storage: Storage, d: date) -> int:
    a, b = _day_bounds(d)
    return storage._q("SELECT COUNT(*) n FROM deliveries WHERE status='sent' AND sent_at>=? AND sent_at<?",
                      (a, b))[0]["n"]


def _fmt_day(day: str) -> str:
    try:
        d = date.fromisoformat(day)
        return f"{d:%b} {d.day}"
    except ValueError:
        return day


# ------------------------------------------------------------------ flood
@dataclass
class FloodInfo:
    delivered: int
    old_limit: int
    new_limit: int          # 0 if the automatic limit is switched off
    hours: int
    message: str


@dataclass
class FloodContext:
    """What the sender knew when Telegram said PEER_FLOOD. Everything is optional."""
    broadcast_id: int = 0
    kind: str = ""
    run_delivered: Optional[int] = None          # sent in this run before the flood
    run_started: Optional[datetime] = None       # time of the first send in this run
    last_ok_name: str = ""
    last_ok_chat_id: Optional[int] = None
    failed_name: str = ""
    failed_chat_id: Optional[int] = None
    policy: object = None                        # the ThrottlePolicy in effect
    error: str = ""                              # raw Telegram error text


def _prefix(kind: str) -> str:
    return "invite" if kind == KIND_INVITE else "announce"


def record_flood(storage: Storage, now: Optional[datetime] = None, lock: bool = True,
                 ctx: Optional[FloodContext] = None) -> FloodInfo:
    """Call when Telegram answers PEER_FLOOD. Lowers the limit, starts the cooldown, logs every detail."""
    now = now or utcnow()
    ctx = ctx or FloodContext()
    delivered = storage.sent_today(None, now)
    day = local_day(now).isoformat()
    cur = min(ceiling(storage), adaptive_limit(storage) or ceiling(storage))
    on = enabled(storage)
    new = lowered_cap(delivered, cur) if on else 0
    hours = lock_hours(storage)
    day_start = storage.first_send_since(_day_bounds(local_day(now))[0])
    day_start_dt = parse_iso(day_start) if day_start else None
    pol = ctx.policy
    pre = _prefix(ctx.kind)
    row = {
        "at": iso(now), "day": day, "delivered": delivered, "new_cap": new,
        "local_at": now.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        "broadcast_id": ctx.broadcast_id, "kind": ctx.kind,
        "run_delivered": ctx.run_delivered,
        "run_started_at": iso(ctx.run_started) if ctx.run_started else "",
        "day_started_at": day_start,
        "run_elapsed_s": int((now - ctx.run_started).total_seconds()) if ctx.run_started else None,
        "day_elapsed_s": int((now - day_start_dt).total_seconds()) if day_start_dt else None,
        "last_ok_name": ctx.last_ok_name, "last_ok_chat_id": ctx.last_ok_chat_id,
        "failed_name": ctx.failed_name, "failed_chat_id": ctx.failed_chat_id,
        "pace_mode": storage.get_setting(f"{pre}_pacing_mode") if ctx.kind else "",
        "pace_count": storage.get_int(f"{pre}_daily_cap") if ctx.kind else None,
        "pace_window_hours": storage.get_int(f"{pre}_window_hours") if ctx.kind else None,
        "min_delay": getattr(pol, "min_delay", None), "max_delay": getattr(pol, "max_delay", None),
        "rest_every": getattr(pol, "rest_every", None),
        "rest_min": getattr(pol, "rest_min", None), "rest_max": getattr(pol, "rest_max", None),
        "effective_cap": cur, "error_text": ctx.error, "cooldown_hours": hours if lock else 0,
        "source": "app",
    }
    cols = ", ".join(row)
    with storage.tx() as c:
        c.execute(f"INSERT INTO flood_events({cols}) VALUES ({','.join('?' for _ in row)})", list(row.values()))
    storage.set_setting("adaptive_flood_day", day)
    storage.set_setting("adaptive_eval_day", day)
    storage.set_setting("adaptive_clean_streak", 0)
    if on:
        msg = (f"Telegram flagged the account after {delivered} today. "
               f"Daily limit lowered to {new} to protect it.")
        storage.set_setting("adaptive_cap", new)
        storage.set_setting("adaptive_reason", msg.replace("today", f"on {_fmt_day(day)}"))
    else:
        msg = (f"Telegram flagged the account after {delivered} today. "
               "The automatic limit is switched off, so your own daily limit stays.")
    if lock:
        storage.set_peer_flood_lockout(hours, now)
    return FloodInfo(delivered, cur, new, hours, msg)


# ------------------------------------------------------------------ the flag log
KIND_LABELS = {KIND_ANNOUNCEMENT: "Announcement", KIND_INVITE: "Permission request"}


def dur_text(seconds: Optional[int]) -> str:
    """'1 hr 52 min', '7 min', 'under a minute'; '' when unknown."""
    if seconds is None:
        return ""
    s = max(0, int(seconds))
    if s < 60:
        return "under a minute"
    h, m = divmod(s // 60, 60)
    return f"{h} hr {m} min" if h else f"{m} min"


def _secs(v) -> str:
    if v is None or v == "":
        return ""
    v = float(v)
    return str(int(v)) if v == int(v) else f"{v:.0f}"


def pace_text(r: dict) -> str:
    """One line describing the pacing in effect when it happened."""
    if not r.get("pace_mode") and r.get("min_delay") is None:
        return ""
    mode = "Automatic" if r.get("pace_mode") == "auto" else "Manual" if r.get("pace_mode") else ""
    bits = []
    if mode:
        bits.append(mode)
    if r.get("pace_mode") == "auto" and r.get("pace_count"):
        bits.append(f"{r['pace_count']}/day over {r.get('pace_window_hours')} hr")
    if r.get("min_delay") is not None:
        bits.append(f"gaps {_secs(r['min_delay'])}–{_secs(r['max_delay'])} s")
    if r.get("rest_every"):
        bits.append(f"break every {r['rest_every']} ({_secs(r['rest_min'])}–{_secs(r['rest_max'])} s)")
    return ", ".join(bits)


def flood_log(storage: Storage) -> list[dict]:
    """Every PEER_FLOOD ever recorded, newest first, as plain dicts."""
    rows = [dict(r) for r in storage._q("SELECT * FROM flood_events ORDER BY id DESC")]
    for r in rows:
        when = parse_iso(r["at"])
        r["when"] = when
        if not r.get("local_at") and when:
            r["local_at"] = when.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        r["type_label"] = KIND_LABELS.get(r.get("kind") or "", "")
    return rows


def _when_short(local_at: str) -> str:
    try:
        d = datetime.strptime(local_at, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return local_at
    return f"{d:%b} {d.day} {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"


def flood_summary(storage: Storage) -> str:
    """One line above the log, e.g. '3 flags so far. Last: Dec 14 7:12 AM after 40 messages (40 today, 1 hr 52 min in).'"""
    rows = flood_log(storage)
    if not rows:
        return "No Telegram flags so far."
    r = rows[0]
    n = len(rows)
    head = f"{n} flag{'s' if n != 1 else ''} so far. Last: {_when_short(r['local_at'])}"
    sent = r["run_delivered"] if r.get("run_delivered") is not None else r["delivered"]
    bits = [f"{r['delivered']} today"]
    d = dur_text(r.get("run_elapsed_s") if r.get("run_elapsed_s") is not None else r.get("day_elapsed_s"))
    if d:
        bits.append(f"{d} in")
    return f"{head} after {sent} message{'s' if sent != 1 else ''} ({', '.join(bits)})."


CSV_HEADERS = [
    "Date and time (local)", "Type", "Broadcast id", "Delivered in this run", "Delivered that day",
    "Time since first send of the run", "Time since first send of the day", "Seconds since run start",
    "Seconds since day start", "Last message delivered to", "Last delivered chat id", "Failed on",
    "Failed chat id", "Pacing mode", "Messages per day (setting)", "Send over (hours)", "Shortest wait (s)",
    "Longest wait (s)", "Break every (messages)", "Break shortest (s)", "Break longest (s)",
    "Daily cap before flag", "New daily cap", "Cooldown (hours)", "Telegram error text", "Source",
]


def export_flood_csv(storage: Storage, path: str) -> int:
    """Write the whole flag log (oldest first) to a CSV that opens in Excel. Returns the row count."""
    rows = list(reversed(flood_log(storage)))
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADERS)
        for r in rows:
            def v(k):
                x = r.get(k)
                return "" if x is None else x
            w.writerow([
                r["local_at"], r["type_label"], v("broadcast_id") or "", v("run_delivered"), r["delivered"],
                dur_text(r.get("run_elapsed_s")), dur_text(r.get("day_elapsed_s")), v("run_elapsed_s"),
                v("day_elapsed_s"), v("last_ok_name"), v("last_ok_chat_id"), v("failed_name"),
                v("failed_chat_id"), v("pace_mode"), v("pace_count"), v("pace_window_hours"),
                _secs(r.get("min_delay")), _secs(r.get("max_delay")), v("rest_every"), _secs(r.get("rest_min")),
                _secs(r.get("rest_max")), v("effective_cap"), r["new_cap"], v("cooldown_hours"),
                v("error_text"), "reconstructed from History" if r.get("source") == "history" else "recorded by the app",
            ])
    return len(rows)


def last_flood(storage: Storage) -> Optional[dict]:
    rows = storage._q("SELECT * FROM flood_events ORDER BY id DESC LIMIT 1")
    return dict(rows[0]) if rows else None


# ------------------------------------------------------------------ ramp-up
def update(storage: Storage, now: Optional[datetime] = None) -> None:
    """Count finished days since the last flood and raise the limit after clean ones. Idempotent."""
    cap = storage.get_int("adaptive_cap")
    if cap <= 0 or not enabled(storage):
        return
    today = local_day(now)
    start = storage.get_setting("adaptive_eval_day") or storage.get_setting("adaptive_flood_day")
    if not start:
        return
    try:
        d = date.fromisoformat(start) + timedelta(days=1)
    except ValueError:
        return
    if d >= today:
        return
    d = max(d, today - timedelta(days=60))
    streak = storage.get_int("adaptive_clean_streak")
    top = ceiling(storage)
    reason = storage.get_setting("adaptive_reason")
    while d < today:
        flooded = bool(storage._q("SELECT 1 FROM flood_events WHERE day=? LIMIT 1", (d.isoformat(),)))
        if flooded:
            streak = 0
        elif sent_on(storage, d) > 0:
            streak += 1
            if streak >= CLEAN_DAYS_NEEDED:
                cap = raised_cap(cap, top)
                if cap >= top:
                    cap = 0
                    reason = f"{streak} clean days in a row. Back to your own daily limit of {top}."
                    break
                reason = (f"{streak} clean days in a row. Daily limit raised to {cap} "
                          f"(slowly back up to your {top}).")
        d += timedelta(days=1)
    storage.set_setting("adaptive_cap", cap)
    storage.set_setting("adaptive_clean_streak", streak)
    storage.set_setting("adaptive_eval_day", (today - timedelta(days=1)).isoformat())
    storage.set_setting("adaptive_reason", reason if cap > 0 else reason)


def reset(storage: Storage) -> None:
    """User override: go back to the number typed in Settings."""
    for k, v in (("adaptive_cap", 0), ("adaptive_clean_streak", 0), ("adaptive_reason", "")):
        storage.set_setting(k, v)


SECTION_NAMES = {"announcement": "Announcements", "invite": "Permission requests"}


def status_text(storage: Storage, kind: str = "announcement", user: Optional[int] = None,
                on: Optional[bool] = None) -> str:
    """Plain-words line for Settings: the limit in force now, and why.

    user and on let the Settings screen pass the values currently typed/ticked (not saved yet).
    """
    user = user_cap(storage, kind) if user is None else max(1, int(user))
    on = enabled(storage) if on is None else bool(on)
    a = adaptive_limit(storage)
    if not on:
        return f"Automatic lowering is off. Your daily limit is {user}."
    if a > 0:
        streak = storage.get_int("adaptive_clean_streak")
        why = storage.get_setting("adaptive_reason")
        need = ""
        if streak < CLEAN_DAYS_NEEDED:
            need = f" {CLEAN_DAYS_NEEDED - streak} more clean day(s) of sending before it starts to rise."
        return f"Limit in force now: {min(user, a)} a day (you set {user}). {why}{need}"
    last = last_flood(storage)
    if last:
        return (f"Limit in force now: {user} a day (your setting). "
                f"{storage.get_setting('adaptive_reason') or 'Telegram last flagged the account on ' + _fmt_day(last['day']) + '.'}")
    return f"Limit in force now: {user} a day (your setting). Telegram has not flagged the account."


def status_lines(storage: Storage, caps: Optional[dict] = None, on: Optional[bool] = None) -> str:
    """One line per section (Announcements, Permission requests), labelled, for the Settings screen.
    caps maps 'announce'/'invite' to the Messages-per-day value currently in the box."""
    lines = []
    for prefix, kind in (("announce", "announcement"), ("invite", KIND_INVITE)):
        u = None if not caps or prefix not in caps else caps[prefix]
        lines.append(f"<b>{SECTION_NAMES[kind]}:</b> {status_text(storage, kind, u, on)}")
    return "<br>".join(lines)


# ------------------------------------------------------------------ one-time seeding from old history
def seed_from_history(storage: Storage, now: Optional[datetime] = None, max_age_days: int = 14) -> bool:
    """Older versions kept no flood count. If a PEER_FLOOD stop is in History from the last two weeks,
    use the messages delivered that day to set a starting limit. Returns True if it seeded."""
    if storage._q("SELECT 1 FROM flood_events LIMIT 1"):
        return False
    if storage.get_bool("adaptive_user_cleared"):
        return False          # the user pressed "Use my own daily limit again": never re-apply a seeded limit
    rows = storage._q("""SELECT finished_at, created_at FROM broadcasts
                         WHERE status='stopped' AND status_detail LIKE '%PEER_FLOOD%'
                         ORDER BY id DESC LIMIT 1""")
    if not rows or not enabled(storage):
        return False
    when = parse_iso(rows[0]["finished_at"]) or parse_iso(rows[0]["created_at"])
    if not when:
        return False
    now = now or utcnow()
    d = local_day(when)
    if (local_day(now) - d).days > max_age_days:
        return False
    delivered = sent_on(storage, d)
    new = lowered_cap(delivered, ceiling(storage))
    with storage.tx() as c:
        c.execute("INSERT INTO flood_events(at, day, delivered, new_cap, source, local_at, error_text) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (iso(when), d.isoformat(), delivered, new, "history",
                   when.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                   "PEER_FLOOD (found in History from an older version; no further details were saved)"))
    storage.set_setting("adaptive_flood_day", d.isoformat())
    storage.set_setting("adaptive_eval_day", d.isoformat())
    storage.set_setting("adaptive_clean_streak", 0)
    storage.set_setting("adaptive_cap", new)
    storage.set_setting("adaptive_reason",
                        f"Telegram flagged the account after {delivered} on {_fmt_day(d.isoformat())}. "
                        f"Daily limit lowered to {new} to protect it.")
    return True
