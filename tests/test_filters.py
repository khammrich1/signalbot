from datetime import timedelta

import pytest

from tgbroadcast.filters import (F_ALL, F_NO_REPLY, F_NOT_MESSAGED, F_QUIET, F_SUBSCRIBED, age, age_days,
                                 apply_filter)
from tgbroadcast.storage import utcnow


@pytest.fixture
def chats(storage):
    now = utcnow()
    spec = {  # name: (days since their last reply, days since my last message)
        "Fresh": (1, 1),
        "Ghosted": (45, 2),      # I followed up recently, they haven't replied in 45 d
        "Quiet": (40, 35),       # nothing either way for 35 d
        "Never": (None, 10),     # they never replied
        "Old": (100, 100),
    }
    ids = {}
    for i, (name, (din, dout)) in enumerate(spec.items()):
        cid = storage.upsert_telegram_contact(2000 + i, name)
        storage.set_activity(cid, last_in=None if din is None else now - timedelta(days=din),
                             last_out=None if dout is None else now - timedelta(days=dout))
        ids[name] = cid
    return ids


def names(cs):
    return sorted(c.first_name for c in cs)


def test_everyone(storage, chats):
    assert names(apply_filter(storage.open_chats(), F_ALL)) == sorted(chats)


def test_no_reply_in_n_days(storage, chats):
    got = apply_filter(storage.open_chats(), F_NO_REPLY, 30)
    assert names(got) == ["Ghosted", "Never", "Old", "Quiet"]
    assert names(apply_filter(storage.open_chats(), F_NO_REPLY, 60)) == ["Never", "Old"]


def test_quiet_either_way(storage, chats):
    assert names(apply_filter(storage.open_chats(), F_QUIET, 30)) == ["Old", "Quiet"]
    assert names(apply_filter(storage.open_chats(), F_QUIET, 7)) == ["Never", "Old", "Quiet"]


def test_not_messaged_by_me(storage, chats):
    assert names(apply_filter(storage.open_chats(), F_NOT_MESSAGED, 14)) == ["Old", "Quiet"]


def test_custom_days_and_presets(storage, chats):
    for d, expected in [(7, 4), (14, 4), (30, 4), (60, 2), (90, 2), (365, 1)]:
        assert len(apply_filter(storage.open_chats(), F_NO_REPLY, d)) == expected, d


def test_subscribed_filter_and_opted_out_excluded(storage, chats):
    storage.mark_subscribed(chats["Fresh"], "yes")
    assert names(apply_filter(storage.open_chats(), F_SUBSCRIBED)) == ["Fresh"]
    storage.mark_opted_out(chats["Old"], "STOP")
    assert "Old" not in names(apply_filter(storage.open_chats(), F_NO_REPLY, 30))


def test_stale_filter_then_send_skips_opted_out(storage, chats):
    storage.mark_opted_out(chats["Old"], "STOP")
    shown = apply_filter(storage.open_chats(include_opted_out=True), F_NO_REPLY, 60)
    _, queued, skipped = storage.create_broadcast("announcement", "Following up!", [c.id for c in shown],
                                                  confirmed=True)
    assert queued == 1 and dict(skipped) == {chats["Old"]: "opted out"}


def test_age_labels():
    now = utcnow()
    from tgbroadcast.storage import iso
    assert age("") == "never"
    assert age(iso(now)) == "today"
    assert age(iso(now - timedelta(days=5))) == "5 d"
    assert age(iso(now - timedelta(days=45))) == "6 wk"
    assert age(iso(now - timedelta(days=200))) == "6 mo"
    assert age_days(iso(now - timedelta(days=3))) == 3 and age_days("") is None
