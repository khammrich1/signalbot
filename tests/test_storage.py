import pytest

from tgbroadcast.storage import (KIND_ANNOUNCEMENT, KIND_INVITE, STATUS_NONE, STATUS_OPTED_OUT,
                                 STATUS_SUBSCRIBED, normalize_phone, normalize_username)


def test_dialog_sync_never_grants_consent(storage):
    cid = storage.upsert_telegram_contact(42, "Zed", "", "@Zed", "+1 (425) 555-0100")
    c = storage.get_contact(cid)
    assert c.status == STATUS_NONE
    assert c.username == "zed" and c.phone == "+14255550100"
    # re-sync updates details but keeps status
    storage.mark_subscribed(cid, "yes in chat")
    storage.upsert_telegram_contact(42, "Zed2", "", "zed", "")
    c = storage.get_contact(cid)
    assert c.status == STATUS_SUBSCRIBED and c.first_name == "Zed2" and c.phone == "+14255550100"


def test_consent_requires_source(storage):
    cid = storage.upsert_telegram_contact(1, "A")
    with pytest.raises(ValueError):
        storage.mark_subscribed(cid, "  ")
    storage.mark_subscribed(cid, "Signed up at shop", method="in person")
    c = storage.get_contact(cid)
    assert c.consent_source == "Signed up at shop" and c.consent_method == "in person" and c.consent_at
    hist = storage.consent_history(cid)
    assert hist[-1]["action"] == "subscribe"


def test_send_to_all_open_chats_needs_no_consent(storage, people):
    # Dan and Eve never said YES: they still get it. Only opted-out Fay is left out.
    everyone = [c.id for c in storage.open_chats(include_opted_out=True)]
    assert len(everyone) == 6
    bid, queued, skipped = storage.create_broadcast(KIND_ANNOUNCEMENT, "Sale!", everyone, confirmed=True)
    assert queued == 5
    assert dict(skipped) == {people["Fay"]: "opted out"}
    assert set(storage.pending_deliveries(bid)) == {people[n] for n in ("Ann", "Bob", "Cat", "Dan", "Eve")}
    assert storage.delivery_status(bid, people["Fay"]) == "skipped"


def test_default_list_is_open_chats_without_opted_out(storage, people):
    names = [c.first_name for c in storage.open_chats()]
    assert names == ["Ann", "Bob", "Cat", "Dan", "Eve"]
    assert storage.counts()["open"] == 5


def test_no_open_chat_is_never_messaged(storage, people):
    manual = storage.add_manual_contact(first_name="Imported", username="imported_guy")
    storage.mark_subscribed(manual, "csv")
    storage.mark_open_dialogs([1001, 1002])  # only Ann & Bob still have chats
    _, queued, skipped = storage.create_broadcast(
        KIND_ANNOUNCEMENT, "x", [manual, people["Ann"], people["Cat"]], confirmed=True)
    assert queued == 1
    reasons = dict(skipped)
    assert reasons[manual] == reasons[people["Cat"]] == "no open chat with you"
    assert [c.first_name for c in storage.open_chats()] == ["Ann", "Bob"]


def test_optional_yes_only_setting(storage, people):
    storage.set_setting("require_subscribed", 1)
    _, queued, skipped = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", people.values(), confirmed=True)
    assert queued == 3 and "said YES" in dict(skipped)[people["Dan"]]


def test_broadcast_requires_preview_confirmation(storage, people):
    with pytest.raises(PermissionError):
        storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"]])
    assert storage.list_broadcasts() == []


def test_activity_only_moves_forward(storage, people):
    from datetime import timedelta
    from tgbroadcast.storage import utcnow, parse_iso
    a = people["Ann"]
    t1 = utcnow() - timedelta(days=10)
    storage.set_activity(a, last_in=t1, last_msg_id=5)
    storage.set_activity(a, last_in=t1 - timedelta(days=5))   # older -> ignored
    c = storage.get_contact(a)
    assert parse_iso(c.last_in_at) == t1.replace(microsecond=0) and c.last_msg_id == 5
    assert c.last_msg_at == c.last_in_at                     # last-either-way follows
    storage.set_activity(a, last_out=t1 + timedelta(days=2))
    assert storage.get_contact(a).last_msg_at == storage.get_contact(a).last_out_at


