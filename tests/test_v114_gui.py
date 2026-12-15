"""v1.1.4 GUI: the 'Send over (hours)' box accepts 24."""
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


def test_hours_spin_goes_to_24_and_stops_there(win, storage):
    w, _ = win
    for p in ("announce", "invite"):
        h = w.pace[p]["hours"]
        assert (h.minimum(), h.maximum(), h.value()) == (1, 24, 8)
        h.setValue(24)
        assert h.value() == 24
        h.setValue(30)
        assert h.value() == 24                       # typing more is held at 24
        assert "1 to 24" in h.toolTip()


def test_readout_and_estimate_at_24_hours(win, storage):
    w, _ = win
    pc = w.pace["announce"]
    pc["count"].setValue(40)
    pc["hours"].setValue(24)
    assert pc["readout"].text() == "About 1 message every 26–44 min, break every 20, done in ~24 hr"
    assert not pc["warn"].isVisibleTo(w.tabs.widget(4))
    w._save_settings()
    assert storage.get_int("announce_window_hours") == 24
    w.demo = False                                   # real mode uses the automatic plan
    assert w._estimate("announcement", 40) == "Estimated send time: ~24 hr (40 selected)"
    pc["count"].setValue(700)                        # too many even for 24 hours: floor warning
    assert pc["warn"].isVisibleTo(w.tabs.widget(4)) and "24 hr" in pc["warn"].text()
