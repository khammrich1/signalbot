"""v1.1.5: Hot vs Cold classification, filter combinations, counts, and how unknowns are handled."""
from datetime import datetime, timedelta, timezone

import pytest
from telethon import errors as te

from tgbroadcast import hotcold
from tgbroadcast.filters import F_ALL, F_NO_REPLY, F_NOT_MESSAGED, F_SUBSCRIBED, apply_filter
from tgbroadcast.storage import Storage, iso
from tgbroadcast.telegram_service import TelegramService
from test_telegram_service import FakeTelethon, dialog, run, user


def person(storage, tg, name, last_in_days=None, last_out_days=None, checked=False, subscribed=False):
    now = datetime.now(timezone.utc)
    cid = storage.upsert_telegram_contact(tg, name, "", name.lower(), "")
    storage.set_activity(cid,
                         last_in=(now - timedelta(days=last_in_days)) if last_in_days is not None else None,
                         last_out=(now - timedelta(days=last_out_days)) if last_out_days is not None else None)
    if checked:
        storage.mark_reply_checked(cid)
    if subscribed:
        storage.mark_subscribed(cid, "said yes")
    return storage.get_contact(cid)


@pytest.fixture
def crowd(storage):
    return {
        "hot_recent": person(storage, 1, "HotRecent", last_in_days=2, last_out_days=1),
        "hot_old": person(storage, 2, "HotOld", last_in_days=90, last_out_days=80, subscribed=True),
        "cold": person(storage, 3, "Cold", last_out_days=5, checked=True),
        "cold_empty": person(storage, 4, "ColdEmpty", checked=True),
        "unknown": person(storage, 5, "Unknown", last_out_days=3),          # lookup skipped: not confirmed
    }


def test_classification_hot_cold_unknown(crowd):
    assert hotcold.classify(crowd["hot_recent"]) == hotcold.HOT
    assert hotcold.classify(crowd["hot_old"]) == hotcold.HOT
    assert hotcold.classify(crowd["cold"]) == hotcold.COLD
    assert hotcold.classify(crowd["cold_empty"]) == hotcold.COLD
    assert hotcold.classify(crowd["unknown"]) == hotcold.UNKNOWN
    assert [hotcold.label(crowd[k]) for k in ("hot_recent", "cold", "unknown")] == ["Hot", "Cold", "Unknown"]


def test_filters_never_call_unknown_cold_or_hot(crowd):
    people = list(crowd.values())
    assert len(hotcold.apply_hotcold(people, hotcold.H_ALL)) == 5
    assert {c.first_name for c in hotcold.apply_hotcold(people, hotcold.H_HOT)} == {"HotRecent", "HotOld"}
    assert {c.first_name for c in hotcold.apply_hotcold(people, hotcold.H_COLD)} == {"Cold", "ColdEmpty"}
    with pytest.raises(ValueError):
        hotcold.apply_hotcold(people, "warm")


def test_counts_text(crowd):
    assert hotcold.counts_text(crowd.values()) == "Hot 2 · Cold 2 · Unknown 1"
    assert hotcold.counts_text([crowd["hot_recent"], crowd["cold"]]) == "Hot 1 · Cold 1"
    assert hotcold.counts_text([]) == "Hot 0 · Cold 0"


def test_combines_with_stale_filters(crowd):
    people = list(crowd.values())
    stale = apply_filter(people, F_NO_REPLY, 30)          # not replied in 30 days, or never
    assert {c.first_name for c in stale} == {"HotOld", "Cold", "ColdEmpty", "Unknown"}
    assert {c.first_name for c in hotcold.apply_hotcold(stale, hotcold.H_COLD)} == {"Cold", "ColdEmpty"}
    assert {c.first_name for c in hotcold.apply_hotcold(stale, hotcold.H_HOT)} == {"HotOld"}
    yes = apply_filter(people, F_SUBSCRIBED)
    assert [c.first_name for c in hotcold.apply_hotcold(yes, hotcold.H_HOT)] == ["HotOld"]
    assert hotcold.apply_hotcold(yes, hotcold.H_COLD) == []
    quiet = apply_filter(people, F_NOT_MESSAGED, 4)
    assert {c.first_name for c in hotcold.apply_hotcold(quiet, hotcold.H_ALL)} == {"HotOld", "Cold", "ColdEmpty"}
    assert len(apply_filter(people, F_ALL)) == 5


