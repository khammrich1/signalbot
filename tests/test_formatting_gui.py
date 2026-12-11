"""Headless GUI tests for the formatting buttons (offline demo service, sends nothing)."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tgbroadcast import formatting as fmt  # noqa: E402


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


def select(editor, start, end):
    c = editor.textCursor()
    c.setPosition(start)
    c.setPosition(end, QTextCursor.KeepAnchor)
    editor.setTextCursor(c)


def move_end(editor):
    c = editor.textCursor()
    c.clearSelection()
    c.movePosition(QTextCursor.End)
    editor.setTextCursor(c)


def test_toolbar_buttons_exist_on_send_and_ask_tabs(win):
    w, _ = win
    for bar in (w.fmt_bar, w.invite_fmt_bar):
        assert [b.text() for b in bar.buttons.values()] == ["Bold", "Italic", "Underline", "Strikethrough"]
        assert bar.clear_btn.text() == "Clear formatting"
        assert all(b.focusPolicy().name == "NoFocus" for b in bar.buttons.values())


def test_plain_message_round_trips_through_editor(win):
    w, _ = win
    t = "Hi {first_name}, <b>x</b> & <3 **sale** _a_ $5\nsecond line"
    w.msg.setPlainText(t)
    assert w.msg.stored_text() == t
    w.msg.set_stored_text(t)
    assert w.msg.stored_text() == t and w.msg.toPlainText() == t


def test_buttons_format_selection_and_toggle_off(win):
    w, _ = win
    w.msg.setPlainText("Big sale today")
    select(w.msg, 0, 3)
    w.fmt_bar.buttons["b"].click()
    assert w.msg.stored_text() == fmt.FORMAT_PREFIX + "<b>Big</b> sale today"
    assert w.fmt_bar.buttons["b"].isChecked()
    select(w.msg, 4, 8)
    w.fmt_bar.buttons["i"].click()
    select(w.msg, 9, 14)
    w.fmt_bar.buttons["u"].click()
    assert w.msg.stored_text() == fmt.FORMAT_PREFIX + "<b>Big</b> <i>sale</i> <u>today</u>"
    select(w.msg, 0, 3)
    w.fmt_bar.buttons["b"].click()          # toggle bold off again
    assert fmt.plain_text(w.msg.stored_text()) == "Big sale today"
    assert ("b", 0, 3) not in fmt.to_plain_and_spans(w.msg.stored_text())[1]


def test_strikethrough_clear_formatting_and_reload(win):
    w, _ = win
    w.msg.setPlainText("was $20 now $10")
    select(w.msg, 4, 7)
    w.fmt_bar.buttons["s"].click()
    select(w.msg, 12, 15)
    w.fmt_bar.buttons["b"].click()
    st = w.msg.stored_text()
    assert st == fmt.FORMAT_PREFIX + "was <s>$20</s> now <b>$10</b>"
    # reload keeps formatting (History -> Send again)
    w.msg.set_stored_text(st)
    assert w.msg.stored_text() == st
    move_end(w.msg)
    w.fmt_bar.clear_btn.click()             # nothing selected -> whole message
    assert w.msg.stored_text() == "was $20 now $10"


def test_typing_after_bold_button_without_selection(win):
    w, _ = win
    w.msg.setPlainText("Hello ")
    move_end(w.msg)
    w.fmt_bar.buttons["b"].click()
    w.msg.insertPlainText("world")
    assert w.msg.stored_text() == fmt.FORMAT_PREFIX + "Hello <b>world</b>"
    w.msg.clear()
    w.msg.insertPlainText("plain again")
    assert w.msg.stored_text() == "plain again"   # clearing resets bold typing mode


def test_formatted_send_end_to_end_demo_preview_history_reuse(win, storage, monkeypatch):
    from tgbroadcast.gui import dialogs
    w, svc = win
    w.footer_chk.setChecked(True)
    w.msg.setPlainText("Hi {first_name}! Big sale <3 & more\n\nold price")
    select(w.msg, 17, 25)                   # "Big sale"
    w.fmt_bar.buttons["b"].click()
    text = w.msg.toPlainText()
    i = text.index("old price")
    select(w.msg, i, i + len("old price"))
    w.fmt_bar.buttons["s"].click()
    move_end(w.msg)
    assert "/" in w.char_lbl.text()
    assert w.char_lbl.text().startswith(str(len(text) + len("\n\nReply STOP to unsubscribe.")))

    seen = {}
    real_exec = dialogs.PreviewDialog.exec

    def capture(self):
        seen["html"] = self.findChild(dialogs.QTextBrowser).toHtml()
        seen["plain"] = self.findChild(dialogs.QTextBrowser).toPlainText()
        return (self.chk.setChecked(True), 1)[1]
    monkeypatch.setattr(dialogs.PreviewDialog, "exec", capture)
    w.preview_btn.click()
    assert w.active is not None
    assert wait_until(lambda: w.active is None, timeout=120)

    assert len(svc.sent) == 20
    for (cid, t), spans in zip(svc.sent, svc.sent_formatting):
        first = storage.get_contact(cid).first_name
        assert t == f"Hi {first}! Big sale <3 & more\n\nold price\n\nReply STOP to unsubscribe."
        styles = {s for s, _, _ in spans}
        assert styles == {"b", "s"}
        b = next(sp for sp in spans if sp[0] == "b")
        assert t[b[1]:b[1] + b[2]] == "Big sale"
    # preview shows rendered formatting, not tags
    assert "Big sale" in seen["plain"] and "<b>" not in seen["plain"]
    assert "font-weight:700" in seen["html"] or "font-weight:bold" in seen["html"]
    b = storage.list_broadcasts()[0]
    assert fmt.is_formatted(b["text"]) and b["status"] == "completed"
    assert w.hist.item(0, 2).text().startswith("Hi {first_name}! Big sale")

    # Send again: formatting comes back into the editor, footer removed
    w.hist.selectRow(0)
    w._hist_reuse()
    assert fmt.plain_text(w.msg.stored_text()) == "Hi {first_name}! Big sale <3 & more\n\nold price"
    assert {s for s, _, _ in fmt.to_plain_and_spans(w.msg.stored_text())[1]} == {"b", "s"}


def test_preview_dialog_renders_formatting_and_escapes(storage):
    from tgbroadcast.gui.dialogs import PreviewDialog, QTextBrowser
    QApplication.instance() or QApplication([])
    cid = storage.upsert_telegram_contact(5, "<Ann> & Co")
    sample = storage.get_contact(cid)
    st = fmt.runs_to_stored([("Hi ", ()), ("{first_name}", ("b",)), (" <i>x</i>", ("i",))])
    d = PreviewDialog(None, "announcement", st, "", "", sample, 1, [], "", {})
    tb = d.findChild(QTextBrowser)
    assert tb.toPlainText() == "Hi <Ann> & Co <i>x</i>"
    d2 = PreviewDialog(None, "announcement", "a < b & **c**", "", "", sample, 1, [], "", {})
    assert d2.findChild(QTextBrowser).toPlainText() == "a < b & **c**"


def test_formatted_invite_flow(win, storage):
    w, svc = win
    w.invite_text.setPlainText("Hi {first_name}, want updates? Reply YES or STOP. <b>ok</b>")
    select(w.invite_text, 0, 2)
    w.invite_fmt_bar.buttons["b"].click()
    w.ask_list.select_ids([c.id for c in storage.invite_candidates()[:2]])
    w._preview_invites()
    assert wait_until(lambda: w.active is None, timeout=90)
    assert len(svc.sent) == 2
    assert all(t.endswith("Reply YES or STOP. <b>ok</b>") for _, t in svc.sent)
    assert all(spans == [("b", 0, 2)] for spans in svc.sent_formatting)
