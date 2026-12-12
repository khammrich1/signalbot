"""v1.1.2: sort options for recipient lists, send order follows the sort, People table sorting."""
import os
from types import SimpleNamespace

import pytest

from tgbroadcast import sorting as srt


def c(i, name, msg="", reply=""):
    return SimpleNamespace(id=i, display_name=name, last_msg_at=msg, last_in_at=reply)


PEOPLE = [
    c(1, "Bob", "2026-12-01T10:00:00+00:00", "2026-11-01T10:00:00+00:00"),
    c(2, "ann", "2026-12-10T10:00:00+00:00", ""),                       # never replied
    c(3, "Cat", "", "2026-12-11T10:00:00+00:00"),
    c(4, "Dan", "2026-12-05T10:00:00+00:00", "2026-06-01T10:00:00+00:00"),
]


def ids(key):
    return [x.id for x in srt.sort_contacts(PEOPLE, key)]


def test_sort_options_labels_and_default():
    assert [lbl for _, lbl in srt.SORT_OPTIONS] == [
        "Most recent activity (newest first)", "Oldest activity first", "Most recent reply from them",
        "Longest since they replied", "Name (A → Z)", "Name (Z → A)"]
    assert srt.DEFAULT_SORT == srt.SORT_NAME_AZ


def test_name_sorts_case_insensitive():
    assert ids(srt.SORT_NAME_AZ) == [2, 1, 3, 4]
    assert ids(srt.SORT_NAME_ZA) == [4, 3, 1, 2]


def test_activity_sorts():
    assert ids(srt.SORT_RECENT_ACTIVITY) == [2, 4, 1, 3]      # no activity -> last
    assert ids(srt.SORT_OLDEST_ACTIVITY) == [1, 4, 2, 3]


def test_reply_sorts_never_replied_first_for_longest():
    assert ids(srt.SORT_RECENT_REPLY) == [3, 1, 4, 2]
    assert ids(srt.SORT_LONGEST_NO_REPLY) == [2, 4, 1, 3]


def test_unknown_key_falls_back_to_name():
    assert ids("nonsense") == ids(srt.SORT_NAME_AZ)


# ------------------------------------------------------------------ GUI
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from guikit import close_window, make_window, wait_until  # noqa: E402


@pytest.fixture
def win(storage, monkeypatch):
    w, svc = make_window(storage, monkeypatch)
    yield w, svc
    close_window(w, svc)


def visible_ids(lst):
    return [lst.list.item(i).data(Qt.UserRole) for i in range(lst.list.count())
            if lst.list.item(i).data(Qt.UserRole) is not None]


def choose(combo, key):
    combo.setCurrentIndex(combo.findData(key))


def test_sort_dropdowns_exist_with_default_name_az(win):
    w, _ = win
    for combo in (w.send_sort, w.ask_sort):
        assert combo.count() == 6
        assert combo.currentData() == srt.SORT_NAME_AZ
    names = [w.storage.get_contact(i).display_name.casefold() for i in visible_ids(w.send_list)]
    assert names == sorted(names)


def test_send_tab_sort_changes_list_and_send_order(win, storage):
    w, svc = win
    everyone = storage.open_chats()
    for key, _ in srt.SORT_OPTIONS:
        choose(w.send_sort, key)
        expected = [x.id for x in srt.sort_contacts(everyone, key)]
        assert visible_ids(w.send_list) == expected, key
        assert w.send_list.selected_ids() == expected, key          # all selected -> send order = sort order
        assert w.send_list.ordered_selection() == w.send_list.selected_ids()
    # unticking keeps the rest in sorted order
    choose(w.send_sort, srt.SORT_RECENT_ACTIVITY)
    order = w.send_list.selected_ids()
    w.send_list.select_ids(order[1:])
    assert w.send_list.selected_ids() == order[1:]
    # selection survives changing sort and refresh
    choose(w.send_sort, srt.SORT_NAME_ZA)
    w.refresh_all()
    assert set(w.send_list.selected_ids()) == set(order[1:])
    assert w.send_list.selected_ids() == [i for i in [x.id for x in srt.sort_contacts(everyone, srt.SORT_NAME_ZA)]
                                          if i in set(order[1:])]


def test_broadcast_is_sent_in_chosen_sort_order(win, storage):
    w, svc = win
    choose(w.send_sort, srt.SORT_RECENT_ACTIVITY)
    expected = w.send_list.selected_ids()
    w.msg.setPlainText("Hello")
    w.preview_btn.click()
    assert wait_until(lambda: w.active is None, timeout=120)
    assert [cid for cid, _ in svc.sent] == expected
    assert expected != sorted(expected, key=lambda i: storage.get_contact(i).display_name.casefold())


def test_ask_tab_sort(win, storage):
    w, _ = win
    cands = storage.invite_candidates()
    choose(w.ask_sort, srt.SORT_LONGEST_NO_REPLY)
    assert visible_ids(w.ask_list) == [x.id for x in srt.sort_contacts(cands, srt.SORT_LONGEST_NO_REPLY)]
    assert w.ask_list.selected_ids() == visible_ids(w.ask_list) or not w.ask_list.selected


def test_people_table_sortable_by_clicking_headers(win, storage):
    w, _ = win
    assert w.people.isSortingEnabled()
    w.tabs.setCurrentIndex(2)
    w.people.sortItems(0, Qt.DescendingOrder)
    names = [w.people.item(r, 0).text().casefold() for r in range(w.people.rowCount())]
    assert names == sorted(names, reverse=True)
    w.people.sortItems(3, Qt.AscendingOrder)        # last message: real dates, not '3 wk' text
    keys = [w.people.item(r, 3).data(Qt.UserRole + 1) for r in range(w.people.rowCount())]
    assert keys == sorted(keys)
    # selection still maps to the right person after sorting
    w.people.selectRow(0)
    cid = w.people.item(0, 0).data(Qt.UserRole)
    assert w._selected_people() == [cid]
