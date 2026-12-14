"""v1.1.3: every PEER_FLOOD is logged in full, summarized, and exportable to CSV."""
import asyncio
import csv
from pathlib import Path
from datetime import datetime, timedelta, timezone

from tgbroadcast import adaptive
from tgbroadcast.sender import PeerFlood
from tgbroadcast.storage import KIND_ANNOUNCEMENT, KIND_INVITE, Storage, iso, utcnow
from test_v113 import fake_sent


def local(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm).astimezone(timezone.utc)


def test_sender_logs_every_detail(storage, people):
    from test_sender import Clock, FakeClient, make_runner
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "hi", [people["Ann"], people["Bob"], people["Cat"]],
                                         confirmed=True)
    err = "PEER_FLOOD (PeerFloodError): Too many requests were made (caused by SendMessageRequest)"
    ev = []
    client = FakeClient({"Cat": [PeerFlood(err)]})
    assert asyncio.run(make_runner(storage, client, bid, Clock(), ev).run()) == "stopped"
    rows = adaptive.flood_log(storage)
    assert len(rows) == 1
    r = rows[0]
    bob, cat = storage.get_contact(people["Bob"]), storage.get_contact(people["Cat"])
    assert (r["broadcast_id"], r["kind"], r["type_label"]) == (bid, KIND_ANNOUNCEMENT, "Announcement")
    assert r["run_delivered"] == 2 and r["delivered"] == 2
    assert (r["last_ok_name"], r["last_ok_chat_id"]) == (bob.display_name, bob.tg_id)
    assert (r["failed_name"], r["failed_chat_id"]) == (cat.display_name, cat.tg_id)
    assert r["error_text"] == err
    assert r["run_elapsed_s"] is not None and r["run_elapsed_s"] >= 0 and r["day_elapsed_s"] is not None
    assert r["run_started_at"] and r["day_started_at"]
    # pacing in effect: the setting and the real policy the runner used (make_runner: 10-20 s, break every 2)
    assert (r["pace_mode"], r["pace_count"], r["pace_window_hours"]) == ("auto", 40, 8)
    assert (r["min_delay"], r["max_delay"], r["rest_every"], r["rest_min"], r["rest_max"]) == (10, 20, 2, 100, 200)
    assert (r["effective_cap"], r["new_cap"], r["cooldown_hours"]) == (40, 10, 48)
    assert len(r["local_at"]) == 19 and r["local_at"][4] == "-" and r["when"] is not None


def test_flood_on_the_very_first_message(storage, people):
    from test_sender import Clock, FakeClient, make_runner
    bid, _, _ = storage.create_broadcast(KIND_INVITE, "hi", [people["Dan"]], confirmed=True)
    asyncio.run(make_runner(storage, FakeClient({"Dan": [PeerFlood()]}), bid, Clock()).run())
    r = adaptive.flood_log(storage)[0]
    assert r["run_delivered"] == 0 and r["delivered"] == 0
    assert r["run_elapsed_s"] is None and r["last_ok_name"] == "" and r["last_ok_chat_id"] is None
    assert r["failed_name"] and r["type_label"] == "Permission request" and r["error_text"] == "PEER_FLOOD"
    assert (r["pace_mode"], r["pace_count"]) == ("auto", 20)              # invite settings
    assert adaptive.flood_summary(storage).startswith("1 flag so far. Last: ")
    assert "after 0 messages (0 today)" in adaptive.flood_summary(storage)


def test_summary_line_matches_the_brief_example(storage):
    now = local(2026, 12, 14, 7, 12)
    for days in (2, 1):                       # two earlier flags
        adaptive.record_flood(storage, now - timedelta(days=days), lock=False)
    fake_sent(storage, 40, now - timedelta(minutes=112))                # first send 5:20 AM
    info = adaptive.record_flood(storage, now, lock=False, ctx=adaptive.FloodContext(
        broadcast_id=7, kind=KIND_ANNOUNCEMENT, run_delivered=40, run_started=now - timedelta(minutes=112),
        last_ok_name="Ann", last_ok_chat_id=11, failed_name="Bob", failed_chat_id=22, error="PEER_FLOOD"))
    assert info.delivered == 40
    assert adaptive.flood_summary(storage) == \
        "3 flags so far. Last: Dec 14 7:12 AM after 40 messages (40 today, 1 hr 52 min in)."
    r = adaptive.flood_log(storage)[0]
    assert r["run_elapsed_s"] == 6720 and r["day_elapsed_s"] == 6720 and r["local_at"] == "2026-12-14 07:12:00"
    assert [x["id"] for x in adaptive.flood_log(storage)] == sorted([x["id"] for x in adaptive.flood_log(storage)],
                                                                    reverse=True)        # newest first
    assert adaptive.flood_summary(Storage(Path(storage.path).parent / "empty.db")) == "No Telegram flags so far."


