"""SQLite persistence: contacts + consent ledger, groups, broadcasts, deliveries, settings.

All timestamps are stored as UTC ISO-8601 strings.
Thread-safe: one connection guarded by an RLock (GUI thread + asyncio worker thread).
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

log = logging.getLogger("tgb.storage")

STATUS_NONE = "none"            # known chat, no consent -> cannot receive announcements
STATUS_SUBSCRIBED = "subscribed"
STATUS_OPTED_OUT = "opted_out"

KIND_ANNOUNCEMENT = "announcement"
KIND_INVITE = "invite"           # one-time "may I keep you on my list?" request

# broadcast statuses
B_RUNNING = "running"
B_PAUSED = "paused"
B_WAITING_CAP = "waiting_daily_cap"   # resumes automatically tomorrow
B_CANCELLED = "cancelled"
B_COMPLETED = "completed"
B_STOPPED = "stopped"                 # stopped by Telegram restriction (PEER_FLOOD etc.)
RESUMABLE = (B_PAUSED, B_WAITING_CAP, B_RUNNING)

DEFAULT_SETTINGS = {
    # Pacing. "auto" (default): you type messages per day + hours; the app works out the delays and breaks.
    # "manual": the delay / break fields below are used as typed.
    "announce_pacing_mode": "auto",
    "invite_pacing_mode": "auto",
    "announce_window_hours": "8",
    "invite_window_hours": "8",
    # Messages per day (the daily limit). Telegram flags cold chats fast, so start small.
    "announce_daily_cap": "40",
    "invite_daily_cap": "20",
    # Manual (advanced) pacing
    "announce_min_delay": "90",
    "announce_max_delay": "180",
    "announce_rest_every": "15",
    "announce_rest_min": "600",
    "announce_rest_max": "1200",
    # Optional extra: only allow announcements to people who said YES (off by default)
    "require_subscribed": "0",
    # Permission invites (to not-yet-subscribed chats): spread over days
    "invite_min_delay": "120",
    "invite_max_delay": "240",
    "invite_rest_every": "10",
    "invite_rest_min": "900",
    "invite_rest_max": "1800",
    # FloodWait: wait automatically if Telegram asks for <= this many seconds, else pause
    "max_auto_floodwait": "900",
    "dedupe_days": "7",
    "append_footer": "1",
    "footer_text": "Reply STOP to unsubscribe.",
    "confirm_optout_reply": "1",
    "optout_confirm_text": "You're unsubscribed and won't get announcements from me anymore.",
    "subscribe_confirm_reply": "1",
    "subscribe_confirm_text": "Thanks! You're on the list.",
    "invite_template": (
        "Hi {first_name}, I'm moving my updates and sales off Telegram channels. "
        "Want to stay on my announcement list? Reply YES to stay on, or STOP and "
        "I won't message you about it again."
    ),
    "peer_flood_until": "",
    "peer_flood_hours": "48",            # how long sending stays paused after PEER_FLOOD (1-72)
    # Adaptive daily limit after PEER_FLOOD (see adaptive.py)
    "adaptive_enabled": "1",
    "adaptive_user_cleared": "0",
    "adaptive_cap": "0",                 # 0 = none active
    "adaptive_reason": "",
    "adaptive_clean_streak": "0",
    "adaptive_eval_day": "",
    "adaptive_flood_day": "",
    "settings_version": "0",
    "last_backup_at": "",
    "api_id": "",
    "phone": "",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER UNIQUE,
    first_name TEXT DEFAULT '',
    last_name TEXT DEFAULT '',
    username TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    email TEXT DEFAULT '',
    other_contact TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'none',
    consent_source TEXT DEFAULT '',
    consent_method TEXT DEFAULT '',
    consent_at TEXT DEFAULT '',
    opted_out_at TEXT DEFAULT '',
    opt_out_reason TEXT DEFAULT '',
    invited_at TEXT DEFAULT '',
    in_telegram INTEGER NOT NULL DEFAULT 0,     -- 1 = has an open 1:1 chat (dialog) with this account
    last_in_at TEXT DEFAULT '',                 -- last message FROM them
    last_out_at TEXT DEFAULT '',                -- last message from us TO them
    last_msg_at TEXT DEFAULT '',                -- last message either way
    last_msg_id INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_contacts_status ON contacts(status);
CREATE INDEX IF NOT EXISTS ix_contacts_username ON contacts(username);
CREATE TABLE IF NOT EXISTS consent_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    source TEXT DEFAULT '',
    method TEXT DEFAULT '',
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, contact_id)
);
CREATE TABLE IF NOT EXISTS broadcasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'announcement',
    text TEXT NOT NULL DEFAULT '',
    attachment_path TEXT DEFAULT '',
    attachment_kind TEXT DEFAULT '',
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    confirmed_at TEXT DEFAULT '',
    status_detail TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS flood_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    day TEXT NOT NULL,                 -- local date, YYYY-MM-DD
    delivered INTEGER NOT NULL DEFAULT 0,   -- messages delivered that day before Telegram flagged the account
    new_cap INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS deliveries (
    broadcast_id INTEGER NOT NULL REFERENCES broadcasts(id) ON DELETE CASCADE,
    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT DEFAULT '',
    tg_message_id INTEGER,
    sent_at TEXT DEFAULT '',
    PRIMARY KEY (broadcast_id, contact_id)
);
CREATE INDEX IF NOT EXISTS ix_deliveries_sent ON deliveries(status, sent_at);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def local_midnight_utc(now: Optional[datetime] = None) -> datetime:
    """Start of the user's local day, expressed in UTC (daily caps reset at local midnight)."""
    now = now or utcnow()
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def normalize_username(u: str) -> str:
    u = (u or "").strip()
    if u.startswith("https://t.me/"):
        u = u[len("https://t.me/"):]
    return u.lstrip("@").strip().lower()


