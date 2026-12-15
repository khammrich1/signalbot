"""v1.1.5 GUI: multi-select recipient rows and tick/untick them together."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractItemView  # noqa: E402

from guikit import close_window, make_window  # noqa: E402


@pytest.fixture
def win(storage, monkeypatch):
    w, svc = make_window(storage, monkeypatch)
    yield w, svc
    close_window(w, svc)


def rows(lst):
    return [lst.list.item(i) for i in range(lst.list.count()) if lst.list.item(i).data(Qt.UserRole) is not None]


def highlight(lst, idx):
    lst.list.clearSelection()
    for i in idx:
        rows(lst)[i].setSelected(True)
    lst.list.setCurrentItem(rows(lst)[idx[-1]])
    for i in idx:
        rows(lst)[i].setSelected(True)


def checked(lst):
    return {r.data(Qt.UserRole) for r in rows(lst) if r.checkState() == Qt.Checked}


def test_lists_use_extended_selection(win):
    w, _ = win
    for lst in (w.send_list, w.ask_list):
        assert lst.list.selectionMode() == QAbstractItemView.ExtendedSelection


def test_ctrl_click_and_shift_click_select_rows(win):
    w, _ = win
    lst = w.send_list
    lst.list.clearSelection()
    r = rows(lst)
    QTest.mouseClick(lst.list.viewport(), Qt.LeftButton, Qt.NoModifier, lst.list.visualItemRect(r[0]).center())
    QTest.mouseClick(lst.list.viewport(), Qt.LeftButton, Qt.ControlModifier, lst.list.visualItemRect(r[2]).center())
    assert {lst.list.row(x) for x in lst.list.selectedItems()} >= {0, 2}
    lst.list.clearSelection()
    lst.list.setCurrentRow(0)
    r[0].setSelected(True)
    QTest.mouseClick(lst.list.viewport(), Qt.LeftButton, Qt.ShiftModifier, lst.list.visualItemRect(r[3]).center())
    assert len(lst.list.selectedItems()) == 4


def test_space_ticks_and_unticks_highlighted_rows(win):
    w, _ = win
    lst = w.send_list
    lst.select_all()
    highlight(lst, [1, 2, 3])
    ids = [rows(lst)[i].data(Qt.UserRole) for i in (1, 2, 3)]
    QTest.keyClick(lst.list, Qt.Key_Space)
    assert not set(ids) & lst.selected and not set(ids) & checked(lst)       # all were ticked -> unticked
    QTest.keyClick(lst.list, Qt.Key_Space)
    assert set(ids) <= lst.selected and set(ids) <= checked(lst)
    # mixed: some ticked -> space ticks all of them
    rows(lst)[1].setCheckState(Qt.Unchecked)
    highlight(lst, [1, 2])
    QTest.keyClick(lst.list, Qt.Key_Space)
    assert {rows(lst)[i].data(Qt.UserRole) for i in (1, 2)} <= lst.selected


def test_ctrl_a_highlights_all_visible_rows(win):
    w, _ = win
    lst = w.send_list
    lst.list.clearSelection()
    QTest.keyClick(lst.list, Qt.Key_A, Qt.ControlModifier)
    assert len(lst.list.selectedItems()) == len(rows(lst)) > 5


def test_ticking_checkbox_of_highlighted_row_applies_to_whole_selection(win):
    w, _ = win
    lst = w.send_list
    lst.select_all()
    highlight(lst, [0, 1, 2])
    ids = [rows(lst)[i].data(Qt.UserRole) for i in (0, 1, 2)]
    rows(lst)[1].setCheckState(Qt.Unchecked)          # user unticks one highlighted row
    assert not set(ids) & lst.selected
    assert all(rows(lst)[i].checkState() == Qt.Unchecked for i in (0, 1, 2))
    highlight(lst, [0, 1, 2])
    rows(lst)[2].setCheckState(Qt.Checked)
    assert set(ids) <= lst.selected
    # a row that is NOT highlighted only changes itself
    lst.list.clearSelection()
    rows(lst)[4].setCheckState(Qt.Unchecked)
    assert rows(lst)[4].data(Qt.UserRole) not in lst.selected
    assert rows(lst)[5].data(Qt.UserRole) in lst.selected


def test_menu_actions_and_visible_only(win):
    w, _ = win
    lst = w.send_list
    lst.select_all()
    highlight(lst, [0, 1])
    ids = [rows(lst)[i].data(Qt.UserRole) for i in (0, 1)]
    lst.set_highlighted(False)
    assert not set(ids) & lst.selected
    lst.set_highlighted(True)
    assert set(ids) <= lst.selected
    lst._set_all(False)
    assert lst.selected == set()
    lst._set_all(True)
    assert len(lst.selected) == len(rows(lst))
    # search narrows "visible": tick all visible only touches the matching rows
    lst._set_all(False)
    name = rows(lst)[0].text().split("  ")[0].strip()
    lst.search.setText(name)
    vis = {r.data(Qt.UserRole) for r in rows(lst)}
    assert 0 < len(vis) < 20
    lst._set_all(True)
    assert lst.selected == vis
    lst.search.setText("")


def test_opted_out_rows_stay_unselectable_and_unticked(win, storage):
    w, _ = win
    lst = w.send_list
    victim = storage.open_chats()[0]
    storage.mark_opted_out(victim.id, reason="test")
    w.refresh_send_list()
    grey = [lst.list.item(i) for i in range(lst.list.count()) if lst.list.item(i).data(Qt.UserRole) is None]
    assert grey and all(not (g.flags() & Qt.ItemIsSelectable) and not (g.flags() & Qt.ItemIsUserCheckable)
                        for g in grey)
    lst.highlight_all_visible()
    assert all(not g.isSelected() for g in grey)
    lst.set_highlighted(True)
    lst._set_all(True)
    assert victim.id not in lst.selected and victim.id not in lst.selected_ids()


def test_counts_and_estimates_update_after_bulk_change(win):
    w, _ = win
    lst = w.send_list
    lst.select_all()
    before = lst.count.text()
    highlight(lst, [0, 1, 2])
    est_before = w.send_est.text() if hasattr(w, "send_est") else None
    lst.set_highlighted(False)
    assert lst.count.text() != before and f"<b>{len(lst.selected)}</b>" in lst.count.text()
    if est_before is not None:
        assert w.send_est.text() != est_before or len(lst.selected) == 0
    lst.set_highlighted(True)
    assert lst.count.text() == before