def test_duration_text():
    assert adaptive.dur_text(None) == "" and adaptive.dur_text(20) == "under a minute"
    assert adaptive.dur_text(7 * 60) == "7 min" and adaptive.dur_text(3600) == "1 hr 0 min"
    assert adaptive.dur_text(6720) == "1 hr 52 min"


def test_export_csv_has_every_field(storage, tmp_path):
    now = local(2026, 12, 14, 7, 12)
    fake_sent(storage, 3, now - timedelta(minutes=30))
    adaptive.record_flood(storage, now - timedelta(days=1), lock=False)
    adaptive.record_flood(storage, now, ctx=adaptive.FloodContext(
        broadcast_id=9, kind=KIND_ANNOUNCEMENT, run_delivered=3, run_started=now - timedelta(minutes=30),
        last_ok_name="Ann Lee", last_ok_chat_id=555, failed_name="Bob, Jr.", failed_chat_id=666,
        error='PEER_FLOOD "too many"'))
    out = tmp_path / "flags.csv"
    assert adaptive.export_flood_csv(storage, str(out)) == 2
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                                  # Excel-friendly
    rows = list(csv.reader(raw.decode("utf-8-sig").splitlines(), delimiter=","))
    # (quoted commas survive)
    rows = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
    assert rows[0] == adaptive.CSV_HEADERS
    assert len(rows) == 3 and all(len(r) == len(rows[0]) for r in rows)
    old, new = (dict(zip(rows[0], r)) for r in rows[1:])                  # oldest first in the file
    assert old["Date and time (local)"] == "2026-12-13 07:12:00"
    assert new["Date and time (local)"] == "2026-12-14 07:12:00" and new["Type"] == "Announcement"
    assert new["Broadcast id"] == "9" and new["Delivered in this run"] == "3" and new["Delivered that day"] == "3"
    assert new["Time since first send of the run"] == "30 min" and new["Seconds since run start"] == "1800"
    assert new["Last message delivered to"] == "Ann Lee" and new["Last delivered chat id"] == "555"
    assert new["Failed on"] == "Bob, Jr." and new["Failed chat id"] == "666"
    assert new["Pacing mode"] == "auto" and new["Messages per day (setting)"] == "40" and new["Send over (hours)"] == "8"
    assert new["Daily cap before flag"] == "10" and new["New daily cap"] == "10" and new["Cooldown (hours)"] == "48"
    assert new["Telegram error text"] == 'PEER_FLOOD "too many"' and new["Source"] == "recorded by the app"


def test_export_with_no_flags_is_just_headers(storage, tmp_path):
    out = tmp_path / "none.csv"
    assert adaptive.export_flood_csv(storage, str(out)) == 0
    assert out.read_text(encoding="utf-8-sig").strip().split(",")[0] == "Date and time (local)"


def test_old_databases_get_the_new_columns(tmp_path):
    s = Storage(tmp_path / "old.db")
    s._conn.execute("DROP TABLE flood_events")
    s._conn.execute("CREATE TABLE flood_events (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, "
                    "day TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, new_cap INTEGER NOT NULL DEFAULT 0)")
    s._conn.execute("INSERT INTO flood_events(at, day, delivered, new_cap) VALUES ('2026-12-12T20:00:00+00:00','2026-12-12',23,11)")
    s._ensure_flood_columns()
    cols = {r[1] for r in s._conn.execute("PRAGMA table_info(flood_events)")}
    assert {"local_at", "broadcast_id", "run_delivered", "last_ok_chat_id", "error_text", "cooldown_hours"} <= cols
    r = adaptive.flood_log(s)[0]
    assert r["delivered"] == 23 and r["local_at"] and r["run_delivered"] is None
    assert "after 23 messages (23 today)" in adaptive.flood_summary(s)
    s.close()


def test_history_seeded_flag_is_labelled(tmp_path):
    s = Storage(tmp_path / "h.db")
    s._conn.execute("DELETE FROM flood_events")
    bid = fake_sent(s, 40, utcnow())
    s.set_broadcast_status(bid, "stopped", "Stopped: Telegram limited the account (PEER_FLOOD). Locked for 24 hours")
    s.set_setting("settings_version", 0); s._migrate_settings()
    r = adaptive.flood_log(s)[0]
    assert r["source"] == "history" and r["delivered"] == 40 and "older version" in r["error_text"]
    out = tmp_path / "h.csv"
    adaptive.export_flood_csv(s, str(out))
    assert "reconstructed from History" in out.read_text(encoding="utf-8-sig")
    s.close()