def normalize_phone(p: str) -> str:
    p = (p or "").strip()
    digits = "".join(ch for ch in p if ch.isdigit())
    return ("+" + digits) if digits else ""


def content_hash(kind: str, text: str, attachment_path: str = "") -> str:
    h = hashlib.sha256()
    h.update(kind.encode())
    h.update(b"\0")
    h.update((text or "").strip().encode("utf-8"))
    if attachment_path:
        p = Path(attachment_path)
        h.update(b"\0")
        try:
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
        except OSError:
            h.update(p.name.encode())
    return h.hexdigest()


@dataclass
class Contact:
    id: int
    tg_id: Optional[int]
    first_name: str
    last_name: str
    username: str
    phone: str
    email: str
    other_contact: str
    notes: str
    status: str
    consent_source: str
    consent_method: str
    consent_at: str
    opted_out_at: str
    opt_out_reason: str
    invited_at: str
    in_telegram: int
    last_in_at: str
    last_out_at: str
    last_msg_at: str
    last_msg_id: int
    created_at: str
    updated_at: str
    reply_checked: int = 0      # v1.1.5: 1 = we confirmed whether they ever wrote to us
    access_hash: Optional[int] = None   # v1.1.6: Telegram access_hash, so people can be reached after a restart

    @property
    def display_name(self) -> str:
        name = f"{self.first_name} {self.last_name}".strip()
        if not name:
            name = ("@" + self.username) if self.username else (self.phone or f"Contact #{self.id}")
        return name

    @property
    def handle(self) -> str:
        if self.username:
            return "@" + self.username
        return self.phone or (str(self.tg_id) if self.tg_id else "")


