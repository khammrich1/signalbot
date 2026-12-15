"""v1.1.5: 'Use my own daily limit again' really brings back the user's own daily limit on the Send side."""
import os
from datetime import timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from guikit import close_window, make_window  # noqa: E402
from tgbroadcast import adaptive  # noqa: E402
from tgbroadcast.storage import KIND_ANNOUNCEMENT, Storage, utcnow  # noqa: E402
from tgbroadcast.throttle import ThrottlePolicy  # noqa: E402
from test_v113 import fake_sent  # noqa: E402


@pytest.fixture
def win(storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    monkeypatch.setattr(mw, "ask", lambda *a, **k: True)
    w, svc = make_window(storage, monkeypatch)
    w.demo = False                                   # real pacing, so estimates show the daily limit
    yield w, svc
    close_window(w, svc)


def seed_limit(storage, delivered=40):
    """Telegram flagged the account -> automatic limit is half of what was delivered."""
    fake_sent(storage, delivered, utcnow())
    adaptive.record_flood(storage, lock=False)
    storage.clear_peer_flood_lockout()


def send_side_cap(w):
    return w._policy(KIND_ANNOUNCEMENT).daily_cap


def test_saved_100_then_use_own_limit(win, storage):
    w, _ = win
    seed_limit(storage, 40)                           # automatic limit 20
    w.pace["announce"]["count"].setValue(100)
    w.pace["announce"]["hours"].setValue(16)
    w._save_settings()
    assert storage.get_int("announce_daily_cap") == 100
    assert send_side_cap(w) == 20                     # held down by the automatic limit
    w._adaptive_reset()
    assert storage.get_int("adaptive_cap") == 0
    assert send_side_cap(w) == 100
    assert ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT).daily_cap == 100
    est = w._estimate(KIND_ANNOUNCEMENT, 100)
    assert "40/day" not in est and "20/day" not in est


def test_unsaved_100_then_use_own_limit_saves_it(win, storage):
    w, _ = win
    seed_limit(storage, 40)
    w.pace["announce"]["count"].setValue(100)         # typed but NOT saved
    w.pace["announce"]["hours"].setValue(16)
    assert storage.get_int("announce_daily_cap") == 40
    w._adaptive_reset()
    assert storage.get_int("announce_daily_cap") == 100 and storage.get_int("announce_window_hours") == 16
    assert storage.get_int("adaptive_cap") == 0
    assert send_side_cap(w) == 100
    w._update_estimates()
    assert "40/day" not in w.send_est.text()


def test_leaving_settings_saves_unsaved_edits(win, storage):
    w, _ = win
    settings_idx = w.tabs.count() - 1
    w.tabs.setCurrentIndex(settings_idx)
    w.pace["announce"]["count"].setValue(100)
    w.tabs.setCurrentIndex(0)                         # go to Send
    assert storage.get_int("announce_daily_cap") == 100
    assert send_side_cap(w) == 100


def test_preview_send_saves_unsaved_edits(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    seen = {}
    monkeypatch.setattr(mw.PreviewDialog, "exec", lambda self: (seen.__setitem__("est", self.estimate.text()), 0)[1])
    w.pace["announce"]["count"].setValue(100)
    w.msg.setPlainText("Hello")
    w.preview_btn.click()
    assert storage.get_int("announce_daily_cap") == 100
    assert "est" in seen and "40/day" not in seen["est"]


def test_explicit_clear_is_not_undone_by_reseeding_on_restart(tmp_path):
    path = tmp_path / "seed.db"
    s = Storage(path)
    bid = fake_sent(s, 80, utcnow() - timedelta(days=1))
    s.set_broadcast_status(bid, "stopped", "Stopped: Telegram limited the account (PEER_FLOOD). Locked for 24 hours")
    s._conn.execute("DELETE FROM flood_events")
    s.set_setting("settings_version", 0)
    s._migrate_settings()
    assert s.get_int("adaptive_cap") > 0            # seeded from History
    adaptive.reset(s)
    s.set_setting("adaptive_user_cleared", 1)
    # simulate a later start where the one-time migration runs again
    s.set_setting("settings_version", 0)
    s._conn.execute("DELETE FROM flood_events")
    s.close()
    s = Storage(path)
    try:
        assert s.get_int("adaptive_cap") == 0
        assert adaptive.effective_cap(s, KIND_ANNOUNCEMENT) == s.get_int("announce_daily_cap")
    finally:
        s.close()


def test_seed_still_happens_without_a_user_clear(tmp_path):
    s = Storage(tmp_path / "s2.db")
    bid = fake_sent(s, 80, utcnow() - timedelta(days=1))
    s.set_broadcast_status(bid, "stopped", "Stopped: Telegram limited the account (PEER_FLOOD).")
    s._conn.execute("DELETE FROM flood_events")
    s.set_setting("settings_version", 0)
    s._migrate_settings()
    assert s.get_int("adaptive_cap") > 0
    s.close()