def test_tooltip_is_the_plain_language_text():
    assert hotcold.TOOLTIP.startswith("Hot = they've messaged you before. Cold = they never have. "
                                      "Telegram is much stricter about messaging Cold contacts.")


def test_incoming_message_makes_someone_hot(storage):
    c = person(storage, 9, "Later", last_out_days=1)
    assert hotcold.classify(c) == hotcold.UNKNOWN
    storage.set_activity(c.id, last_in=datetime.now(timezone.utc))
    c = storage.get_contact(c.id)
    assert c.reply_checked == 1 and hotcold.classify(c) == hotcold.HOT


def _svc(storage, client):
    from types import SimpleNamespace
    from tgbroadcast.secrets_store import MemoryKeyring, SecretStore
    s = TelegramService(storage, SecretStore(backend=MemoryKeyring()), worker=SimpleNamespace())
    s.client = client
    return s


def test_sync_confirms_cold_and_retries_unknown_after_floodwait(storage, monkeypatch):
    monkeypatch.setattr(TelegramService, "LOOKUP_PAUSE", 0)
    now = datetime.now(timezone.utc)
    out = lambda i: type("M", (), {"id": i, "out": True, "message": "hi", "date": now})()  # noqa: E731
    state = {"flood": True}

    class Flaky(FakeTelethon):
        async def get_messages(self, ent, limit=1, from_user=None):
            self.calls.append(("lookup", ent.id, None, {}))
            if state["flood"]:
                raise te.FloodWaitError(None, capture=30)
            when = self.their_last.get(ent.id)
            return [type("R", (), {"date": when})()] if when else []

    fake = Flaky(dialogs=[dialog(user(1, "A"), msg=out(1)), dialog(user(2, "B"), msg=out(2)),
                          dialog(user(3, "Empty"))])
    svc = _svc(storage, fake)
    run(svc.sync_dialogs())
    a, b, e = (storage.find_contact(tg_id=i) for i in (1, 2, 3))
    assert hotcold.classify(a) == hotcold.UNKNOWN and hotcold.classify(b) == hotcold.UNKNOWN
    assert hotcold.classify(e) == hotcold.COLD                    # empty chat: confirmed never wrote
    # next refresh, Telegram is fine again: the unchecked chats are looked up even though nothing changed
    state["flood"] = False
    fake.their_last[1] = now - timedelta(days=10)                  # A did reply once
    run(svc.sync_dialogs())
    a, b = storage.find_contact(tg_id=1), storage.find_contact(tg_id=2)
    assert hotcold.classify(a) == hotcold.HOT and hotcold.classify(b) == hotcold.COLD
    n = len([x for x in fake.calls if x[0] == "lookup"])
    run(svc.sync_dialogs())                                       # confirmed chats are not looked up again
    assert len([x for x in fake.calls if x[0] == "lookup"]) == n


def test_existing_database_gets_reply_checked_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    s = Storage(path)
    hot = person(s, 1, "Hot", last_in_days=3, last_out_days=2)
    cold_unknown = person(s, 2, "Maybe", last_out_days=2)
    empty = person(s, 3, "Empty")
    s.close()
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE contacts DROP COLUMN reply_checked")   # pretend it is a v1.1.4 database
    con.commit(); con.close()
    s = Storage(path)
    try:
        got = {c.first_name: hotcold.classify(c) for c in s.list_contacts()}
        assert got == {"Hot": hotcold.HOT, "Maybe": hotcold.UNKNOWN, "Empty": hotcold.COLD}
    finally:
        s.close()