class Storage:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys=ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    FLOOD_EXTRA_COLUMNS = [
        ("local_at", "TEXT DEFAULT ''"), ("broadcast_id", "INTEGER DEFAULT 0"), ("kind", "TEXT DEFAULT ''"),
        ("run_delivered", "INTEGER"), ("run_started_at", "TEXT DEFAULT ''"), ("day_started_at", "TEXT DEFAULT ''"),
        ("run_elapsed_s", "INTEGER"), ("day_elapsed_s", "INTEGER"),
        ("last_ok_name", "TEXT DEFAULT ''"), ("last_ok_chat_id", "INTEGER"),
        ("failed_name", "TEXT DEFAULT ''"), ("failed_chat_id", "INTEGER"),
        ("pace_mode", "TEXT DEFAULT ''"), ("pace_count", "INTEGER"), ("pace_window_hours", "INTEGER"),
        ("min_delay", "REAL"), ("max_delay", "REAL"), ("rest_every", "INTEGER"),
        ("rest_min", "REAL"), ("rest_max", "REAL"),
        ("effective_cap", "INTEGER"), ("error_text", "TEXT DEFAULT ''"), ("cooldown_hours", "INTEGER"),
        ("source", "TEXT DEFAULT 'app'"),
    ]

    def _ensure_flood_columns(self) -> None:
        have = {r[1] for r in self._conn.execute("PRAGMA table_info(flood_events)")}
        for col, ddl in self.FLOOD_EXTRA_COLUMNS:
            if col not in have:
                self._conn.execute(f"ALTER TABLE flood_events ADD COLUMN {col} {ddl}")

    def first_send_since(self, since_iso: str) -> str:
        r = self._q("SELECT MIN(sent_at) m FROM deliveries WHERE status='sent' AND sent_at>=?", (since_iso,))
        return (r[0]["m"] or "") if r else ""

    def _clamp_window_settings(self) -> None:
        """v1.1.4: keep the stored 'send over (hours)' values inside the allowed range (1 to 24)."""
        from . import pacing
        for key in ("announce_window_hours", "invite_window_hours"):
            raw = self.get_setting(key)
            fixed = pacing.clamp_window(raw)
            if str(raw) != str(fixed):
                self.set_setting(key, fixed)

    def _ensure_reply_checked(self) -> None:
        """v1.1.5: remember whether we ever confirmed if a person has written to us (Hot/Cold)."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(contacts)")}
        if "reply_checked" not in cols:
            self._conn.execute("ALTER TABLE contacts ADD COLUMN reply_checked INTEGER NOT NULL DEFAULT 0")
            # someone who wrote to us is confirmed Hot; an empty chat (no message either way) is confirmed Cold.
            # Everyone else whose last message is ours stays unconfirmed until the next refresh checks it.
            self._conn.execute("""UPDATE contacts SET reply_checked=1
                                  WHERE COALESCE(last_in_at,'')<>''
                                     OR (COALESCE(last_out_at,'')='' AND COALESCE(last_msg_at,'')='')""")
            self._conn.commit()

    def mark_reply_checked(self, contact_id: int) -> None:
        with self.tx() as c:
            c.execute("UPDATE contacts SET reply_checked=1 WHERE id=? AND reply_checked=0", (contact_id,))

    def _ensure_access_hash(self) -> None:
        """v1.1.6: remember each person's Telegram access_hash so a send never depends on Telethon's
        in-memory entity cache (StringSession does not keep it between app starts)."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(contacts)")}
        if "access_hash" not in cols:
            self._conn.execute("ALTER TABLE contacts ADD COLUMN access_hash INTEGER")
            self._conn.commit()

    def set_access_hash(self, contact_id: int, access_hash) -> None:
        if access_hash is None:
            return
        with self.tx() as c:
            c.execute("UPDATE contacts SET access_hash=? WHERE id=?", (int(access_hash), contact_id))

    def get_access_hash(self, contact_id: int):
        rows = self._q("SELECT access_hash FROM contacts WHERE id=?", (contact_id,))
        return rows[0]["access_hash"] if rows else None

    def requeue_unreachable(self, bid: int) -> int:
        """Put people who failed with 'Can't reach this person (ValueError)' back to pending.
        Delivered people are never touched. Returns how many were requeued."""
        with self.tx() as c:
            return c.execute("""UPDATE deliveries SET status='pending', error=''
                                WHERE broadcast_id=? AND status='failed' AND error LIKE '%(ValueError)%'""",
                             (bid,)).rowcount

    def count_unreachable(self, bid: int) -> int:
        return self._q("""SELECT COUNT(*) n FROM deliveries WHERE broadcast_id=? AND status='failed'
                          AND error LIKE '%(ValueError)%'""", (bid,))[0]["n"]

    def _migrate(self) -> None:
        """Add columns introduced after v1.0 to existing databases."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(contacts)")}
        for col, ddl in [("last_in_at", "TEXT DEFAULT ''"), ("last_out_at", "TEXT DEFAULT ''"),
                         ("last_msg_at", "TEXT DEFAULT ''"), ("last_msg_id", "INTEGER DEFAULT 0")]:
            if col not in cols:
                self._conn.execute(f"ALTER TABLE contacts ADD COLUMN {col} {ddl}")
        bcols = {r[1] for r in self._conn.execute("PRAGMA table_info(broadcasts)")}
        if "confirmed_at" not in bcols:
            self._conn.execute("ALTER TABLE broadcasts ADD COLUMN confirmed_at TEXT DEFAULT ''")
            # broadcasts created by v1.0 were confirmed in its preview dialog
            self._conn.execute("UPDATE broadcasts SET confirmed_at=created_at")
        self._ensure_flood_columns()
        self._ensure_reply_checked()
        self._ensure_access_hash()
        self._migrate_settings()
        self._clamp_window_settings()

    SETTINGS_VERSION = 3

    def _migrate_settings(self) -> None:
        """v1.1.3: automatic pacing becomes the default; old default limits (250 / 30 a day) were far
        too high for an account Telegram keeps flagging, so they become the new defaults (40 / 20).
        Limits the user chose themselves are kept. Manual delay fields are kept as they were."""
        row = self._conn.execute("SELECT value FROM settings WHERE key='settings_version'").fetchone()
        if row and int(float(row[0] or 0)) >= self.SETTINGS_VERSION:
            return
        for key, old, new in (("announce_daily_cap", "250", "40"), ("invite_daily_cap", "30", "20")):
            self._conn.execute("UPDATE settings SET value=? WHERE key=? AND value=?", (new, key, old))
        self._conn.execute("INSERT INTO settings(key,value) VALUES('settings_version',?) "
                           "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(self.SETTINGS_VERSION),))
        self._conn.commit()
        try:   # a PEER_FLOOD stop from the last two weeks seeds the adaptive limit
            from . import adaptive
            adaptive.seed_from_history(self)
        except Exception:   # never block start-up
            import logging
            logging.getLogger("tgb.storage").exception("could not seed adaptive limit from history")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def _q(self, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(args)).fetchall()

    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str) -> str:
        rows = self._q("SELECT value FROM settings WHERE key=?", (key,))
        if rows:
            return rows[0]["value"]
        return DEFAULT_SETTINGS.get(key, "")

    def get_int(self, key: str) -> int:
        try:
            return int(float(self.get_setting(key)))
        except ValueError:
            return int(float(DEFAULT_SETTINGS.get(key, "0") or 0))

    def get_bool(self, key: str) -> bool:
        return self.get_setting(key) in ("1", "true", "True", "yes")

    def set_setting(self, key: str, value) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, str(value)))

    # ------------------------------------------------------------------ contacts
    def _row_to_contact(self, r: sqlite3.Row) -> Contact:
        d = {k: r[k] for k in r.keys()}
        for k in ("last_in_at", "last_out_at", "last_msg_at"):
            d[k] = d.get(k) or ""
        d["last_msg_id"] = d.get("last_msg_id") or 0
        d["reply_checked"] = int(d.get("reply_checked") or 0)
        d["access_hash"] = d.get("access_hash")
        return Contact(**d)

    def get_contact(self, contact_id: int) -> Optional[Contact]:
        rows = self._q("SELECT * FROM contacts WHERE id=?", (contact_id,))
        return self._row_to_contact(rows[0]) if rows else None

    def find_contact(self, tg_id: Optional[int] = None, username: str = "", phone: str = "") -> Optional[Contact]:
        if tg_id:
            rows = self._q("SELECT * FROM contacts WHERE tg_id=?", (int(tg_id),))
            if rows:
                return self._row_to_contact(rows[0])
        u = normalize_username(username)
        if u:
            rows = self._q("SELECT * FROM contacts WHERE username=?", (u,))
            if rows:
                return self._row_to_contact(rows[0])
        p = normalize_phone(phone)
        if p:
            rows = self._q("SELECT * FROM contacts WHERE phone=?", (p,))
            if rows:
                return self._row_to_contact(rows[0])
        return None

    def upsert_telegram_contact(self, tg_id: int, first_name: str = "", last_name: str = "",
                                username: str = "", phone: str = "") -> int:
        """Called when syncing dialogs (an open 1:1 chat exists). Never changes consent status."""
        now = iso(utcnow())
        existing = self.find_contact(tg_id=tg_id, username=username, phone=phone)
        u, p = normalize_username(username), normalize_phone(phone)
        with self.tx() as c:
            if existing:
                c.execute(
                    """UPDATE contacts SET tg_id=?, first_name=?, last_name=?,
                       username=CASE WHEN ?<>'' THEN ? ELSE username END,
                       phone=CASE WHEN ?<>'' THEN ? ELSE phone END,
                       in_telegram=1, updated_at=? WHERE id=?""",
                    (tg_id, first_name or "", last_name or "", u, u, p, p, now, existing.id))
                return existing.id
            cur = c.execute(
                """INSERT INTO contacts(tg_id, first_name, last_name, username, phone, in_telegram,
                   created_at, updated_at) VALUES (?,?,?,?,?,1,?,?)""",
                (tg_id, first_name or "", last_name or "", u, p, now, now))
            return cur.lastrowid

    def set_activity(self, contact_id: int, last_in: Optional[datetime] = None, last_out: Optional[datetime] = None,
                     last_msg: Optional[datetime] = None, last_msg_id: Optional[int] = None) -> None:
        """Record chat activity times. Only moves times forward (never back)."""
        c = self.get_contact(contact_id)
        if c is None:
            return
        upd = {}
        for col, val in (("last_in_at", last_in), ("last_out_at", last_out), ("last_msg_at", last_msg)):
            if val is None:
                continue
            cur = parse_iso(getattr(c, col))
            if cur is None or val > cur:
                upd[col] = iso(val)
        # last message either way is at least as new as in/out
        newest = max([parse_iso(upd.get(k) or getattr(c, k)) for k in ("last_in_at", "last_out_at", "last_msg_at")
                      if parse_iso(upd.get(k) or getattr(c, k))], default=None)
        if newest and iso(newest) != c.last_msg_at:
            upd["last_msg_at"] = iso(newest)
        if last_msg_id is not None:
            upd["last_msg_id"] = int(last_msg_id)
        if last_in is not None:
            upd["reply_checked"] = 1      # they wrote to us: confirmed Hot
        if not upd:
            return
        with self.tx() as conn:
            conn.execute(f"UPDATE contacts SET {', '.join(k + '=?' for k in upd)} WHERE id=?",
                         [*upd.values(), contact_id])

    def mark_open_dialogs(self, seen_tg_ids: Iterable[int]) -> int:
        """After a full dialog sync: chats that no longer exist are no longer 'open'. Returns count closed."""
        seen = {int(x) for x in seen_tg_ids}
        rows = self._q("SELECT id, tg_id FROM contacts WHERE in_telegram=1 AND tg_id IS NOT NULL")
        gone = [r["id"] for r in rows if r["tg_id"] not in seen]
        if gone:
            with self.tx() as c:
                c.executemany("UPDATE contacts SET in_telegram=0 WHERE id=?", [(i,) for i in gone])
        return len(gone)

    def open_chats(self, include_opted_out: bool = False) -> list[Contact]:
        """Everyone with an open 1:1 chat with this account (the default recipient list)."""
        sql = "SELECT * FROM contacts WHERE in_telegram=1 AND tg_id IS NOT NULL"
        if not include_opted_out:
            sql += " AND status<>'opted_out'"
        sql += " ORDER BY lower(first_name||' '||last_name), username"
        return [self._row_to_contact(r) for r in self._q(sql)]

    def add_manual_contact(self, first_name="", last_name="", username="", phone="", email="",
                           other_contact="", notes="", tg_id: Optional[int] = None) -> int:
        now = iso(utcnow())
        with self.tx() as c:
            cur = c.execute(
                """INSERT INTO contacts(tg_id, first_name, last_name, username, phone, email, other_contact,
                   notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (tg_id, first_name, last_name, normalize_username(username), normalize_phone(phone),
                 email.strip(), other_contact.strip(), notes, now, now))
            return cur.lastrowid

    def update_contact_details(self, contact_id: int, **fields) -> None:
        allowed = {"first_name", "last_name", "username", "phone", "email", "other_contact", "notes"}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(f"field {k} not editable")
            if k == "username":
                v = normalize_username(v)
            if k == "phone":
                v = normalize_phone(v)
            sets.append(f"{k}=?")
            vals.append(v or "")
        if not sets:
            return
        sets.append("updated_at=?")
        vals += [iso(utcnow()), contact_id]
        with self.tx() as c:
            c.execute(f"UPDATE contacts SET {', '.join(sets)} WHERE id=?", vals)

    def list_contacts(self, status: Optional[str] = None, search: str = "") -> list[Contact]:
        sql, args = "SELECT * FROM contacts WHERE 1=1", []
        if status:
            sql += " AND status=?"
            args.append(status)
        if search:
            s = f"%{search.strip().lower().lstrip('@')}%"
            sql += (" AND (lower(first_name||' '||last_name) LIKE ? OR username LIKE ? OR phone LIKE ?"
                    " OR lower(email) LIKE ?)")
            args += [s, s, s, s]
        sql += " ORDER BY lower(first_name||' '||last_name), username"
        return [self._row_to_contact(r) for r in self._q(sql, args)]

    def counts(self) -> dict:
        rows = self._q("SELECT status, COUNT(*) n FROM contacts GROUP BY status")
        out = {STATUS_NONE: 0, STATUS_SUBSCRIBED: 0, STATUS_OPTED_OUT: 0}
        for r in rows:
            out[r["status"]] = r["n"]
        out["open"] = self._q("SELECT COUNT(*) n FROM contacts WHERE in_telegram=1 AND tg_id IS NOT NULL "
                              "AND status<>'opted_out'")[0]["n"]
        return out

    def _log_consent(self, c, contact_id: int, action: str, source: str, method: str, at: str) -> None:
        c.execute("INSERT INTO consent_log(contact_id, action, source, method, at) VALUES (?,?,?,?,?)",
                  (contact_id, action, source, method, at))

    def mark_subscribed(self, contact_id: int, source: str, method: str = "manual",
                        at: Optional[datetime] = None) -> None:
        """Record consent. A source note is mandatory: existing chats are NOT consent."""
        source = (source or "").strip()
        if not source:
            raise ValueError("A consent source note is required (e.g. 'Said yes in chat on 11/20').")
        when = iso(at or utcnow())
        with self.tx() as c:
            c.execute("""UPDATE contacts SET status='subscribed', consent_source=?, consent_method=?,
                         consent_at=?, opted_out_at='', opt_out_reason='', updated_at=? WHERE id=?""",
                      (source, method, when, when, contact_id))
            self._log_consent(c, contact_id, "subscribe", source, method, when)
        log.info("contact %s subscribed (method=%s)", contact_id, method)

    def mark_opted_out(self, contact_id: int, reason: str = "", method: str = "manual",
                       at: Optional[datetime] = None) -> None:
        when = iso(at or utcnow())
        with self.tx() as c:
            c.execute("""UPDATE contacts SET status='opted_out', opted_out_at=?, opt_out_reason=?,
                         updated_at=? WHERE id=?""", (when, reason, when, contact_id))
            self._log_consent(c, contact_id, "opt_out", reason, method, when)
            # Anything still queued for this person is skipped immediately.
            c.execute("""UPDATE deliveries SET status='skipped', error='opted out'
                         WHERE contact_id=? AND status='pending'""", (contact_id,))
        log.info("contact %s opted out (method=%s)", contact_id, method)

    def clear_consent(self, contact_id: int, note: str = "consent removed") -> None:
        when = iso(utcnow())
        with self.tx() as c:
            c.execute("""UPDATE contacts SET status='none', consent_source='', consent_method='',
                         consent_at='', updated_at=? WHERE id=?""", (when, contact_id))
            self._log_consent(c, contact_id, "clear", note, "manual", when)

    def mark_invited(self, contact_id: int, at: Optional[datetime] = None) -> None:
        when = iso(at or utcnow())
        with self.tx() as c:
            c.execute("UPDATE contacts SET invited_at=?, updated_at=? WHERE id=?", (when, when, contact_id))
            self._log_consent(c, contact_id, "invited", "permission request sent", "app", when)

    def consent_history(self, contact_id: int) -> list[dict]:
        return [dict(r) for r in self._q(
            "SELECT action, source, method, at FROM consent_log WHERE contact_id=? ORDER BY id", (contact_id,))]

    def invite_candidates(self) -> list[Contact]:
        """Open chats that have never been asked and have not opted out or subscribed."""
        rows = self._q("""SELECT * FROM contacts WHERE status='none' AND invited_at='' AND tg_id IS NOT NULL
                          AND in_telegram=1
                          ORDER BY lower(first_name||' '||last_name)""")
        return [self._row_to_contact(r) for r in rows]

    # ------------------------------------------------------------------ groups
    def create_group(self, name: str, contact_ids: Iterable[int]) -> int:
        name = (name or "").strip()
        if not name:
            raise ValueError("Group name is required")
        with self.tx() as c:
            row = c.execute("SELECT id FROM groups WHERE name=?", (name,)).fetchone()
            if row:
                gid = row["id"]
                c.execute("DELETE FROM group_members WHERE group_id=?", (gid,))
            else:
                gid = c.execute("INSERT INTO groups(name, created_at) VALUES (?,?)",
                                (name, iso(utcnow()))).lastrowid
            c.executemany("INSERT OR IGNORE INTO group_members(group_id, contact_id) VALUES (?,?)",
                          [(gid, int(cid)) for cid in contact_ids])
            return gid

    def list_groups(self) -> list[dict]:
        return [dict(r) for r in self._q(
            """SELECT g.id, g.name, COUNT(m.contact_id) AS size FROM groups g
               LEFT JOIN group_members m ON m.group_id=g.id GROUP BY g.id ORDER BY lower(g.name)""")]

    def group_member_ids(self, group_id: int) -> list[int]:
        return [r["contact_id"] for r in self._q("SELECT contact_id FROM group_members WHERE group_id=?", (group_id,))]

    def delete_group(self, group_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM groups WHERE id=?", (group_id,))

    # ------------------------------------------------------------------ broadcasts
    def check_recipients(self, kind: str, text: str, contact_ids: Iterable[int], attachment_path: str = "",
                         dedupe_days: Optional[int] = None) -> tuple[list[int], list[tuple[int, str]], str]:
        """Dry run: who would be queued and who skipped (and why). No writes."""
        if kind not in (KIND_ANNOUNCEMENT, KIND_INVITE):
            raise ValueError("bad kind")
        if not (text or "").strip() and not attachment_path:
            raise ValueError("Message is empty")
        if dedupe_days is None:
            dedupe_days = self.get_int("dedupe_days")
        chash = content_hash(kind, text, attachment_path)
        since = iso(utcnow() - timedelta(days=dedupe_days))
        require_sub = self.get_bool("require_subscribed")
        # unique, order-preserving
        seen, ids = set(), []
        for cid in contact_ids:
            cid = int(cid)
            if cid not in seen:
                seen.add(cid)
                ids.append(cid)
        queued, skipped = [], []
        recent = {r["contact_id"] for r in self._q(
            """SELECT d.contact_id FROM deliveries d JOIN broadcasts b ON b.id=d.broadcast_id
               WHERE b.content_hash=? AND d.status='sent' AND d.sent_at>=?""", (chash, since))}
        for cid in ids:
            ct = self.get_contact(cid)
            if ct is None:
                skipped.append((cid, "contact not found"))
            elif ct.status == STATUS_OPTED_OUT:
                skipped.append((cid, "opted out"))
            elif not (ct.in_telegram and ct.tg_id):
                skipped.append((cid, "no open chat with you"))
            elif kind == KIND_ANNOUNCEMENT and require_sub and ct.status != STATUS_SUBSCRIBED:
                skipped.append((cid, "hasn't said YES (Settings: 'only people who said YES' is on)"))
            elif kind == KIND_INVITE and ct.status == STATUS_SUBSCRIBED:
                skipped.append((cid, "already subscribed"))
            elif kind == KIND_INVITE and ct.invited_at:
                skipped.append((cid, "already asked once"))
            elif cid in recent:
                skipped.append((cid, f"duplicate: same message sent within {dedupe_days} days"))
            else:
                queued.append(cid)
        return queued, skipped, chash

    def create_broadcast(self, kind: str, text: str, contact_ids: Iterable[int],
                         attachment_path: str = "", attachment_kind: str = "",
                         dedupe_days: Optional[int] = None, *,
                         confirmed: bool = False) -> tuple[int, int, list[tuple[int, str]]]:
        """Create a broadcast and its delivery queue.

        `confirmed` must be True: it is set only after the user saw the preview and
        clicked Send. Returns (broadcast_id, queued_count, skipped[(contact_id, reason)]).
        Eligibility is enforced here, not only in the GUI.
        """
        if not confirmed:
            raise PermissionError("A broadcast can only be created after the preview was confirmed.")
        queued, skipped, chash = self.check_recipients(kind, text, contact_ids, attachment_path, dedupe_days)
        now = iso(utcnow())
        with self.tx() as c:
            bid = c.execute(
                """INSERT INTO broadcasts(kind, text, attachment_path, attachment_kind, content_hash, status,
                   created_at, confirmed_at) VALUES (?,?,?,?,?,?,?,?)""",
                (kind, text or "", attachment_path or "", attachment_kind or "", chash, B_PAUSED, now, now)).lastrowid
            c.executemany("INSERT INTO deliveries(broadcast_id, contact_id, position, status) VALUES (?,?,?, 'pending')",
                          [(bid, cid, i) for i, cid in enumerate(queued)])
            c.executemany(
                "INSERT INTO deliveries(broadcast_id, contact_id, position, status, error) VALUES (?,?,?, 'skipped', ?)",
                [(bid, cid, 100000 + i, reason) for i, (cid, reason) in enumerate(skipped)
                 if self.get_contact(cid) is not None])
        log.info("broadcast %s created kind=%s queued=%d skipped=%d", bid, kind, len(queued), len(skipped))
        return bid, len(queued), skipped

    def get_broadcast(self, bid: int) -> Optional[dict]:
        rows = self._q("SELECT * FROM broadcasts WHERE id=?", (bid,))
        if not rows:
            return None
        b = dict(rows[0])
        b.update(self.broadcast_counts(bid))
        return b

    def broadcast_counts(self, bid: int) -> dict:
        out = {"pending": 0, "sent": 0, "failed": 0, "skipped": 0}
        for r in self._q("SELECT status, COUNT(*) n FROM deliveries WHERE broadcast_id=? GROUP BY status", (bid,)):
            out[r["status"]] = r["n"]
        out["total"] = out["pending"] + out["sent"] + out["failed"]
        return out

    def set_broadcast_status(self, bid: int, status: str, detail: str = "") -> None:
        finished = iso(utcnow()) if status in (B_CANCELLED, B_COMPLETED, B_STOPPED) else ""
        with self.tx() as c:
            c.execute("UPDATE broadcasts SET status=?, status_detail=?, finished_at=? WHERE id=?",
                      (status, detail, finished, bid))

    def list_broadcasts(self, limit: int = 200) -> list[dict]:
        out = []
        for r in self._q("SELECT * FROM broadcasts ORDER BY id DESC LIMIT ?", (limit,)):
            b = dict(r)
            b.update(self.broadcast_counts(b["id"]))
            out.append(b)
        return out

    def resumable_broadcasts(self) -> list[dict]:
        return [b for b in self.list_broadcasts(1000) if b["status"] in RESUMABLE and b["pending"] > 0]

    def pending_deliveries(self, bid: int) -> list[int]:
        return [r["contact_id"] for r in self._q(
            "SELECT contact_id FROM deliveries WHERE broadcast_id=? AND status='pending' ORDER BY position", (bid,))]

    def delivery_status(self, bid: int, contact_id: int) -> Optional[str]:
        rows = self._q("SELECT status FROM deliveries WHERE broadcast_id=? AND contact_id=?", (bid, contact_id))
        return rows[0]["status"] if rows else None

    def record_delivery(self, bid: int, contact_id: int, status: str, error: str = "",
                        tg_message_id: Optional[int] = None) -> None:
        if status not in ("sent", "failed", "skipped", "pending"):
            raise ValueError(status)
        with self.tx() as c:
            c.execute("""UPDATE deliveries SET status=?, error=?, tg_message_id=?, sent_at=?
                         WHERE broadcast_id=? AND contact_id=?""",
                      (status, error, tg_message_id, iso(utcnow()) if status == "sent" else "", bid, contact_id))

    def deliveries(self, bid: int) -> list[dict]:
        return [dict(r) for r in self._q(
            """SELECT d.*, c.first_name, c.last_name, c.username, c.phone FROM deliveries d
               JOIN contacts c ON c.id=d.contact_id WHERE d.broadcast_id=? ORDER BY d.position""", (bid,))]

    def sent_today(self, kind: Optional[str] = None, now: Optional[datetime] = None) -> int:
        since = iso(local_midnight_utc(now))
        sql = """SELECT COUNT(*) n FROM deliveries d JOIN broadcasts b ON b.id=d.broadcast_id
                 WHERE d.status='sent' AND d.sent_at>=?"""
        args = [since]
        if kind:
            sql += " AND b.kind=?"
            args.append(kind)
        return self._q(sql, args)[0]["n"]

    def mark_interrupted_as_paused(self) -> int:
        """At startup: a 'running' broadcast means the app was closed mid-send."""
        with self.tx() as c:
            return c.execute("UPDATE broadcasts SET status='paused', status_detail='App was closed while sending' "
                             "WHERE status='running'").rowcount

    # ------------------------------------------------------------------ restrictions
    def set_peer_flood_lockout(self, hours: Optional[int] = None, now: Optional[datetime] = None) -> datetime:
        """Pause all sending for `hours` (default: the 'cooldown' setting, 1-72 h, 48 h unless changed)."""
        if hours is None:
            try:
                hours = int(float(self.get_setting("peer_flood_hours")))
            except ValueError:
                hours = 48
        hours = max(1, min(72, int(hours)))
        until = (now or utcnow()) + timedelta(hours=hours)
        self.set_setting("peer_flood_until", iso(until))
        return until

    def clear_peer_flood_lockout(self) -> bool:
        """Lift the pause early. Returns True if there was one."""
        had = self.peer_flood_lockout() is not None
        self.set_setting("peer_flood_until", "")
        return had

    def peer_flood_lockout(self) -> Optional[datetime]:
        until = parse_iso(self.get_setting("peer_flood_until"))
        if until and until > utcnow():
            return until
        return None

    def to_json(self) -> str:  # debugging helper
        return json.dumps({"counts": self.counts(), "groups": self.list_groups()}, indent=2)
