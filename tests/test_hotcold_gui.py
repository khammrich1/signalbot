"""v1.1.5 GUI: Hot / Cold choice on the Send and Ask tabs, labels, counts, preview list."""
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402

from guikit import close_window, make_window  # noqa: E402
from tgbroadcast import hotcold  # noqa: E402
from tgbroadcast import sorting as srt  # noqa: E402
from tgbroadcast.filters import F_NO_REPLY  # noqa: E402


@pytest.fixture
def win(storage, monkeypatch):
    w, svc = make_window(storage, monkeypatch)
    yield w, svc
    close_window(w, svc)


def ids(lst):
    return [lst.list.item(i).data(Qt.UserRole) for i in range(lst.list.count())
            if lst.list.item(i).data(Qt.UserRole) is not None]


def labels(lst):
    return [lst.list.item(i).text() for i in range(lst.list.count())]


def choose(combo, key):
    combo.setCurrentIndex(combo.findData(key))


def make_unknown(storage, n=2):
    """Turn n demo people who never replied into 'Unknown' (lookup not confirmed)."""
    cold = [c for c in storage.open_chats() if not c.last_in_at][:n]
    with storage.tx() as t:
        for c in cold:
            t.execute("UPDATE contacts SET reply_checked=0 WHERE id=?", (c.id,))
    return {c.id for c in cold}


def test_choice_exists_on_send_and_ask_with_tooltip(win):
    w, _ = win
    for combo in (w.hotcold_combo, w.ask_hotcold_combo):
        assert [combo.itemText(i) for i in range(combo.count())] == ["All", "Hot only", "Cold only"]
        assert combo.currentData() == "all"
        assert combo.toolTip().startswith("Hot = they've messaged you before. Cold = they never have. "
                                          "Telegram is much stricter about messaging Cold contacts.")


def test_demo_counts_and_labels(win, storage):
    w, _ = win
    everyone = storage.open_chats(include_opted_out=True)
    n = hotcold.counts(everyone)
    assert n[hotcold.UNKNOWN] == 0 and n[hotcold.COLD] > 0 and n[hotcold.HOT] > 0
    assert w.hotcold_counts.text() == f"Hot {n[hotcold.HOT]} · Cold {n[hotcold.COLD]}"
    text = labels(w.send_list)
    assert any("·  Hot  ·" in t for t in text) and any("·  Cold  ·" in t for t in text)
    assert all("Unknown" not in t for t in text)


def test_hot_only_and_cold_only_filter_the_send_list(win, storage):
    w, _ = win
    everyone = storage.open_chats(include_opted_out=True)
    choose(w.hotcold_combo, "hot")
    hot = ids(w.send_list)
    assert hot and all(hotcold.classify(storage.get_contact(i)) == hotcold.HOT for i in hot)
    assert set(w.send_list.selected) == set(hot)                  # new filter: all shown start ticked
    choose(w.hotcold_combo, "cold")
    cold = ids(w.send_list)
    assert cold and all(hotcold.classify(storage.get_contact(i)) == hotcold.COLD for i in cold)
    assert not set(hot) & set(cold)
    choose(w.hotcold_combo, "all")
    assert set(ids(w.send_list)) >= set(hot) | set(cold)
    assert len(everyone) >= len(set(hot) | set(cold))


def test_unknown_people_are_shown_as_unknown_and_left_out_of_hot_and_cold(win, storage):
    w, _ = win
    unknown = make_unknown(storage)
    assert unknown
    w.refresh_send_list()
    assert "Unknown 2" in w.hotcold_counts.text()
    assert sum("·  Unknown  ·" in t for t in labels(w.send_list)) == 2
    for key in ("hot", "cold"):
        choose(w.hotcold_combo, key)
        assert not unknown & set(ids(w.send_list))
    choose(w.hotcold_combo, "all")
    assert unknown <= set(ids(w.send_list))


def test_combines_with_show_filter_and_opt_out_and_keeps_sort_order(win, storage):
    w, _ = win
    choose(w.filter_combo, F_NO_REPLY)
    w.days_combo.setCurrentText("30")
    shown_all = set(ids(w.send_list))
    choose(w.hotcold_combo, "cold")
    cold = ids(w.send_list)
    assert set(cold) <= shown_all
    assert all(hotcold.classify(storage.get_contact(i)) == hotcold.COLD for i in cold)
    for key in (srt.SORT_NAME_ZA, srt.SORT_RECENT_ACTIVITY):
        choose(w.send_sort, key)
        expected = [c.id for c in srt.sort_contacts([storage.get_contact(i) for i in cold], key)]
        assert ids(w.send_list) == expected
        assert w.send_list.selected_ids() == expected              # send order follows Sort by
    # opted-out people stay left out
    victim = storage.get_contact(cold[0])
    storage.mark_opted_out(victim.id, reason="test")
    w.refresh_send_list()
    assert victim.id not in ids(w.send_list)
    assert victim.id not in w.send_list.selected_ids()


def test_choice_persists_across_refresh_like_the_show_filter(win, storage):
    w, _ = win
    choose(w.hotcold_combo, "hot")
    before = ids(w.send_list)
    w.refresh_send_list()
    w.refresh_all()
    assert w.hotcold_combo.currentData() == "hot" and ids(w.send_list) == before


def test_ask_tab_filter_labels_and_counts(win, storage):
    w, _ = win
    cands = storage.invite_candidates()
    n = hotcold.counts(cands)
    assert w.ask_hotcold_counts.text().startswith(f"Hot {n[hotcold.HOT]} · Cold {n[hotcold.COLD]}")
    choose(w.ask_hotcold_combo, "cold")
    cold = ids(w.ask_list)
    assert all(hotcold.classify(storage.get_contact(i)) == hotcold.COLD for i in cold)
    assert all("·  Cold" in t for t in labels(w.ask_list) if "left out" not in t)
    choose(w.ask_hotcold_combo, "all")
    assert len(ids(w.ask_list)) == len(cands)


def test_preview_lists_each_person_with_hot_or_cold(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    seen = {}

    def fake_exec(self):
        seen["rows"] = [self.recipients_list.item(i).text() for i in range(self.recipients_list.count())]
        return 0
    monkeypatch.setattr(mw.PreviewDialog, "exec", fake_exec)
    w.msg.setPlainText("Hello")
    w.preview_btn.click()
    rows = seen["rows"]
    assert rows and all(r.endswith("·  Hot") or r.endswith("·  Cold") for r in rows)
    assert any(r.endswith("·  Hot") for r in rows) and any(r.endswith("·  Cold") for r in rows)
    assert len(rows) == len(w.send_list.selected_ids())
