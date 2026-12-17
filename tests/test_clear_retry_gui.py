"""v1.1.6 GUI: the recipient-list Clear button, Clear pause with no pause, and retrying unreachable people."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from guikit import close_window, make_window  # noqa: E402


@pytest.fixture
def win(storage, monkeypatch):
    w, svc = make_window(storage, monkeypatch)
    yield w, svc
    close_window(w, svc)


def people(storage, n=20):
    return [storage.upsert_telegram_contact(500 + i, "Person%02d" % i, "", "", "") for i in range(n)]


def lists(w):
    from tgbroadcast.gui.main_window import CheckList
    return [x for x in w.findChildren(CheckList)]


def test_clear_unticks_everyone_even_when_search_hides_some(win, storage):
    w, _ = win
    people(storage)
    w.refresh_all()
    for lst in lists(w):
        if not lst._contacts:
            continue
        lst.select_all()
        assert len(lst.selected) == len(lst._contacts)
        lst.search.setText("Person03")
        lst.none_btn.click()
        assert lst.selected == set()
        assert lst.search.text() == ""
        w.refresh_all()
        assert lst.selected == set()


def test_clear_without_search_still_unticks_all(win, storage):
    w, _ = win
    people(storage)
    w.refresh_all()
    for lst in lists(w):
        if not lst._contacts:
            continue
        lst.select_all()
        lst.none_btn.click()
        assert lst.selected == set()


def test_clear_pause_with_no_pause_explains_itself(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    shown = []
    monkeypatch.setattr(mw, "info_box", lambda *a: shown.append(a[1:]))
    assert w.clear_pause_btn.isEnabled()
    w.clear_pause_btn.click()
    assert shown and shown[0][0] == "No pause"


def test_retry_unreachable_requeues_only_failed_valueerror(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    ids = people(storage, 3)
    bid, _, _ = storage.create_broadcast("announcement", "hello", ids, confirmed=True)
    storage.record_delivery(bid, ids[0], "sent")
    storage.record_delivery(bid, ids[1], "failed", "Can't reach this person (ValueError)")
    storage.record_delivery(bid, ids[2], "failed", "This person has blocked you")
    assert storage.count_unreachable(bid) == 1
    monkeypatch.setattr(mw, "ask", lambda *a: True)
    monkeypatch.setattr(w, "_preflight", lambda: True)
    started = []
    monkeypatch.setattr(w, "_run", lambda b, show=True: started.append(b))
    monkeypatch.setattr(w, "_hist_selected", lambda: bid)
    w._hist_retry_unreachable()
    assert started == [bid]
    assert storage.delivery_status(bid, ids[0]) == "sent"
    assert storage.delivery_status(bid, ids[1]) == "pending"
    assert storage.delivery_status(bid, ids[2]) == "failed"


def test_retry_with_nothing_to_retry_says_so(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    ids = people(storage, 1)
    bid, _, _ = storage.create_broadcast("announcement", "hello", ids, confirmed=True)
    storage.record_delivery(bid, ids[0], "sent")
    shown = []
    monkeypatch.setattr(mw, "info_box", lambda *a: shown.append(a[1]))
    monkeypatch.setattr(w, "_hist_selected", lambda: bid)
    w._hist_retry_unreachable()
    assert shown == ["Nothing to retry"]
