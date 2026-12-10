"""Headless GUI end-to-end test using the offline demo service (sends nothing)."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402


def wait_until(cond, timeout=60):
    app = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def win(storage, monkeypatch):
    app = QApplication.instance() or QApplication([])
    from tgbroadcast.demo_service import DemoTelegramService
    from tgbroadcast.gui import main_window as mw
    # Auto-confirm the preview dialog and silence message boxes
    monkeypatch.setattr(mw.PreviewDialog, "exec", lambda self: (self.chk.setChecked(True), 1)[1])
    monkeypatch.setattr(mw, "info_box", lambda *a, **k: None)
    monkeypatch.setattr(mw, "error_box", lambda *a, **k: (_ for _ in ()).throw(AssertionError(a[2])))
    svc = DemoTelegramService(storage, fail_rate=0.0)
    w = mw.MainWindow(storage, svc, demo=True)
    w.show()
    w.start()
    assert wait_until(lambda: len(storage.list_contacts()) == 20)
    yield w, svc
    w.active = None
    w.close()
    svc.worker.stop()


def test_default_is_all_open_chats_preselected(win, storage):
    w, svc = win
    # no consent needed: every open chat is listed and selected by default
    assert w.send_list.list.count() == 20
    assert len(w.send_list.selected) == 20
    assert "20 open chats" in w.counts_lbl.text()


def test_stale_filter_and_opted_out_left_out_end_to_end(win, storage, tmp_path):
    from tgbroadcast.filters import F_NO_REPLY
    w, svc = win
    contacts = storage.list_contacts()
    victim = next(c for c in contacts if c.first_name == "Priya")   # no reply for 120 d in demo data
    storage.mark_opted_out(victim.id, "STOP")
    w.refresh_all()
    # filter: they haven't replied in 60 days
    w.filter_combo.setCurrentIndex(w.filter_combo.findData(F_NO_REPLY))
    w.days_combo.setCurrentText("60")
    shown = w.send_list.ordered_selection()
    assert w.days_combo.isVisible() or w.days_combo.isVisibleTo(w)
    names = {storage.get_contact(i).first_name for i in shown}
    assert names == {"Luis", "Maya", "Noah", "Olivia", "Quinn", "Rosa", "Sam", "Tara"}
    assert w.send_list.left_out_ids() == [victim.id]          # shown greyed out, not selectable
    assert "opted out" in w.send_list.count.text()
    img = tmp_path / "sale.png"
    from PySide6.QtGui import QImage, QColor
    q = QImage(40, 40, QImage.Format_RGB32); q.fill(QColor("red")); q.save(str(img))
    w.attachment = str(img)
    w.msg.setPlainText("Hi {first_name}, haven't heard from you in a while. 20% off this week!")
    w.preview_btn.click()
    assert w.active is not None
    assert wait_until(lambda: w.active is None, timeout=120)
    b = storage.list_broadcasts()[0]
    assert b["status"] == "completed" and b["sent"] == 8 and b["attachment_kind"] == "image"
    assert storage.delivery_status(b["id"], victim.id) == "skipped"   # listed as left out
    sent_to = {storage.get_contact(cid).first_name for cid, _ in svc.sent}
    assert sent_to == names and "Priya" not in sent_to
    assert all(t.startswith("Hi ") and "Reply STOP to unsubscribe." in t for _, t in svc.sent)
    # same message again within 7 days -> duplicates skipped
    q2 = storage.check_recipients("announcement", b["text"], shown, b["attachment_path"])
    assert q2[0] == []
    assert w.hist.rowCount() == 1


def test_cancelling_preview_sends_nothing(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, svc = win
    monkeypatch.setattr(mw.PreviewDialog, "exec", lambda self: 0)   # user clicks "Back to edit"
    w.msg.setPlainText("Sale!")
    w.preview_btn.click()
    assert w.active is None and storage.list_broadcasts() == [] and svc.sent == []


def test_invite_flow_and_yes_reply(win, storage):
    from tgbroadcast.consent import process_reply
    w, svc = win
    assert w.ask_list.list.count() == 20
    w.ask_list.select_ids([c.id for c in storage.invite_candidates()[:3]])
    w._preview_invites()
    assert wait_until(lambda: w.active is None, timeout=90)
    invited = [c for c in storage.list_contacts() if c.invited_at]
    assert len(invited) == 3
    assert process_reply(storage, invited[0].id, "YES") == "subscribed"
    assert process_reply(storage, invited[1].id, "STOP") == "opted_out"
    w.refresh_all()
    assert w.ask_list.list.count() == 17       # asked people never offered again
    assert w.send_list.list.count() == 20      # 19 open chats + 1 greyed-out opted-out row
    assert len(w.send_list.left_out_ids()) == 1
