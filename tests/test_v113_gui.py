"""v1.1.3 GUI: automatic pacing in Settings, live readout, limit protection, clear pause."""
import os
from datetime import timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from guikit import close_window, make_window, wait_until  # noqa: E402
from tgbroadcast import adaptive  # noqa: E402
from tgbroadcast.storage import KIND_ANNOUNCEMENT, utcnow  # noqa: E402
from test_v113 import fake_sent  # noqa: E402


@pytest.fixture
def win(storage, monkeypatch):
    w, svc = make_window(storage, monkeypatch)
    yield w, svc
    close_window(w, svc)


def test_auto_is_the_default_and_manual_fields_are_hidden(win):
    w, _ = win
    for p in ("announce", "invite"):
        pc = w.pace[p]
        assert pc["mode"].currentData() == "auto"
        assert [pc["mode"].itemText(i) for i in range(2)] == ["Automatic (recommended)", "Manual (advanced)"]
        assert pc["hours"].value() == 8 and pc["hours"].minimum() == 1 and pc["hours"].maximum() == 24      # v1.1.4
        assert pc["hours"].isVisibleTo(w.tabs.widget(4)) and not pc["manual"].isVisibleTo(w.tabs.widget(4))
    assert w.pace["announce"]["count"].value() == 40 and w.pace["invite"]["count"].value() == 20


def test_live_readout_updates_with_the_inputs(win):
    w, _ = win
    pc = w.pace["announce"]
    assert pc["readout"].text() == "About 1 message every 9–15 min, break every 20, done in ~8 hr"
    pc["count"].setValue(20)
    assert pc["readout"].text() == "About 1 message every 17–29 min, break every 15, done in ~8 hr"
    pc["hours"].setValue(4)
    assert "~4 hr" in pc["readout"].text()
    assert not pc["warn"].isVisibleTo(w.tabs.widget(4))


def test_floor_warning_shows_and_save_clamps(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    msgs = []
    monkeypatch.setattr(mw, "info_box", lambda parent, title, text: msgs.append((title, text)))
    w, _ = win
    pc = w.pace["announce"]
    pc["count"].setValue(300)
    assert pc["warn"].isVisibleTo(w.tabs.widget(4)) and "90-second safety floor" in pc["warn"].text()
    w._save_settings()
    assert msgs and msgs[0][0] == "Lowered to fit"
    saved = storage.get_int("announce_daily_cap")
    assert saved < 300 and pc["count"].value() == saved
    assert not pc["warn"].isVisibleTo(w.tabs.widget(4))
    # the saved plan respects the floor
    from tgbroadcast.throttle import ThrottlePolicy
    assert ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT).min_delay >= 90