def test_migrates_v1_database(tmp_path):
    import sqlite3
    from tgbroadcast.storage import Storage
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE contacts (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER UNIQUE,
        first_name TEXT DEFAULT '', last_name TEXT DEFAULT '', username TEXT DEFAULT '', phone TEXT DEFAULT '',
        email TEXT DEFAULT '', other_contact TEXT DEFAULT '', notes TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'none',
        consent_source TEXT DEFAULT '', consent_method TEXT DEFAULT '', consent_at TEXT DEFAULT '',
        opted_out_at TEXT DEFAULT '', opt_out_reason TEXT DEFAULT '', invited_at TEXT DEFAULT '',
        in_telegram INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE broadcasts (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL DEFAULT 'announcement',
        text TEXT NOT NULL DEFAULT '', attachment_path TEXT DEFAULT '', attachment_kind TEXT DEFAULT '',
        content_hash TEXT NOT NULL, status TEXT NOT NULL, status_detail TEXT DEFAULT '', created_at TEXT NOT NULL,
        finished_at TEXT DEFAULT '');
        INSERT INTO contacts(tg_id, first_name, in_telegram, created_at, updated_at) VALUES (5, 'Old', 1, 'x', 'x');
        INSERT INTO broadcasts(content_hash, status, created_at) VALUES ('h', 'paused', '2026-11-01T00:00:00+00:00');""")
    con.commit(); con.close()
    s = Storage(p)
    c = s.find_contact(tg_id=5)
    assert c.first_name == "Old" and c.last_in_at == ""
    assert s.get_broadcast(1)["confirmed_at"] == "2026-11-01T00:00:00+00:00"


def test_dedupe_within_broadcast(storage, people):
    a = people["Ann"]
    bid, queued, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "Hi", [a, a, a, people["Bob"], a], confirmed=True)
    assert queued == 2
    assert storage.pending_deliveries(bid) == [a, people["Bob"]]


def test_dedupe_across_broadcasts_same_content(storage, people):
    a, b = people["Ann"], people["Bob"]
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "Same text", [a, b], confirmed=True)
    storage.record_delivery(bid, a, "sent")
    bid2, queued, skipped = storage.create_broadcast(KIND_ANNOUNCEMENT, "Same text", [a, b], confirmed=True)
    assert queued == 1 and skipped[0][0] == a and "duplicate" in skipped[0][1]
    # different content is fine
    _, queued3, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "New text", [a, b], confirmed=True)
    assert queued3 == 2


def test_opt_out_skips_pending(storage, people):
    a = people["Ann"]
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [a, people["Bob"]], confirmed=True)
    storage.mark_opted_out(a, "STOP")
    assert storage.delivery_status(bid, a) == "skipped"
    assert storage.get_contact(a).status == STATUS_OPTED_OUT


def test_invite_rules(storage, people):
    bid, queued, skipped = storage.create_broadcast(KIND_INVITE, "Hi {first_name}", people.values(), confirmed=True)
    assert queued == 2  # Dan, Eve
    storage.mark_invited(people["Dan"])
    _, queued2, skipped2 = storage.create_broadcast(KIND_INVITE, "Other text", [people["Dan"]], confirmed=True)
    assert queued2 == 0 and "already asked" in skipped2[0][1]
    assert [c.id for c in storage.invite_candidates()] == [people["Eve"]]


def test_groups(storage, people):
    gid = storage.create_group("VIP", [people["Ann"], people["Bob"]])
    assert sorted(storage.group_member_ids(gid)) == sorted([people["Ann"], people["Bob"]])
    gid2 = storage.create_group("VIP", [people["Cat"]])  # same name overwrites
    assert gid2 == gid and storage.group_member_ids(gid) == [people["Cat"]]
    assert storage.list_groups()[0]["size"] == 1
    storage.delete_group(gid)
    assert storage.list_groups() == []


def test_settings_defaults_and_override(storage):
    assert storage.get_int("announce_daily_cap") == 250
    assert storage.get_int("announce_min_delay") == 12 and storage.get_int("announce_max_delay") == 35
    assert storage.get_bool("require_subscribed") is False
    storage.set_setting("announce_daily_cap", 20)
    assert storage.get_int("announce_daily_cap") == 20


def test_interrupted_running_becomes_paused(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"]], confirmed=True)
    storage.set_broadcast_status(bid, "running")
    assert storage.mark_interrupted_as_paused() == 1
    assert storage.get_broadcast(bid)["status"] == "paused"
    assert storage.resumable_broadcasts()[0]["id"] == bid


def test_peer_flood_lockout(storage):
    assert storage.peer_flood_lockout() is None
    storage.set_peer_flood_lockout(24)
    assert storage.peer_flood_lockout() is not None


def test_normalizers():
    assert normalize_username("https://t.me/Foo") == "foo"
    assert normalize_username("@Bar ") == "bar"
    assert normalize_phone("") == ""
