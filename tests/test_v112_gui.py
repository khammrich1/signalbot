"""v1.1.2 GUI: emoji picker, Monospace button, Font menu, time estimates, History auto-select."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from guikit import close_window, make_window, wait_until  # noqa: E402
from tgbroadcast import formatting as fmt  # noqa: E402
from tgbroadcast import unicode_fonts as uf  # noqa: E402

P = fmt.FORMAT_PREFIX


@pytest.fixture
def win(storage, monkeypatch):
    w, svc = make_window(storage, monkeypatch)
    yield w, svc
    close_window(w, svc)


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


def select_all(editor):
    c = editor.textCursor()
    c.select(QTextCursor.Document)
    editor.setTextCursor(c)


# ------------------------------------------------------------------ emoji
def test_emoji_picker_has_categories_on_both_tabs(win):
    w, _ = win
    for bar in (w.fmt_bar, w.invite_fmt_bar):
        pop = bar.emoji_popup
        titles = [pop.tabs.tabText(i).replace("&&", "&") for i in range(pop.tabs.count())]   # && = literal &
        assert titles == ["Popular", "Announcements", "Business & money", "Celebration",
                          "Arrows & symbols", "Faces & people"]
        assert len(pop.buttons) >= 150
        assert bar.emoji_btn.menu() is pop


def test_emoji_inserted_at_cursor_keeps_formatting(win):
    w, _ = win
    w.msg.setPlainText("Big sale")
    select(w.msg, 0, 3)
    w.fmt_bar.buttons["b"].click()
    move_end(w.msg)
    fire = next(b for b in w.fmt_bar.emoji_popup.buttons if b.text() == "🔥")
    fire.click()
    assert w.msg.toPlainText() == "Big sale🔥"
    # inserted in the middle, inside the bold word -> stays bold
    c = w.msg.textCursor(); c.setPosition(1); w.msg.setTextCursor(c)
    w.msg.insert_emoji("😀")
    assert w.msg.toPlainText() == "B😀ig sale🔥"
    spans = fmt.to_plain_and_spans(w.msg.stored_text())[1]
    assert ("b", 0, 5) in spans          # B + 😀 (2 UTF-16 units) + ig
    # replacing a selection
    select(w.msg, 0, 1)
    w.msg.insert_emoji("🎉")
    assert w.msg.toPlainText().startswith("🎉😀ig")


def test_emoji_on_ask_tab(win):
    w, _ = win
    w.invite_text.setPlainText("Hi")
    move_end(w.invite_text)
    w.invite_fmt_bar.emoji_popup.buttons[0].click()
    assert w.invite_text.toPlainText() == "Hi😀"


# ------------------------------------------------------------------ monospace
def test_monospace_button_and_reload(win):
    w, _ = win
    w.msg.setPlainText("😀 Use code SAVE20 today")
    text = w.msg.toPlainText()
    i = len(text[:text.index("SAVE20")].encode("utf-16-le")) // 2
    select(w.msg, i, i + 6)
    w.fmt_bar.buttons["tt"].click()
    assert w.fmt_bar.buttons["tt"].isChecked()
    st = w.msg.stored_text()
    assert st == P + "😀 Use code <tt>SAVE20</tt> today"
    assert fmt.to_plain_and_spans(st)[1] == [("tt", 12, 6)]   # 😀 = 2 UTF-16 units
    w.msg.set_stored_text(st)
    assert w.msg.stored_text() == st
    select(w.msg, i, i + 6)
    w.fmt_bar.buttons["tt"].click()          # toggle off
    assert w.msg.stored_text() == "😀 Use code SAVE20 today"


# ------------------------------------------------------------------ fonts
def test_font_menu_styles_selection_and_normal_resets(win):
    w, _ = win
    bar = w.fmt_bar
    assert [a.text().split("    ")[0] for a in bar.font_actions.values()] == [lbl for _, lbl in uf.FONTS]
    w.msg.setPlainText("Big sale today")
    select(w.msg, 4, 8)
    bar.font_actions["script"].trigger()
    assert w.msg.toPlainText() == "Big 𝓼𝓪𝓵𝓮 today"
    select_all(w.msg)
    bar.font_actions["sans_bold"].trigger()      # whole message, switching fonts
    assert w.msg.toPlainText() == uf.apply_font("Big sale today", "sans_bold")
    bar.font_actions["normal"].trigger()
    assert w.msg.toPlainText() == "Big sale today"


def test_font_keeps_bold_and_first_name(win):
    w, _ = win
    w.msg.setPlainText("Hi {first_name}, sale 😀")
    select(w.msg, 0, 2)
    w.fmt_bar.buttons["b"].click()
    select_all(w.msg)
    w.fmt_bar.font_actions["serif_bold"].trigger()
    st = w.msg.stored_text()
    assert fmt.plain_text(st) == "𝐇𝐢 {first_name}, 𝐬𝐚𝐥𝐞 😀"
    assert fmt.to_plain_and_spans(st)[1] == [("b", 0, 4)]
    # selection that cuts through {first_name}: placeholder stays intact
    w.msg.setPlainText("Hi {first_name}!")
    select(w.msg, 0, 6)
    w.fmt_bar.font_actions["double_struck"].trigger()
    assert w.msg.toPlainText() == "ℍ𝕚 {first_name}!"


def test_clear_formatting_also_resets_unicode_fonts(win):
    w, _ = win
    w.msg.setPlainText("Sale {first_name}")
    select(w.msg, 0, 4)
    w.fmt_bar.buttons["i"].click()
    select_all(w.msg)
    w.fmt_bar.font_actions["script"].trigger()
    assert w.msg.stored_text() != "Sale {first_name}"
    move_end(w.msg)
    w.fmt_bar.clear_btn.click()
    assert w.msg.stored_text() == "Sale {first_name}"


# ------------------------------------------------------------------ estimates
def test_estimate_labels_on_send_and_ask_tabs_update_with_selection(win, storage):
    w, _ = win
    assert w.send_est.text().startswith("Estimated send time: ~") and w.send_est.text().endswith("(20 selected)")
    w.send_list.select_ids([])
    assert w.send_est.text() == "Estimated send time: —"
    ids = [c.id for c in storage.open_chats()]
    w.send_list.select_ids(ids[:5])
    assert w.send_est.text().endswith("(5 selected)")
    assert w.ask_est.text().startswith("Estimated send time:")
    w.ask_list.select_ids([])
    assert w.ask_est.text() == "Estimated send time: —"


def test_estimate_updates_when_settings_change(win, storage):
    w, _ = win
    before = w.send_est.text()
    # demo mode uses short fixed waits, so change the daily limit (used in demo too)
    storage.set_setting("announce_daily_cap", 5)
    w._update_estimates()
    assert w.send_est.text() != before and "5/day limit" in w.send_est.text()
    storage.set_setting("announce_daily_cap", 5)
    w._update_estimates()
    assert "days total" in w.send_est.text() and "5/day limit" in w.send_est.text()


def test_preview_dialog_shows_estimate(win, storage, monkeypatch):
    from tgbroadcast.gui import dialogs
    w, _ = win
    seen = {}

    def capture(self):
        seen["est"] = self.estimate.text()
        return 0
    monkeypatch.setattr(dialogs.PreviewDialog, "exec", capture)
    w.msg.setPlainText("Hello")
    w.preview_btn.click()
    assert seen["est"].startswith("Estimated send time: ~") and seen["est"].endswith("(20 queued)")


def test_progress_window_remaining_time_and_pause(win, storage):
    w, svc = win
    w.msg.setPlainText("Hello everyone")
    w.preview_btn.click()
    assert w.active is not None
    pw = w.active["window"]
    assert pw.eta.text().startswith("Est. time remaining:")
    pw._toggle_pause()
    assert pw.eta.text().endswith("(paused)")
    frozen = pw.eta.text()
    pw._tick()
    assert pw.eta.text() == frozen
    pw._toggle_pause()
    assert "(paused)" not in pw.eta.text()
    assert wait_until(lambda: w.active is None, timeout=120)
    assert pw.eta.text() == "Est. time remaining: —"


# ------------------------------------------------------------------ history
def test_history_autoselects_newest_row_and_new_message(win, storage, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    assert w._hist_selected() is None          # empty table: nothing to select
    w.msg.setPlainText("One")
    w.preview_btn.click()
    assert wait_until(lambda: w.active is None, timeout=120)
    w.refresh_history()
    assert w.hist.rowCount() == 1 and w.hist.currentRow() == 0
    assert w._hist_selected() == storage.list_broadcasts()[0]["id"]


def test_history_fallback_message_text(win, monkeypatch):
    from tgbroadcast.gui import main_window as mw
    w, _ = win
    msgs = []
    monkeypatch.setattr(mw, "info_box", lambda parent, title, text: msgs.append(text))
    w.hist.clearSelection()
    w.hist.setCurrentCell(-1, -1)
    assert w._hist_selected() is None
    assert msgs == ["Click one of the rows in the table above to highlight it first."]
