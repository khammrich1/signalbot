"""v1.1.5 GUI: the 'limit in force' line follows the Settings boxes before Save, and Save confirms visibly."""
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


def test_limit_line_is_labelled_for_both_sections(win):
    w, _ = win
    t = w.adaptive_status.text()
    assert "<b>Announcements:</b>" in t and "<b>Permission requests:</b>" in t
    assert "40 a day" in t and "20 a day" in t
    assert "Not saved yet" not in t


def test_limit_line_updates_live_before_save(win, storage):
    w, _ = win
    w.pace["announce"]["count"].setValue(22)
    t = w.adaptive_status.text()
    assert "22 a day" in t and "Not saved yet" in t
    assert storage.get_int("announce_daily_cap") == 40                  # nothing saved yet
    w.adaptive_chk.setChecked(False)
    t = w.adaptive_status.text()
    assert "Automatic lowering is off. Your daily limit is 22." in t
    w.pace["invite"]["count"].setValue(15)
    assert "Your daily limit is 15." in w.adaptive_status.text()


def test_save_confirms_visibly_and_clears_the_pending_note(win, storage):
    w, _ = win
    assert w.settings_saved_lbl.text() == ""
    w.pace["announce"]["count"].setValue(22)
    w.adaptive_chk.setChecked(False)
    w._save_settings()
    assert storage.get_int("announce_daily_cap") == 22 and not storage.get_bool("adaptive_enabled")
    assert w.settings_saved_lbl.text().startswith("✔ Settings saved at")
    assert w.statusBar().currentMessage() == "Settings saved."
    t = w.adaptive_status.text()
    assert "Not saved yet" not in t and "Your daily limit is 22." in t
    # changing something again hides the old confirmation
    w.pace["announce"]["count"].setValue(25)
    assert w.settings_saved_lbl.text() == "" and "Not saved yet" in w.adaptive_status.text()