def test_manual_choice_shows_old_fields_and_keeps_values(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    monkeypatch.setattr(mw, "ask", lambda *a, **k: True)
    w, _ = win
    pc = w.pace["announce"]
    pc["mode"].setCurrentIndex(pc["mode"].findData("manual"))
    assert pc["manual"].isVisibleTo(w.tabs.widget(4)) and not pc["hours"].isVisibleTo(w.tabs.widget(4))
    w.spins["announce_min_delay"][0].setValue(100)
    w.spins["announce_max_delay"][0].setValue(200)
    w._save_settings()
    assert storage.get_setting("announce_pacing_mode") == "manual"
    assert storage.get_int("announce_min_delay") == 100 and storage.get_int("announce_max_delay") == 200
    w._reset_settings()
    assert pc["mode"].currentData() == "auto"


def test_estimates_use_the_automatic_values(win, storage):
    w, _ = win
    w.demo = False      # demo mode uses fast fake waits; real mode uses the automatic plan
    assert w._estimate(KIND_ANNOUNCEMENT, 40) == "Estimated send time: ~8 hr (40 selected)"
    assert w._policy(KIND_ANNOUNCEMENT).min_delay >= 90
    storage.set_setting("announce_window_hours", 4)
    assert w._estimate(KIND_ANNOUNCEMENT, 40) == "Estimated send time: ~4 hr (40 selected)"
    over = w._estimate(KIND_ANNOUNCEMENT, 100)
    assert "~3 days total" in over and "40/day limit" in over


def test_limit_protection_shows_flag_reason_and_override(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    monkeypatch.setattr(mw, "ask", lambda *a, **k: True)
    w, _ = win
    storage.set_setting("announce_daily_cap", 100)
    fake_sent(storage, 40, utcnow())
    w.pace["announce"]["count"].setValue(100)   # v1.1.5: the line follows the box on screen
    adaptive.record_flood(storage)
    w._refresh_protection()
    assert "Telegram flagged the account after 40" in w.adaptive_status.text()
    assert "lowered to 20" in w.adaptive_status.text() and "you set 100" in w.adaptive_status.text()
    w.pace["announce"]["count"].setValue(100)
    assert "holding you at 20 a day" in w.pace["announce"]["readout"].text()
    w._adaptive_reset()
    assert storage.get_int("adaptive_cap") == 0
    assert "Telegram flagged" not in w.adaptive_status.text() or "your setting" in w.adaptive_status.text()


def test_cooldown_setting_and_clear_pause_button_with_confirm(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    assert w.cooldown_spin.value() == 48 and (w.cooldown_spin.minimum(), w.cooldown_spin.maximum()) == (1, 72)
    assert w.clear_pause_btn.isEnabled()   # v1.1.6: always clickable; tells the user when there is no pause
    w.cooldown_spin.setValue(12)
    w._save_settings()
    assert storage.get_int("peer_flood_hours") == 12
    storage.set_peer_flood_lockout()
    w._refresh_protection()
    assert w.clear_pause_btn.isEnabled() and "paused until" in w.pause_lbl.text()
    asked = []
    monkeypatch.setattr(mw, "ask", lambda parent, title, text: (asked.append(text), False)[1])
    w.clear_pause_btn.click()
    assert asked and "@SpamBot" in asked[0]
    assert storage.peer_flood_lockout() is not None                 # declined: still paused
    monkeypatch.setattr(mw, "ask", lambda parent, title, text: (asked.append(text), True)[1])
    w.clear_pause_btn.click()
    assert storage.peer_flood_lockout() is None and w.clear_pause_btn.isEnabled()
    assert not w.lock_banner.isVisibleTo(w)


def test_help_text_explains_telegram_decides(win):
    w, _ = win
    from PySide6.QtWidgets import QLabel
    texts = " ".join(l.text() for l in w.tabs.widget(4).findChildren(QLabel))
    assert "Telegram, not this app" in texts and "cold chats" in texts
    assert "Telegram, not this app" in w.pace["announce"]["count"].toolTip()


def test_flood_during_a_send_lowers_the_limit_in_the_window(win, storage):
    """End to end in demo: PEER_FLOOD from the service stops the send, lowers the limit, locks sending."""
    w, svc = win
    from tgbroadcast.sender import PeerFlood
    real = svc.send
    calls = {"n": 0}

    async def flaky(contact, text, attachment_path="", attachment_kind=""):
        calls["n"] += 1
        if calls["n"] == 4:
            raise PeerFlood()
        return await real(contact, text, attachment_path, attachment_kind)
    svc.send = flaky
    from tgbroadcast.gui import dialogs
    dialogs.QMessageBox.warning = staticmethod(lambda *a, **k: None)
    w.msg.setPlainText("Hello")
    w.preview_btn.click()
    assert wait_until(lambda: w.active is None, timeout=120)
    assert storage.peer_flood_lockout() is not None
    assert storage.get_int("adaptive_cap") == 10                     # 3 delivered -> minimum 10
    assert "Daily limit lowered to 10" in storage.get_broadcast(storage.list_broadcasts()[0]["id"])["status_detail"]
    assert "lowered to 10" in w.adaptive_status.text()
    assert w.lock_banner.isVisibleTo(w)
    # and the flag log shows what happened
    assert w.flood_table.rowCount() == 1
    cols = [w.flood_table.horizontalHeaderItem(i).text() for i in range(w.flood_table.columnCount())]
    row = {c: w.flood_table.item(0, i).text() for i, c in enumerate(cols)}
    assert row["Sent in run"] == "3" and row["Sent that day"] == "3" and row["Telegram said"] == "PEER_FLOOD"
    assert row["Last delivered to"] and row["Failed on"] and row["Pause"] == "48 h"
    assert "after 3 messages (3 today" in w.flood_summary.text()


# ------------------------------------------------------------------ Telegram flag log
def test_flag_log_table_summary_and_export(win, storage, monkeypatch, tmp_path):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    assert w.flood_table.rowCount() == 0 and w.flood_summary.text() == "No Telegram flags so far."
    fake_sent(storage, 12, utcnow() - timedelta(minutes=95))
    adaptive.record_flood(storage, ctx=adaptive.FloodContext(
        broadcast_id=5, kind=KIND_ANNOUNCEMENT, run_delivered=12, run_started=utcnow() - timedelta(minutes=95),
        last_ok_name="Ann", last_ok_chat_id=101, failed_name="Bob", failed_chat_id=202, error="PEER_FLOOD (x)"))
    w._refresh_protection()
    assert w.flood_table.rowCount() == 1
    assert w.flood_summary.text().startswith("1 flag so far. Last: ") and "after 12 messages (12 today, 1 hr 35 min in)" in w.flood_summary.text()
    cols = [w.flood_table.horizontalHeaderItem(i).text() for i in range(w.flood_table.columnCount())]
    row = {c: w.flood_table.item(0, i).text() for i, c in enumerate(cols)}
    assert row["Type"] == "Announcement" and row["Sent in run"] == "12" and row["Sent that day"] == "12"
    assert row["Last delivered to"] == "Ann (101)" and row["Failed on"] == "Bob (202)"
    assert row["Limit before → after"] == "40 → 10" and row["Pause"] == "48 h" and row["Telegram said"] == "PEER_FLOOD (x)"
    assert "Broadcast #5" in w.flood_table.item(0, 0).toolTip()
    # a second flag goes on top
    adaptive.record_flood(storage, lock=False)
    w._refresh_protection()
    assert w.flood_table.rowCount() == 2 and w.flood_summary.text().startswith("2 flags so far.")
    # export
    out = tmp_path / "log.csv"
    monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "")))
    shown = []
    monkeypatch.setattr(mw, "info_box", lambda parent, title, text: shown.append((title, text)))
    w.flood_export_btn.click()
    assert out.exists() and shown and shown[0][0] == "Exported" and "Saved 2 flags" in shown[0][1]
    assert out.read_text(encoding="utf-8-sig").count("\n") == 3
    # cancelled dialog writes nothing
    out2 = tmp_path / "no.csv"
    monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    w.flood_export_btn.click()
    assert not out2.exists() and len(shown) == 1
