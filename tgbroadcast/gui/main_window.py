"""Main window. Workflow: type message -> pick people -> Preview -> Send."""
from __future__ import annotations

import html
import logging
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from .. import formatting as fmt
from ..csv_io import backup_network, export_csv, import_csv
from ..filters import DAY_PRESETS, F_ALL, FILTERS, NEEDS_DAYS, age, apply_filter
from .. import hotcold
from ..paths import app_dir, attachments_dir, backups_dir, log_dir
from ..sender import MAX_TEXT, BroadcastRunner
from .. import adaptive, pacing
from ..sorting import DEFAULT_SORT, SORT_OPTIONS, sort_contacts
from ..storage import (B_PAUSED, B_WAITING_CAP, DEFAULT_SETTINGS, KIND_ANNOUNCEMENT, KIND_INVITE,
                       STATUS_NONE, STATUS_OPTED_OUT, STATUS_SUBSCRIBED, Storage, parse_iso, utcnow)
from ..throttle import Throttle, ThrottlePolicy, estimate_label, human_duration
from .common import (BROADCAST_LABELS, STATUS_LABELS, Bridge, ask, attachment_kind, error_box, info_box,
                     local_time, run_async)
from .editor import MessageEditor, editor_with_toolbar
from .dialogs import ConsentDialog, ContactEditDialog, DetailsDialog, LoginDialog, PreviewDialog, ProgressWindow

log = logging.getLogger("tgb.gui")

AUTO_RESUME_MS = 5 * 60 * 1000
BACKUP_REMIND_DAYS = 7


def open_folder(path: Path):
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # noqa
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    except Exception as e:
        log.warning("open folder failed: %s", e)


def _strip_stored_suffix(stored: str, n: int) -> str:
    """Remove the last n characters of visible text from formatted stored text (keeps formatting)."""
    runs = fmt.stored_to_runs(stored)
    out = []
    total = sum(len(t) for t, _ in runs)
    keep = max(0, total - n)
    for text, styles in runs:
        if keep <= 0:
            break
        out.append((text[:keep], styles))
        keep -= len(text)
    return fmt.runs_to_stored(out)


class SortItem(QTableWidgetItem):
    """Table cell that can sort by a hidden numeric key (e.g. real age instead of '3 wk')."""
    KEY = Qt.UserRole + 1

    def __lt__(self, other):
        a, b = self.data(self.KEY), other.data(self.KEY)
        if a is not None and b is not None:
            return a < b
        return self.text().lower() < other.text().lower()


class SelectList(QListWidget):
    """Recipient list with standard multi-selection (Ctrl+click, Shift+click, Ctrl+A).

    Space ticks/unticks every highlighted row. Right-click offers tick/untick actions.
    """

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Space and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            self.owner.toggle_highlighted()
            e.accept()
            return
        if e.key() == Qt.Key_A and e.modifiers() & Qt.ControlModifier:
            self.owner.highlight_all_visible()
            e.accept()
            return
        super().keyPressEvent(e)

    def _menu(self, pos):
        it = self.itemAt(pos)
        if it is not None and not it.isSelected() and it.flags() & Qt.ItemIsSelectable:
            self.setCurrentItem(it)          # right-click on an unhighlighted row: act on that row
        menu = QMenu(self)
        menu.addAction("Tick selected", lambda: self.owner.set_highlighted(True))
        menu.addAction("Untick selected", lambda: self.owner.set_highlighted(False))
        menu.addSeparator()
        menu.addAction("Tick all visible", lambda: self.owner._set_all(True))
        menu.addAction("Untick all visible", lambda: self.owner._set_all(False))
        menu.exec(self.viewport().mapToGlobal(pos))


class CheckList(QWidget):
    """Searchable checkable list of contacts; remembers checks across filtering.

    `disabled` rows (e.g. opted out) are shown greyed out and can never be ticked.
    """

    def __init__(self, empty_hint: str):
        super().__init__()
        self.selected: set[int] = set()
        self.sort_key = DEFAULT_SORT
        self._raw_contacts: list = []
        self._raw_disabled: list = []
        self._contacts = []
        self._disabled: list[tuple] = []   # (contact, reason)
        self.label_fn = lambda c: c.display_name + (f"   @{c.username}" if c.username else "")
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText("🔍 Search name or @username")
        self.search.textChanged.connect(self._fill)
        self.all_btn = QPushButton("Select all"); self.all_btn.clicked.connect(lambda: self._set_all(True))
        self.none_btn = QPushButton("Clear"); self.none_btn.clicked.connect(lambda: self._set_all(False))
        self.none_btn.setToolTip("Unticks everyone in this list (also people hidden by the search box).")
        top.addWidget(self.search, 1); top.addWidget(self.all_btn); top.addWidget(self.none_btn)
        lay.addLayout(top)
        self.list = SelectList(self); self.list.itemChanged.connect(self._changed)
        self._applying = False
        lay.addWidget(self.list, 1)
        self.count = QLabel(""); self.count.setObjectName("hint"); self.count.setWordWrap(True)
        self.empty = QLabel(empty_hint); self.empty.setWordWrap(True); self.empty.setObjectName("banner")
        lay.addWidget(self.empty); lay.addWidget(self.count)
        self.on_change = lambda: None

    def set_contacts(self, contacts, disabled=()):
        self._raw_contacts, self._raw_disabled = list(contacts), list(disabled)
        self._apply_sort(contacts, disabled)

    def set_sort(self, key: str):
        """Change the sort order (keeps who is ticked; changes the order they are sent in)."""
        self.sort_key = key or DEFAULT_SORT
        self._apply_sort(self._raw_contacts, self._raw_disabled)

    def _apply_sort(self, contacts, disabled=()):
        self._contacts = sort_contacts(contacts, self.sort_key)
        reasons = {c.id: r for c, r in disabled}
        self._disabled = [(c, reasons[c.id]) for c in sort_contacts([c for c, _ in disabled], self.sort_key)]
        ids = {c.id for c in self._contacts}
        self.selected &= ids
        self.empty.setVisible(not self._contacts and not self._disabled)
        self._fill()

    def _fill(self):
        q = self.search.text().strip().lower().lstrip("@")
        self.list.blockSignals(True)
        self.list.clear()
        for c in self._contacts:
            label = self.label_fn(c)
            if q and q not in label.lower():
                continue
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, c.id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c.id in self.selected else Qt.Unchecked)
            self.list.addItem(it)
        for c, reason in self._disabled:
            label = f"{c.display_name}   ({reason}, left out)"
            if q and q not in label.lower():
                continue
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, None)
            it.setFlags(Qt.NoItemFlags)
            it.setForeground(Qt.gray)
            self.list.addItem(it)
        self.list.blockSignals(False)
        self._update_count()

    def _changed(self, it: QListWidgetItem):
        cid = it.data(Qt.UserRole)
        if cid is None or self._applying:
            return
        on = it.checkState() == Qt.Checked
        rows = [it]
        if it.isSelected():
            # ticking a highlighted row applies to every highlighted row
            rows = [self.list.item(i) for i in range(self.list.count()) if self.list.item(i).isSelected()]
        self._set_rows(rows, on)

    def _set_rows(self, rows, on: bool):
        self._applying = True
        self.list.blockSignals(True)
        try:
            for r in rows:
                cid = r.data(Qt.UserRole)
                if cid is None or not (r.flags() & Qt.ItemIsUserCheckable):
                    continue                      # opted out / left out: never ticked
                r.setCheckState(Qt.Checked if on else Qt.Unchecked)
                (self.selected.add if on else self.selected.discard)(cid)
        finally:
            self.list.blockSignals(False)
            self._applying = False
        self._update_count()

    def highlighted_rows(self) -> list:
        return [self.list.item(i) for i in range(self.list.count())
                if self.list.item(i).isSelected() and self.list.item(i).data(Qt.UserRole) is not None]

    def set_highlighted(self, on: bool):
        rows = self.highlighted_rows()
        if not rows and self.list.currentItem() is not None:
            rows = [self.list.currentItem()]
        self._set_rows(rows, on)

    def toggle_highlighted(self):
        """Space: if every highlighted row is ticked, untick them all; otherwise tick them all."""
        rows = self.highlighted_rows()
        if not rows and self.list.currentItem() is not None:
            rows = [self.list.currentItem()]
        if rows:
            self._set_rows(rows, not all(r.checkState() == Qt.Checked for r in rows))

    def highlight_all_visible(self):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.flags() & Qt.ItemIsSelectable:
                it.setSelected(True)

    def _set_all(self, on: bool):
        if not on and self.search.text():
            # v1.1.6: "Clear" unticks everyone, even people hidden by the search box
            self.selected.clear()
            self.search.clear()          # shows the full list again, all unticked
            return
        for i in range(self.list.count()):  # only the visible (searched) ones
            cid = self.list.item(i).data(Qt.UserRole)
            if cid is None:
                continue
            (self.selected.add if on else self.selected.discard)(cid)
        self._fill()

    def select_all(self):
        self.selected = {c.id for c in self._contacts}
        self._fill()

    def select_ids(self, ids):
        valid = {c.id for c in self._contacts}
        self.selected = set(i for i in ids if i in valid)
        self._fill()

    def ordered_selection(self) -> list[int]:
        """Selected ids in the currently displayed sort order (= the order they are sent in)."""
        return [c.id for c in self._contacts if c.id in self.selected]

    def selected_ids(self) -> list[int]:
        return self.ordered_selection()

    def left_out_ids(self) -> list[int]:
        return [c.id for c, _ in self._disabled]

    def _update_count(self):
        txt = f"<b>{len(self.selected)}</b> selected of {len(self._contacts)} shown"
        if self._disabled:
            txt += f"  ·  {len(self._disabled)} opted out (left out automatically)"
        self.count.setText(txt)
        self.on_change()


class MainWindow(QMainWindow):
    def __init__(self, storage: Storage, service, demo: bool = False):
        super().__init__()
        self.storage, self.service, self.demo = storage, service, demo
        self.bridge = Bridge()
        self.active: Optional[dict] = None   # {"runner","window","bid","kind"}
        self.attachment = ""
        self.setWindowTitle(f"{APP_NAME} {__version__}" + ("  [DEMO MODE, nothing is sent]" if demo else ""))
        self.resize(1080, 720)
        self.service.set_reply_callback(lambda res, name: self.bridge.call.emit(lambda: self._on_reply(res, name)))

        central = QWidget(); root = QVBoxLayout(central)
        # header
        hdr = QHBoxLayout()
        self.account_lbl = QLabel("Not connected"); self.account_lbl.setObjectName("h1")
        self.counts_lbl = QLabel(""); self.counts_lbl.setObjectName("hint")
        self.backup_btn = QPushButton("💾 Backup my network"); self.backup_btn.clicked.connect(self.backup_now)
        hdr.addWidget(self.account_lbl); hdr.addSpacing(16); hdr.addWidget(self.counts_lbl, 1); hdr.addWidget(self.backup_btn)
        root.addLayout(hdr)
        self.lock_banner = QLabel(""); self.lock_banner.setObjectName("bad"); self.lock_banner.setWordWrap(True)
        self.backup_banner = QLabel(""); self.backup_banner.setObjectName("banner"); self.backup_banner.setWordWrap(True)
        root.addWidget(self.lock_banner); root.addWidget(self.backup_banner)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_send_tab(), "✉ Send announcement")
        self.tabs.addTab(self._build_ask_tab(), "🙋 Ask for permission")
        self.tabs.addTab(self._build_people_tab(), "👥 People")
        self.tabs.addTab(self._build_history_tab(), "🕘 History")
        self.tabs.addTab(self._build_settings_tab(), "⚙ Settings")
        self._saved_snapshot = self._settings_snapshot()
        self._last_tab = self.tabs.currentIndex()
        self.tabs.currentChanged.connect(self._tab_changed)
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        m = self.menuBar().addMenu("&Help")
        for label, fn in [("Open user guide (online docs folder)", self._open_docs),
                          ("Open log folder", lambda: open_folder(log_dir())),
                          ("Open data folder", lambda: open_folder(app_dir()))]:
            a = QAction(label, self); a.triggered.connect(fn); m.addAction(a)

        self.timer = QTimer(self); self.timer.timeout.connect(self._auto_resume); self.timer.start(AUTO_RESUME_MS)
        n = self.storage.mark_interrupted_as_paused()
        if n:
            log.info("%d broadcast(s) were interrupted; marked paused", n)
        self.refresh_all()

    # ================================================================== startup / login
    def start(self):
        self.statusBar().showMessage("Connecting to Telegram…")
        if not self.service.has_saved_credentials():
            self._login(); return

        def ok(authorized):
            if authorized:
                self._after_login()
            else:
                self._login()
        run_async(self.bridge, self.service, self.service.connect(), ok, lambda e: self._connect_failed(e))

    def _connect_failed(self, e):
        self.statusBar().showMessage("Not connected")
        if ask(self, "Can't connect", f"Couldn't connect to Telegram ({type(e).__name__}: {e}).\n\n"
               "Check your internet connection. Try logging in again?"):
            self._login()

    def _login(self):
        dlg = LoginDialog(self, self.service, self.bridge)
        if dlg.exec():
            self._after_login()
        else:
            self.statusBar().showMessage("Not connected. Use Settings → Log in to connect.")

    def _after_login(self):
        run_async(self.bridge, self.service, self.service.me_name(),
                  lambda name: self.account_lbl.setText(f"📨 {name}"))
        self.sync_from_telegram(initial=True)

    def sync_from_telegram(self, initial: bool = False):
        self.statusBar().showMessage("Loading your Telegram chats…")

        def ok(r):
            msg = f"Loaded {r.get('open', 0)} open chats ({r['added']} new)."
            extra = []
            if r.get("opted_out"):
                extra.append(f"{r['opted_out']} replied STOP")
            if r.get("subscribed"):
                extra.append(f"{r['subscribed']} replied YES")
            if r.get("declined"):
                extra.append(f"{r['declined']} said no")
            if extra:
                msg += " Since last time: " + ", ".join(extra) + "."
            self.statusBar().showMessage(msg, 15000)
            self.refresh_all()
            if initial:
                self._startup_checks()
        prog = lambda t: self.bridge.call.emit(lambda: self.statusBar().showMessage(t))  # noqa: E731
        run_async(self.bridge, self.service, self.service.sync_dialogs(progress=prog), ok,
                  lambda e: (self.statusBar().showMessage(f"Couldn't load chats: {e}"),
                             error_box(self, "Couldn't load chats", f"{type(e).__name__}: {e}")))

    def _startup_checks(self):
        self._auto_resume()
        paused = [b for b in self.storage.resumable_broadcasts() if b["status"] == B_PAUSED]
        if paused and not self.active:
            info_box(self, "Unfinished sending",
                     f"You have {len(paused)} unfinished send(s). Open the History tab and click Resume "
                     "to finish them. Nobody will get a message twice.")

    # ================================================================== header / banners
    def refresh_header(self):
        c = self.storage.counts()
        self.counts_lbl.setText(f"💬 {c['open']} open chats   ·   {c[STATUS_OPTED_OUT]} opted out   ·   "
                                f"✓ {c[STATUS_SUBSCRIBED]} said YES")
        lock = self.storage.peer_flood_lockout()
        self.lock_banner.setVisible(bool(lock))
        if lock:
            self.lock_banner.setText(
                f"⛔ Telegram limited this account for sending too many messages. Sending is paused until "
                f"{lock.astimezone():%a %b %d, %I:%M %p}. In Telegram, message @SpamBot to check your account status. "
                "(Settings → Telegram limit protection lets you change this pause.)")
        last = parse_iso(self.storage.get_setting("last_backup_at"))
        due = (c[STATUS_SUBSCRIBED] + c["open"]) > 0 and (last is None or utcnow() - last > timedelta(days=BACKUP_REMIND_DAYS))
        self.backup_banner.setVisible(due)
        if due:
            when = "never" if last is None else f"{(utcnow() - last).days} days ago"
            self.backup_banner.setText(f"💾 Last backup of your network: {when}. Click <b>Backup my network</b> "
                                       "(top right) so you keep everyone's details even if Telegram restricts you.")

    def refresh_all(self):
        try:
            self.refresh_header()
            self.refresh_send_list()
            self.refresh_ask_list()
            self.refresh_people()
            self.refresh_history()
            self._update_estimates()
            self._refresh_protection()
        except Exception:
            log.exception("refresh failed")

    # ================================================================== SEND TAB
    def _build_send_tab(self) -> QWidget:
        w = QWidget(); lay = QVBoxLayout(w)
        split = QSplitter(Qt.Horizontal)

        left = QGroupBox("1. Type your message"); ll = QVBoxLayout(left)
        self.msg = MessageEditor(); self.msg.setPlaceholderText("Type your announcement here…\n\n"
                                                                 "Tip: {first_name} becomes each person's first name.\n"
                                                                 "Tip: select text and click Bold, Italic, Underline or "
                                                                 "Strikethrough.")
        self.msg.textChanged.connect(self._msg_changed)
        msg_box, self.fmt_bar = editor_with_toolbar(self.msg)
        ll.addWidget(msg_box, 1)
        row = QHBoxLayout()
        ins = QPushButton("+ First name"); ins.clicked.connect(lambda: self.msg.insert_plain("{first_name}"))
        att = QPushButton("📎 Add photo / video / file"); att.clicked.connect(self._pick_attachment)
        self.att_lbl = QLabel(""); self.att_rm = QPushButton("Remove"); self.att_rm.clicked.connect(self._clear_attachment)
        self.att_rm.hide()
        row.addWidget(ins); row.addWidget(att); row.addWidget(self.att_lbl, 1); row.addWidget(self.att_rm)
        ll.addLayout(row)
        self.footer_chk = QCheckBox()
        self.footer_chk.setChecked(self.storage.get_bool("append_footer"))
        self.footer_chk.toggled.connect(lambda on: self.storage.set_setting("append_footer", int(on)))
        ll.addWidget(self.footer_chk)
        self.char_lbl = QLabel(""); self.char_lbl.setObjectName("hint"); ll.addWidget(self.char_lbl)
        split.addWidget(left)

        right = QGroupBox("2. Choose who gets it"); rl = QVBoxLayout(right)
        frow = QHBoxLayout()
        self.filter_combo = QComboBox()
        for key, label in FILTERS:
            self.filter_combo.addItem(label, key)
        self.days_combo = QComboBox(); self.days_combo.setEditable(True)
        for d in DAY_PRESETS:
            self.days_combo.addItem(str(d))
        self.days_combo.setCurrentText("30")
        self.days_combo.lineEdit().setMaxLength(4)
        self.days_lbl = QLabel("days")
        self.days_combo.hide(); self.days_lbl.hide()
        self.filter_combo.currentIndexChanged.connect(lambda _: self._filter_changed())
        self.days_combo.currentTextChanged.connect(lambda _: self._filter_changed())
        frow.addWidget(QLabel("Show:")); frow.addWidget(self.filter_combo, 1)
        frow.addWidget(self.days_combo); frow.addWidget(self.days_lbl)
        rl.addLayout(frow)
        hrow = QHBoxLayout()
        self.hotcold_combo = QComboBox(); self.hotcold_combo.setObjectName("send_hotcold")
        for key, label in hotcold.HOTCOLD_OPTIONS:
            self.hotcold_combo.addItem(label, key)
        self.hotcold_combo.setToolTip(hotcold.TOOLTIP)
        self.hotcold_combo.currentIndexChanged.connect(lambda _: self._hotcold_changed())
        self.hotcold_counts = QLabel(""); self.hotcold_counts.setObjectName("hotcold_counts")
        self.hotcold_counts.setToolTip(hotcold.TOOLTIP)
        hrow.addWidget(QLabel("Hot / Cold:")); hrow.addWidget(self.hotcold_combo)
        hrow.addWidget(self.hotcold_counts, 1)
        rl.addLayout(hrow)
        grow = QHBoxLayout()
        self.group_combo = QComboBox(); self.group_combo.activated.connect(self._load_group)
        save_g = QPushButton("Save as group"); save_g.clicked.connect(self._save_group)
        del_g = QPushButton("Delete group"); del_g.clicked.connect(self._delete_group)
        grow.addWidget(self.group_combo, 1); grow.addWidget(save_g); grow.addWidget(del_g)
        rl.addLayout(grow)
        srow = QHBoxLayout()
        self.send_sort = QComboBox(); self.send_sort.setObjectName("send_sort")
        for key, label in SORT_OPTIONS:
            self.send_sort.addItem(label, key)
        self.send_sort.setCurrentIndex(self.send_sort.findData(DEFAULT_SORT))   # default: Name (A → Z), as before
        self.send_sort.setToolTip("Changes the order of the list below. Messages are sent in this order, "
                              "top to bottom.")
        srow.addWidget(QLabel("Sort by:")); srow.addWidget(self.send_sort, 1)
        self.send_sort.currentIndexChanged.connect(
            lambda _: (self.send_list.set_sort(self.send_sort.currentData()), None)[1])
        rl.addLayout(srow)
        self.send_list = CheckList("No chats to show. Click 🔄 Refresh from Telegram in the People tab, "
                                   "or pick a different 'Show' option above.")
        self.send_list.label_fn = self._send_label
        rl.addWidget(self.send_list, 1)
        hint = QLabel("Your open one-to-one chats with people (no groups, channels or bots). "
                      "\"Last reply\" = when they last messaged you.")
        hint.setObjectName("hint"); hint.setWordWrap(True)
        rl.addWidget(hint)
        self._send_filter_key = None
        self._send_seen: set = set()
        split.addWidget(right)
        split.setSizes([560, 440])
        lay.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.send_est = QLabel(""); self.send_est.setObjectName("estimate"); self.send_est.setWordWrap(True)
        self.send_est.setToolTip("Rough estimate from the pacing and daily limit in Settings.")
        self.preview_btn = QPushButton("3. Preview && Send…"); self.preview_btn.setObjectName("primary")
        self.preview_btn.clicked.connect(self._preview_announcement)
        bottom.addWidget(self.send_est, 1); bottom.addWidget(self.preview_btn)
        lay.addLayout(bottom)
        self.send_list.on_change = self._update_send_estimate
        self._msg_changed()
        return w

    def _final_text(self) -> str:
        text = self._stored_message()
        if self.footer_chk.isChecked() and text:
            text += "\n\n" + self.storage.get_setting("footer_text")
        return text

    def _stored_message(self) -> str:
        """Message as stored/sent: plain text, or the formatted stored format (see formatting.py)."""
        return self.msg.stored_text().strip()

    def _msg_changed(self):
        self.footer_chk.setText(f"Add \"{self.storage.get_setting('footer_text')}\" at the end (recommended)")
        n = fmt.visible_length(self._final_text())
        limit = 1024 if self.attachment else MAX_TEXT
        note = " (photo captions over 1024 characters are sent as a separate text)" if self.attachment else ""
        self.char_lbl.setText(f"{n} / {MAX_TEXT} characters{note}")
        self.char_lbl.setStyleSheet("color:#b00020" if n > MAX_TEXT else "")

    def _pick_attachment(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a photo, video or file", str(Path.home()),
                                              "All files (*.*);;Images (*.jpg *.jpeg *.png *.gif *.webp);;"
                                              "Videos (*.mp4 *.mov *.mkv *.webm)")
        if not path:
            return
        size_mb = Path(path).stat().st_size / 1e6
        if size_mb > 2000:
            error_box(self, "File too big", "Telegram's limit is 2 GB per file."); return
        self.attachment = path
        self.att_lbl.setText(f"{attachment_kind(path)}: {Path(path).name} ({size_mb:.1f} MB)")
        self.att_rm.show()
        self._msg_changed()

    def _clear_attachment(self):
        self.attachment = ""; self.att_lbl.setText(""); self.att_rm.hide(); self._msg_changed()

    @staticmethod
    def _send_label(c) -> str:
        handle = f"  @{c.username}" if c.username else ""
        return (f"{c.display_name}{handle}    ·  {hotcold.label(c)}  ·  last reply: {age(c.last_in_at)}"
                f"  ·  last message: {age(c.last_msg_at)}")

    def _days(self) -> int:
        try:
            return max(1, min(3650, int(self.days_combo.currentText().strip())))
        except ValueError:
            return 30

    def _hotcold_changed(self):
        self._send_filter_key = None      # treat it like a new filter: everyone it shows starts ticked
        self.refresh_send_list()

    def _filter_changed(self):
        key = self.filter_combo.currentData()
        needs = key in NEEDS_DAYS
        self.days_combo.setVisible(needs); self.days_lbl.setVisible(needs)
        self.refresh_send_list()

    def refresh_send_list(self):
        key = self.filter_combo.currentData() or F_ALL
        days = self._days()
        everyone = self.storage.open_chats(include_opted_out=True)
        shown = apply_filter(everyone, key, days)
        self.hotcold_counts.setText(hotcold.counts_text(shown))
        shown = hotcold.apply_hotcold(shown, self.hotcold_combo.currentData())
        require_yes = self.storage.get_bool("require_subscribed")
        ok, left_out = [], []
        for c in shown:
            if c.status == STATUS_OPTED_OUT:
                left_out.append((c, "opted out"))
            elif require_yes and c.status != STATUS_SUBSCRIBED:
                continue
            else:
                ok.append(c)
        filter_key = (key, days if key in NEEDS_DAYS else None, self.hotcold_combo.currentData())
        if filter_key != self._send_filter_key:   # new filter -> everyone it shows is selected
            self._send_filter_key = filter_key
            self._send_seen = set()
        new_ids = {c.id for c in ok} - self._send_seen   # newly appearing chats start ticked
        self._send_seen |= {c.id for c in ok}
        self.send_list.selected |= new_ids
        self.send_list.set_contacts(ok, left_out)
        cur = self.group_combo.currentData()
        self.group_combo.clear()
        self.group_combo.addItem("Saved groups: choose one to select its people…", None)
        for g in self.storage.list_groups():
            self.group_combo.addItem(f"{g['name']} ({g['size']})", g["id"])
        if cur is not None:
            i = self.group_combo.findData(cur)
            if i >= 0:
                self.group_combo.setCurrentIndex(i)

    def _load_group(self, _idx):
        gid = self.group_combo.currentData()
        if gid is None:
            return
        ids = self.storage.group_member_ids(gid)
        self.send_list.select_ids(ids)
        missing = len(ids) - len(self.send_list.selected)
        if missing:
            self.statusBar().showMessage(f"{missing} people in this group aren't in the current list "
                                         "(opted out, no open chat, or hidden by the 'Show' filter).", 10000)

    def _save_group(self):
        ids = self.send_list.ordered_selection()
        if not ids:
            info_box(self, "Nobody selected", "Tick some people first, then save them as a group."); return
        name, ok = QInputDialog.getText(self, "Save group", f"Name for this group of {len(ids)} people:")
        if ok and name.strip():
            if any(g["name"] == name.strip() for g in self.storage.list_groups()) and not ask(
                    self, "Replace?", f"A group called '{name}' exists. Replace it?"):
                return
            self.storage.create_group(name.strip(), ids)
            self.refresh_send_list()

    def _delete_group(self):
        gid = self.group_combo.currentData()
        if gid is None:
            info_box(self, "Pick a group", "Choose a saved group in the list first."); return
        if ask(self, "Delete group", f"Delete '{self.group_combo.currentText()}'? (People are not affected.)"):
            self.storage.delete_group(gid); self.refresh_send_list()

    def _policy(self, kind: str) -> ThrottlePolicy:
        p = ThrottlePolicy.from_settings(self.storage, kind)
        if self.demo:  # demo: same logic, much shorter waits
            p = ThrottlePolicy(min_delay=1, max_delay=2, rest_every=p.rest_every, rest_min=3, rest_max=5,
                               daily_cap=p.daily_cap, max_auto_floodwait=p.max_auto_floodwait)
        return p

    def _estimate(self, kind: str, n: int, selected_word: str = "selected") -> str:
        """'Estimated send time: ...' using the current pacing settings, daily limit and today's sends."""
        return estimate_label(self._policy(kind), n, self.storage.sent_today(kind), selected_word)

    def _update_send_estimate(self):
        self.send_est.setText(self._estimate(KIND_ANNOUNCEMENT, len(self.send_list.selected)))

    def _update_estimates(self):
        self._update_send_estimate()
        self.ask_est.setText(self._estimate(KIND_INVITE, len(self.ask_list.selected)))

    def _preflight(self) -> bool:
        if self.active:
            info_box(self, "Already sending", "Another send is in progress. Wait for it to finish, or "
                     "pause/cancel it from the History tab (Show progress).")
            return False
        lock = self.storage.peer_flood_lockout()
        if lock:
            error_box(self, "Sending paused", f"Telegram limited this account. Sending is paused until "
                      f"{lock.astimezone():%a %I:%M %p} to protect it.")
            return False
        return True

    def _preview_announcement(self):
        if not self._preflight():
            return
        if not self._autosave_settings():
            return
        text = self._final_text()
        if not self.msg.toPlainText().strip() and not self.attachment:
            info_box(self, "Empty message", "Type a message (or add a photo/file) first."); return
        if fmt.visible_length(text) > MAX_TEXT:
            error_box(self, "Too long", f"Telegram messages can be at most {MAX_TEXT} characters."); return
        ids = self.send_list.ordered_selection()
        if not ids:
            info_box(self, "Nobody selected", "Tick the people who should get this message "
                     "(or click Select all)."); return
        # opted-out people in this view are listed in the preview as "left out"
        self._preview_and_start(KIND_ANNOUNCEMENT, text, ids + self.send_list.left_out_ids(), self.attachment)

    def _preview_and_start(self, kind, text, ids, attachment):
        att_kind = attachment_kind(attachment) if attachment else ""
        try:
            queued, skipped, _ = self.storage.check_recipients(kind, text, ids, attachment)
        except ValueError as e:
            error_box(self, "Can't send", str(e)); return
        names = {c.id: c.display_name for c in self.storage.list_contacts()}
        sample = self.storage.get_contact(queued[0]) if queued else None
        people = []
        for cid in queued:
            c = self.storage.get_contact(cid)
            if c is not None:
                people.append(f"{c.display_name}    ·  {hotcold.label(c)}")
        dlg = PreviewDialog(self, kind, text, attachment, att_kind, sample, len(queued), skipped,
                            self._estimate(kind, len(queued), "queued"), names, recipients=people,
                            hotcold_text=hotcold.counts_text(
                                [c for c in (self.storage.get_contact(i) for i in queued) if c is not None]))
        if not dlg.exec():
            return
        stored_att = ""
        if attachment:  # keep a copy so History and resume still work if the original moves
            try:
                dest = attachments_dir() / f"{utcnow():%Y%m%d%H%M%S}_{Path(attachment).name}"
                shutil.copy2(attachment, dest)
                stored_att = str(dest)
            except OSError as e:
                error_box(self, "Attachment problem", f"Couldn't read the file: {e}"); return
        # pass everyone (not just queued) so the left-out people are recorded in History as skipped
        bid, n, _ = self.storage.create_broadcast(kind, text, ids, stored_att, att_kind, confirmed=True)
        log.info("user confirmed broadcast %s (%s) to %d", bid, kind, n)
        if kind == KIND_ANNOUNCEMENT:
            self.msg.clear(); self._clear_attachment(); self._send_filter_key = None
        else:
            self.ask_list.select_ids([])
        self._run(bid, show=True)

    # ================================================================== running
    def _run(self, bid: int, show: bool = True):
        b = self.storage.get_broadcast(bid)
        policy = self._policy(b["kind"])
        holder = {}

        def on_event(ev):
            self.bridge.call.emit(lambda: self._on_event(holder, ev))

        runner = BroadcastRunner(self.storage, self.service, bid, policy=policy, on_event=on_event)
        warm = getattr(self.service, "warm_entity_cache", None)
        title = ("Sending announcement" if b["kind"] == KIND_ANNOUNCEMENT else "Asking for permission") + f" (#{bid})"
        win = ProgressWindow(self, title, b["total"], runner, storage=self.storage, policy=policy, kind=b["kind"])
        win.sent, win.failed = b["sent"], b["failed"]
        win._update_counts()
        holder.update(runner=runner, window=win, bid=bid, kind=b["kind"])
        self.active = holder
        if show:
            win.show()
        async def run_after_warmup():
            if warm is not None and not self.demo:
                try:
                    await warm()      # load chats so every recipient can be identified (access_hash)
                except Exception:
                    log.exception("loading chats before sending failed")
            return await runner.run()
        fut = self.service.submit(run_after_warmup())

        def done(f):
            def finish():
                if self.active is holder:
                    self.active = None
                try:
                    f.result()
                except Exception as e:
                    log.exception("runner crashed")
                    self.storage.set_broadcast_status(bid, B_PAUSED, f"Error: {e}")
                    error_box(self, "Sending stopped", f"Unexpected error: {e}\nYou can resume it from History.")
                self.refresh_all()
            self.bridge.call.emit(finish)
        fut.add_done_callback(done)

    def _on_event(self, holder, ev):
        win = holder.get("window")
        if win:
            win.handle(ev)
        if ev["type"] in ("sent", "failed"):
            self.statusBar().showMessage(f"#{ev['broadcast_id']}: {win.sent} delivered, {win.failed} not delivered", 8000)
        if ev["type"] == "finished":
            self.refresh_all()

    def _auto_resume(self):
        """Continue sends that hit yesterday's daily limit."""
        if self.active or self.storage.peer_flood_lockout():
            self.refresh_header(); return
        for b in self.storage.resumable_broadcasts():
            if b["status"] != B_WAITING_CAP:
                continue
            if self.storage.sent_today(b["kind"]) < self._policy(b["kind"]).daily_cap:
                log.info("auto-resuming broadcast %s", b["id"])
                self.statusBar().showMessage(f"Continuing send #{b['id']} (new day)…", 10000)
                self._run(b["id"], show=False)
                return

    def _on_reply(self, res: str, name: str):
        text = {"opted_out": f"{name} replied STOP and was unsubscribed.",
                "subscribed": f"🎉 {name} replied YES and is now subscribed.",
                "declined": f"{name} said no and won't be messaged."}.get(res, "")
        if text:
            self.statusBar().showMessage(text, 20000)
        self.refresh_all()

    # ================================================================== ASK TAB
    def _build_ask_tab(self) -> QWidget:
        w = QWidget(); lay = QVBoxLayout(w)
        why = QLabel(
            "<b>Optional: build a list of people who said YES.</b> You don't need this to send. "
            "The Send tab can message all your open chats.<br>"
            "It's useful anyway: people who asked for your updates rarely tap \"Report spam\", and the list "
            "(with email/other contacts you add) is your backup if Telegram restricts the account. Each person "
            "is asked <b>once</b>; <b>YES</b> adds them, <b>STOP</b> or <b>no</b> opts them out.")
        why.setWordWrap(True)
        lay.addWidget(why)
        split = QSplitter(Qt.Horizontal)
        left = QGroupBox("1. Your question (edit if you like)"); ll = QVBoxLayout(left)
        self.invite_text = MessageEditor()
        self.invite_text.set_stored_text(self.storage.get_setting("invite_template"))
        invite_box, self.invite_fmt_bar = editor_with_toolbar(self.invite_text)
        ll.addWidget(invite_box, 1)
        tip = QLabel("Keep it short and personal. Must mention replying YES and STOP. {first_name} = their first name. "
                     "Shows only open chats you haven't asked before.")
        tip.setWordWrap(True); tip.setObjectName("hint"); ll.addWidget(tip)
        reset = QPushButton("Reset to default wording")
        reset.clicked.connect(lambda: self.invite_text.set_stored_text(DEFAULT_SETTINGS["invite_template"]))
        ll.addWidget(reset)
        split.addWidget(left)
        right = QGroupBox("2. Who to ask (people you haven't asked before)"); rl = QVBoxLayout(right)
        self.ask_list = CheckList("No one left to ask. Click 'Refresh from Telegram' in the People tab "
                                  "to load new chats.")
        self.ask_list.on_change = lambda: self.ask_est.setText(self._estimate(KIND_INVITE, len(self.ask_list.selected)))
        srow = QHBoxLayout()
        self.ask_sort = QComboBox(); self.ask_sort.setObjectName("ask_sort")
        for key, label in SORT_OPTIONS:
            self.ask_sort.addItem(label, key)
        self.ask_sort.setCurrentIndex(self.ask_sort.findData(DEFAULT_SORT))   # default: Name (A → Z), as before
        self.ask_sort.setToolTip("Changes the order of the list below. Messages are sent in this order, "
                              "top to bottom.")
        srow.addWidget(QLabel("Sort by:")); srow.addWidget(self.ask_sort, 1)
        self.ask_sort.currentIndexChanged.connect(
            lambda _: (self.ask_list.set_sort(self.ask_sort.currentData()), None)[1])
        rl.addLayout(srow)
        hrow = QHBoxLayout()
        self.ask_hotcold_combo = QComboBox(); self.ask_hotcold_combo.setObjectName("ask_hotcold")
        for key, label in hotcold.HOTCOLD_OPTIONS:
            self.ask_hotcold_combo.addItem(label, key)
        self.ask_hotcold_combo.setToolTip(hotcold.TOOLTIP)
        self.ask_hotcold_combo.currentIndexChanged.connect(lambda _: self.refresh_ask_list())
        self.ask_hotcold_counts = QLabel(""); self.ask_hotcold_counts.setToolTip(hotcold.TOOLTIP)
        hrow.addWidget(QLabel("Hot / Cold:")); hrow.addWidget(self.ask_hotcold_combo)
        hrow.addWidget(self.ask_hotcold_counts, 1)
        rl.addLayout(hrow)
        self.ask_list.label_fn = self._ask_label
        rl.addWidget(self.ask_list, 1)
        split.addWidget(right)
        split.setSizes([500, 500])
        lay.addWidget(split, 1)
        bottom = QHBoxLayout()
        self.ask_est = QLabel(""); self.ask_est.setObjectName("estimate"); self.ask_est.setWordWrap(True)
        self.ask_est.setToolTip("Rough estimate from the pacing and daily limit in Settings.")
        self.ask_status = QLabel(""); self.ask_status.setWordWrap(True)
        btn = QPushButton("3. Preview && Start asking…"); btn.setObjectName("primary")
        btn.clicked.connect(self._preview_invites)
        col = QVBoxLayout(); col.addWidget(self.ask_status); col.addWidget(self.ask_est)
        bottom.addLayout(col, 1); bottom.addWidget(btn)
        lay.addLayout(bottom)
        return w

    def _ask_label(self, c) -> str:
        handle = f"  @{c.username}" if c.username else ""
        return f"{c.display_name}{handle}    ·  {hotcold.label(c)}"

    def refresh_ask_list(self):
        cands = self.storage.invite_candidates()
        self.ask_hotcold_counts.setText(hotcold.counts_text(cands))
        self.ask_list.set_contacts(hotcold.apply_hotcold(cands, self.ask_hotcold_combo.currentData()))
        contacts = self.storage.list_contacts()
        asked = [c for c in contacts if c.invited_at]
        yes = [c for c in asked if c.status == STATUS_SUBSCRIBED and c.consent_method == "reply-yes"]
        no = [c for c in asked if c.status == STATUS_OPTED_OUT]
        self.ask_status.setText(f"So far: asked {len(asked)} · <b>{len(yes)} said YES</b> · {len(no)} said no/STOP · "
                                f"{len(asked) - len(yes) - len(no)} haven't answered yet")

    def _preview_invites(self):
        if not self._preflight():
            return
        if not self._autosave_settings():
            return
        text = self.invite_text.stored_text().strip()
        up = fmt.plain_text(text).upper()
        if "YES" not in up or "STOP" not in up:
            error_box(self, "Wording", "Your question must tell people to reply YES to join and STOP to opt out."); return
        if fmt.visible_length(text) > 1000:
            error_box(self, "Too long", "Keep the question short (under 1000 characters)."); return
        ids = self.ask_list.ordered_selection()
        if not ids:
            info_box(self, "Nobody selected", "Tick who you want to ask (or 'Select all')."); return
        self.storage.set_setting("invite_template", text)
        self._preview_and_start(KIND_INVITE, text, ids, "")

    # ================================================================== PEOPLE TAB
    PEOPLE_COLS = ["Name", "Telegram", "Last reply from them", "Last message", "Status", "Phone",
                   "Email / other", "Note", "Date"]

    def _build_people_tab(self) -> QWidget:
        w = QWidget(); lay = QVBoxLayout(w)
        top = QHBoxLayout()
        self.people_filter = QComboBox()
        for label, key in [("Everyone", ""), ("Open chats", "open"), ("Said YES", STATUS_SUBSCRIBED),
                           ("Opted out", STATUS_OPTED_OUT)]:
            self.people_filter.addItem(label, key)
        self.people_filter.currentIndexChanged.connect(self.refresh_people)
        self.people_search = QLineEdit(); self.people_search.setPlaceholderText("🔍 Search")
        self.people_search.textChanged.connect(self.refresh_people)
        refresh = QPushButton("🔄 Refresh from Telegram"); refresh.clicked.connect(lambda: self.sync_from_telegram())
        top.addWidget(QLabel("Show:")); top.addWidget(self.people_filter); top.addWidget(self.people_search, 1)
        top.addWidget(refresh)
        lay.addLayout(top)
        self.people = QTableWidget(0, len(self.PEOPLE_COLS))
        self.people.setHorizontalHeaderLabels(self.PEOPLE_COLS)
        self.people.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.people.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.people.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.people.horizontalHeader().setStretchLastSection(True)
        self.people.doubleClicked.connect(lambda _: self._edit_contact())
        lay.addWidget(self.people, 1)
        r1 = QHBoxLayout()
        for label, fn in [("✓ Mark as said YES…", self._mark_subscribed), ("✖ Opt out", self._opt_out),
                          ("Remove consent", self._clear_consent), ("Edit details…", self._edit_contact),
                          ("Consent history", self._consent_history)]:
            b = QPushButton(label); b.clicked.connect(fn); r1.addWidget(b)
        r1.addStretch(1)
        lay.addLayout(r1)
        r2 = QHBoxLayout()
        for label, fn in [("+ Add person…", self._add_contact), ("Import CSV…", self._import_csv),
                          ("Export CSV…", self._export_csv)]:
            b = QPushButton(label); b.clicked.connect(fn); r2.addWidget(b)
        r2.addStretch(1)
        note = QLabel("\"Mark as said YES\" is optional: only for people who told you they want your updates.")
        note.setObjectName("hint"); r2.addWidget(note)
        lay.addLayout(r2)
        return w

    def refresh_people(self):
        key = self.people_filter.currentData() or None
        if key == "open":
            contacts = [c for c in self.storage.list_contacts(None, self.people_search.text())
                        if c.in_telegram and c.tg_id and c.status != STATUS_OPTED_OUT]
        else:
            contacts = self.storage.list_contacts(key, self.people_search.text())
        self.people.setSortingEnabled(False)
        self.people.setRowCount(len(contacts))
        for i, c in enumerate(contacts):
            if c.status == STATUS_SUBSCRIBED:
                note, date = f"{c.consent_method}: {c.consent_source}", c.consent_at
            elif c.status == STATUS_OPTED_OUT:
                note, date = c.opt_out_reason, c.opted_out_at
            else:
                note, date = ("Asked, waiting for reply" if c.invited_at else ""), c.invited_at
            if c.status == STATUS_OPTED_OUT:
                status = "Opted out"
            elif c.status == STATUS_SUBSCRIBED:
                status = "Open chat · said YES" if c.in_telegram else "Said YES (no open chat)"
            else:
                status = "Open chat" if c.in_telegram else "No open chat"
            vals = [c.display_name, ("@" + c.username) if c.username else "", age(c.last_in_at),
                    age(c.last_msg_at), status, c.phone,
                    " / ".join(x for x in (c.email, c.other_contact) if x), note, local_time(date)]
            for j, v in enumerate(vals):
                it = SortItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, c.id)
                if j == 2:
                    it.setData(SortItem.KEY, 10**10 if not c.last_in_at else -parse_iso(c.last_in_at).timestamp())
                    it.setToolTip(local_time(c.last_in_at))
                if j == 3:
                    it.setData(SortItem.KEY, 10**10 if not c.last_msg_at else -parse_iso(c.last_msg_at).timestamp())
                    it.setToolTip(local_time(c.last_msg_at))
                self.people.setItem(i, j, it)
        self.people.setSortingEnabled(True)
        self.people.resizeColumnsToContents()

    def _selected_people(self) -> list[int]:
        rows = sorted({i.row() for i in self.people.selectedIndexes()})
        return [self.people.item(r, 0).data(Qt.UserRole) for r in rows]

    def _need_selection(self) -> Optional[list[int]]:
        ids = self._selected_people()
        if not ids:
            info_box(self, "Select people", "Click a person in the list first (Ctrl+click for several).")
            return None
        return ids

    def _mark_subscribed(self):
        ids = self._need_selection()
        if not ids:
            return
        contacts = [self.storage.get_contact(i) for i in ids]
        opted = [c for c in contacts if c.status == STATUS_OPTED_OUT]
        if opted and not ask(self, "They opted out", f"{len(opted)} of these people opted out before. Only re-subscribe "
                             "them if they asked you to. Continue?"):
            return
        dlg = ConsentDialog(self, [c.display_name for c in contacts])
        if dlg.exec():
            source, method = dlg.values()
            for c in contacts:
                self.storage.mark_subscribed(c.id, source, method)
            self.refresh_all()

    def _opt_out(self):
        ids = self._need_selection()
        if ids and ask(self, "Opt out", f"Opt out {len(ids)} people? They won't get any more announcements."):
            for i in ids:
                self.storage.mark_opted_out(i, reason="Marked by you", method="manual")
            self.refresh_all()

    def _clear_consent(self):
        ids = self._need_selection()
        if ids and ask(self, "Remove consent", f"Move {len(ids)} people back to 'Not subscribed'?"):
            for i in ids:
                self.storage.clear_consent(i)
            self.refresh_all()

    def _edit_contact(self):
        ids = self._need_selection()
        if not ids:
            return
        c = self.storage.get_contact(ids[0])
        dlg = ContactEditDialog(self, c)
        if dlg.exec():
            v = dlg.values()
            if c.tg_id:  # Telegram-provided names/handles are refreshed from Telegram; keep edits to backup fields
                v = {k: v[k] for k in ("email", "other_contact", "notes", "phone")}
            self.storage.update_contact_details(c.id, **v)
            self.refresh_people()

    def _add_contact(self):
        dlg = ContactEditDialog(self)
        if dlg.exec():
            v = dlg.values()
            if not (v["username"] or v["phone"]):
                error_box(self, "Need a username or phone", "Enter their Telegram @username or phone number."); return
            if self.storage.find_contact(username=v["username"], phone=v["phone"]):
                error_box(self, "Already in your list", "This person is already in your list."); return
            self.storage.add_manual_contact(**v)
            self.refresh_all()

    def _consent_history(self):
        ids = self._need_selection()
        if not ids:
            return
        c = self.storage.get_contact(ids[0])
        lines = [f"{local_time(h['at'])}: {h['action']}  ({h['method']}) {h['source']}"
                 for h in self.storage.consent_history(c.id)] or ["No consent records yet."]
        info_box(self, f"Consent history: {c.display_name}", "\n".join(lines))

    def _export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export list", str(Path.home() / "telegram-subscribers.csv"),
                                              "CSV (*.csv)")
        if path:
            try:
                n = export_csv(self.storage, path)
                info_box(self, "Exported", f"Saved {n} people to\n{path}\n\nOpens in Excel or Google Sheets.")
            except OSError as e:
                error_box(self, "Export failed", str(e))

    def _import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import list", str(Path.home()), "CSV (*.csv)")
        if not path:
            return
        default, ok = QInputDialog.getText(
            self, "Consent note for this file",
            "If this file marks people as 'subscribed' but has no consent_source column,\n"
            "type where their consent came from (or leave empty to import them as NOT subscribed):")
        if not ok:
            return
        try:
            r = import_csv(self.storage, path, default_source=default.strip())
        except Exception as e:
            error_box(self, "Import failed", f"{type(e).__name__}: {e}"); return
        msg = (f"Added {r.added}, updated {r.updated}.\nSubscribed: {r.subscribed}. Opted out: {r.opted_out}.")
        if r.errors:
            msg += f"\n\n{len(r.errors)} problem(s):\n" + "\n".join(r.errors[:15])
        info_box(self, "Import finished", msg)
        self.refresh_all()

    def backup_now(self):
        folder = QFileDialog.getExistingDirectory(self, "Where should I save the backup? (USB drive / OneDrive / Documents)",
                                                  str(Path.home() / "Documents"))
        if not folder:
            return
        try:
            path = backup_network(self.storage, folder)
            # also keep a copy in the app folder
            shutil.copy2(path, backups_dir() / path.name)
        except OSError as e:
            error_box(self, "Backup failed", str(e)); return
        info_box(self, "Backup saved", f"Your network was saved to:\n{path}\n\nKeep a copy somewhere other than this "
                 "computer (email it to yourself, or put it on OneDrive/Google Drive).")
        self.refresh_header()

    # ================================================================== HISTORY TAB
    HIST_COLS = ["When", "Type", "Message", "Status", "Delivered", "Failed", "Skipped", "Waiting"]

    def _build_history_tab(self) -> QWidget:
        w = QWidget(); lay = QVBoxLayout(w)
        self.hist = QTableWidget(0, len(self.HIST_COLS))
        self.hist.setHorizontalHeaderLabels(self.HIST_COLS)
        self.hist.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.hist.setSelectionMode(QAbstractItemView.SingleSelection)
        self.hist.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.hist.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.hist.doubleClicked.connect(lambda _: self._hist_details())
        lay.addWidget(self.hist, 1)
        row = QHBoxLayout()
        for label, fn in [("Details…", self._hist_details), ("▶ Resume", self._hist_resume),
                          ("Show progress", self._hist_progress), ("Send again (copy text)", self._hist_reuse),
                          ("Retry 'not delivered' (unreachable)", self._hist_retry_unreachable)]:
            b = QPushButton(label); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def refresh_history(self):
        rows = self.storage.list_broadcasts()
        self.hist.setRowCount(len(rows))
        for i, b in enumerate(rows):
            vals = [local_time(b["created_at"]), "Announcement" if b["kind"] == KIND_ANNOUNCEMENT else "Permission request",
                    (fmt.plain_text(b["text"]).replace("\n", " ")[:90] + ("  📎" if b["attachment_path"] else "")),
                    BROADCAST_LABELS.get(b["status"], b["status"]), str(b["sent"]), str(b["failed"]),
                    str(b["skipped"]), str(b["pending"])]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, b["id"])
                if j == 3 and b.get("status_detail"):
                    it.setToolTip(b["status_detail"])
                self.hist.setItem(i, j, it)
        if self.hist.rowCount() > 0 and self.hist.currentRow() < 0:
            self.hist.selectRow(0)          # newest send is highlighted, so the buttons below always have a row

    def _hist_selected(self) -> Optional[int]:
        r = self.hist.currentRow()
        if r < 0:
            info_box(self, "Select a row", "Click one of the rows in the table above to highlight it first."); return None
        return self.hist.item(r, 0).data(Qt.UserRole)

    def _hist_details(self):
        bid = self._hist_selected()
        if bid:
            DetailsDialog(self, self.storage.get_broadcast(bid), self.storage.deliveries(bid)).exec()

    def _hist_resume(self):
        bid = self._hist_selected()
        if not bid:
            return
        b = self.storage.get_broadcast(bid)
        if self.active and self.active["bid"] == bid:
            self.active["runner"].resume(); self.active["window"].show(); return
        if b["pending"] == 0:
            info_box(self, "Nothing to resume", "Everyone in this broadcast has already been handled."); return
        if self._preflight() and ask(self, "Resume", f"Continue sending to the {b['pending']} people who haven't "
                                     "received it yet? Nobody gets it twice."):
            self._run(bid, show=True)

    def _hist_retry_unreachable(self):
        bid = self._hist_selected()
        if not bid:
            return
        n = self.storage.count_unreachable(bid)
        if not n:
            info_box(self, "Nothing to retry", "This broadcast has no people who failed with "
                     "'Can't reach this person (ValueError)'."); return
        if self._preflight() and ask(self, "Retry not delivered",
                                     f"Try again for the {n} people who were 'not delivered' because the app "
                                     "couldn't identify their chat? People who already got the message are not "
                                     "messaged again."):
            self.storage.requeue_unreachable(bid)
            self.storage.set_broadcast_status(bid, B_PAUSED, "Retrying people who couldn't be reached")
            self._run(bid, show=True)

    def _hist_progress(self):
        if self.active:
            self.active["window"].show(); self.active["window"].raise_()
        else:
            info_box(self, "Nothing sending", "Nothing is being sent right now.")

    def _hist_reuse(self):
        bid = self._hist_selected()
        if not bid:
            return
        b = self.storage.get_broadcast(bid)
        text = b["text"]
        footer = "\n\n" + self.storage.get_setting("footer_text")
        if fmt.is_formatted(text):
            if fmt.plain_text(text).endswith(footer):
                text = _strip_stored_suffix(text, len(footer))
        elif text.endswith(footer):
            text = text[: -len(footer)]
        if b["kind"] == KIND_INVITE:
            self.invite_text.set_stored_text(text); self.tabs.setCurrentIndex(1)
        else:
            self.msg.set_stored_text(text)
            if b["attachment_path"] and Path(b["attachment_path"]).exists():
                self.attachment = b["attachment_path"]
                self.att_lbl.setText(f"{b['attachment_kind']}: {Path(self.attachment).name}"); self.att_rm.show()
            self.tabs.setCurrentIndex(0)

    # ================================================================== SETTINGS TAB
    def _build_settings_tab(self) -> QWidget:
        outer = QScrollArea(); outer.setWidgetResizable(True)
        w = QWidget(); lay = QVBoxLayout(w)
        warn = QLabel("These limits protect your Telegram account. Sending faster or more per day makes it "
                      "much more likely Telegram restricts you. Change only if you know why.")
        warn.setObjectName("banner"); warn.setWordWrap(True); lay.addWidget(warn)
        self.spins = {}

        def spin(key, lo, hi, suffix="", scale=1):
            s = QSpinBox(); s.setRange(lo, hi); s.setSuffix(suffix)
            s.setValue(self.storage.get_int(key) // scale)
            self.spins[key] = (s, scale)
            return s

        self.pace = {}
        for prefix, title in [("announce", "Announcements"), ("invite", "Permission requests")]:
            g = QGroupBox(title); gl = QVBoxLayout(g); f = QFormLayout()
            mode = QComboBox(); mode.setObjectName(f"{prefix}_mode")
            mode.addItem("Automatic (recommended)", "auto")
            mode.addItem("Manual (advanced)", "manual")
            mode.setCurrentIndex(max(0, mode.findData(self.storage.get_setting(f"{prefix}_pacing_mode"))))
            mode.setToolTip("Automatic: you say how many messages a day and over how many hours, and the app works "
                            "out the waits and breaks for you (never closer than 90 seconds apart).\n"
                            "Manual: you type every wait and break yourself.")
            f.addRow("Pacing", mode)
            count = spin(f"{prefix}_daily_cap", 1, 1000, " messages")
            count.setToolTip("How many messages the app may send per day. Telegram, not this app, decides how many "
                             "your account can really send, and it trips fastest on cold chats (people who haven't "
                             "messaged you recently or don't have you saved). Start low and raise it slowly.")
            f.addRow("Messages per day", count)
            hours = spin(f"{prefix}_window_hours", pacing.MIN_WINDOW_HOURS, pacing.MAX_WINDOW_HOURS, " hours")
            hours.setToolTip(f"Sending is spread over this many hours ({pacing.MIN_WINDOW_HOURS} to {pacing.MAX_WINDOW_HOURS}). More hours means longer waits "
                             "between messages, which is gentler on your account. The app has to stay open.")
            hours_lbl = QLabel("Send over (hours)")
            f.addRow(hours_lbl, hours)
            gl.addLayout(f)
            readout = QLabel(""); readout.setWordWrap(True); readout.setObjectName("estimate")
            readout.setStyleSheet("QLabel#estimate { font-weight: bold; }")
            warn_lbl = QLabel(""); warn_lbl.setWordWrap(True); warn_lbl.setObjectName("bad")
            gl.addWidget(readout); gl.addWidget(warn_lbl)
            manual = QGroupBox("Manual (advanced)"); mf = QFormLayout(manual)
            mf.addRow("Wait between messages, at least", spin(f"{prefix}_min_delay", 5, 3600, " s"))
            mf.addRow("…and at most", spin(f"{prefix}_max_delay", 5, 7200, " s"))
            mf.addRow("Take a longer break every", spin(f"{prefix}_rest_every", 1, 500, " messages"))
            mf.addRow("Break length, at least", spin(f"{prefix}_rest_min", 1, 240, " min", 60))
            mf.addRow("…and at most", spin(f"{prefix}_rest_max", 1, 480, " min", 60))
            gl.addWidget(manual)
            lay.addWidget(g)
            self.pace[prefix] = dict(mode=mode, count=count, hours=hours, hours_lbl=hours_lbl, readout=readout,
                                     warn=warn_lbl, manual=manual)
            mode.currentIndexChanged.connect(lambda _=0, pf=prefix: self._update_pacing_readout(pf))
            count.valueChanged.connect(lambda _=0, pf=prefix: self._update_pacing_readout(pf))
            count.valueChanged.connect(lambda _=0: self._update_limit_status())
            hours.valueChanged.connect(lambda _=0, pf=prefix: self._update_pacing_readout(pf))
            self._update_pacing_readout(prefix)

        g = QGroupBox("Telegram limit protection"); pl = QVBoxLayout(g)
        help_lbl = QLabel(
            "<b>Telegram, not this app, decides how many messages your account can send.</b> "
            "Messages to people who haven't written to you recently, or who don't have you saved as a contact "
            "(cold chats), trip Telegram's limit fastest. When Telegram says &quot;too many&quot; (PEER_FLOOD) the app "
            "stops, pauses sending for the cooldown below, and lowers your daily limit so it doesn't happen again. "
            "Warm chats (people who answered you lately) are much safer.")
        help_lbl.setWordWrap(True); help_lbl.setObjectName("banner")
        pl.addWidget(help_lbl)
        self.adaptive_chk = QCheckBox("Lower the daily limit automatically if Telegram flags the account, "
                                      "and raise it slowly after clean days")
        self.adaptive_chk.setChecked(adaptive.enabled(self.storage))
        self.adaptive_chk.setToolTip("After a PEER_FLOOD the limit drops to about half of what was delivered that "
                                     "day (never below 10). After 3 clean days in a row it grows about 20% per clean "
                                     "day, never above the number you typed above.")
        pl.addWidget(self.adaptive_chk)
        self.adaptive_chk.toggled.connect(lambda _=False: self._update_limit_status())
        self.adaptive_status = QLabel(""); self.adaptive_status.setWordWrap(True)
        pl.addWidget(self.adaptive_status)
        arow = QHBoxLayout()
        self.adaptive_reset_btn = QPushButton("Use my own daily limit again")
        self.adaptive_reset_btn.setToolTip("Drops the automatic lower limit and uses the numbers typed above.")
        self.adaptive_reset_btn.clicked.connect(self._adaptive_reset)
        arow.addWidget(self.adaptive_reset_btn); arow.addStretch(1)
        pl.addLayout(arow)
        cf = QFormLayout()
        cool = spin("peer_flood_hours", adaptive.LOCK_MIN_HOURS, adaptive.LOCK_MAX_HOURS, " hours")
        cool.setToolTip("How long all sending stays paused after Telegram flags the account (1 to 72 hours). "
                        "Longer is safer: sending again too soon can make Telegram's limit last longer.")
        self.cooldown_spin = cool
        cf.addRow("Pause sending for this long after a flag", cool)
        pl.addLayout(cf)
        self.pause_lbl = QLabel(""); self.pause_lbl.setWordWrap(True)
        pl.addWidget(self.pause_lbl)
        crow = QHBoxLayout()
        self.clear_pause_btn = QPushButton("Clear pause…")
        self.clear_pause_btn.setToolTip("Lifts the pause now. Check @SpamBot in Telegram first.")
        self.clear_pause_btn.clicked.connect(self._clear_pause)
        crow.addWidget(self.clear_pause_btn); crow.addStretch(1)
        pl.addLayout(crow)
        # ---- the Telegram flag log: every PEER_FLOOD with full details
        hdr = QLabel("<b>Telegram flag log</b>"); pl.addWidget(hdr)
        self.flood_summary = QLabel(""); self.flood_summary.setWordWrap(True)
        pl.addWidget(self.flood_summary)
        self.flood_table = QTableWidget(0, len(self.FLOOD_COLS))
        self.flood_table.setHorizontalHeaderLabels(self.FLOOD_COLS)
        self.flood_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.flood_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.flood_table.verticalHeader().setVisible(False)
        self.flood_table.horizontalHeader().setStretchLastSection(True)
        self.flood_table.setMinimumHeight(150)
        self.flood_table.setToolTip("Newest first. Point at a row to see every detail. Export CSV saves all of it.")
        pl.addWidget(self.flood_table)
        frow = QHBoxLayout()
        self.flood_export_btn = QPushButton("Export CSV…")
        self.flood_export_btn.setToolTip("Save the whole flag log to a spreadsheet file (opens in Excel).")
        self.flood_export_btn.clicked.connect(self._export_flood_log)
        frow.addWidget(self.flood_export_btn); frow.addStretch(1)
        pl.addLayout(frow)
        lay.addWidget(g)
        self._refresh_protection()
        g = QGroupBox("Messages && replies"); f = QFormLayout(g)
        self.footer_edit = QLineEdit(self.storage.get_setting("footer_text"))
        self.conf_out = QCheckBox("When someone replies STOP, send them a short confirmation")
        self.conf_out.setChecked(self.storage.get_bool("confirm_optout_reply"))
        self.conf_out_text = QLineEdit(self.storage.get_setting("optout_confirm_text"))
        self.conf_in = QCheckBox("When someone replies YES, send a short thank-you")
        self.conf_in.setChecked(self.storage.get_bool("subscribe_confirm_reply"))
        self.conf_in_text = QLineEdit(self.storage.get_setting("subscribe_confirm_text"))
        self.req_yes = QCheckBox("Only send announcements to people who said YES (optional, off by default)")
        self.req_yes.setChecked(self.storage.get_bool("require_subscribed"))
        f.addRow(self.req_yes)
        f.addRow("Unsubscribe line", self.footer_edit)
        f.addRow(self.conf_out); f.addRow("Confirmation text", self.conf_out_text)
        f.addRow(self.conf_in); f.addRow("Thank-you text", self.conf_in_text)
        f.addRow("Don't repeat the same message to someone within",
                 spin("dedupe_days", 0, 365, " days"))
        lay.addWidget(g)
        row = QHBoxLayout()
        save = QPushButton("Save settings"); save.setObjectName("primary"); save.clicked.connect(self._save_settings)
        reset = QPushButton("Restore safe defaults"); reset.clicked.connect(self._reset_settings)
        self.settings_saved_lbl = QLabel(""); self.settings_saved_lbl.setObjectName("settings_saved")
        self.settings_saved_lbl.setStyleSheet("QLabel#settings_saved { font-weight: bold; color: #1a7f37; }")
        row.addWidget(save); row.addWidget(reset); row.addWidget(self.settings_saved_lbl); row.addStretch(1)
        lay.addLayout(row)
        g = QGroupBox("Account && files"); h = QHBoxLayout(g)
        for label, fn in [("Log in again", self._login), ("Log out of Telegram", self._logout),
                          ("Open log folder", lambda: open_folder(log_dir())),
                          ("Open data folder", lambda: open_folder(app_dir()))]:
            b = QPushButton(label); b.clicked.connect(fn); h.addWidget(b)
        lay.addWidget(g)
        lay.addStretch(1)
        outer.setWidget(w)
        return outer

    def _update_pacing_readout(self, prefix: str):
        w = self.pace[prefix]
        auto = w["mode"].currentData() == "auto"
        w["hours"].setVisible(auto); w["hours_lbl"].setVisible(auto)
        w["readout"].setVisible(auto); w["manual"].setVisible(not auto)
        if not auto:
            w["warn"].setVisible(False)
            return
        typed = w["count"].value()
        hrs = w["hours"].value()
        a = adaptive.adaptive_limit(self.storage)
        eff = min(typed, a) if a > 0 else typed
        shown = pacing.plan(eff, hrs)
        txt = shown.readout()
        if eff < typed:
            txt += f". (The automatic limit is holding you at {eff} a day for now.)"
        w["readout"].setText(txt)
        warn = pacing.plan(typed, hrs).warning
        w["warn"].setText("⚠ " + warn if warn else ""); w["warn"].setVisible(bool(warn))

    def _pending_protection(self):
        """Messages-per-day and the automatic-lowering switch as they are on screen right now."""
        caps = {p: self.pace[p]["count"].value() for p in ("announce", "invite") if p in getattr(self, "pace", {})}
        return caps, self.adaptive_chk.isChecked()

    def _protection_unsaved(self) -> bool:
        caps, on = self._pending_protection()
        if on != adaptive.enabled(self.storage):
            return True
        return any(v != self.storage.get_int(f"{p}_daily_cap") for p, v in caps.items())

    def _update_limit_status(self):
        if not hasattr(self, "adaptive_status") or not hasattr(self, "adaptive_chk"):
            return
        caps, on = self._pending_protection()
        txt = adaptive.status_lines(self.storage, caps, on)
        if self._protection_unsaved():
            txt += "<br><i>Not saved yet: these are the numbers in the boxes. Click Save settings to apply them.</i>"
        self.adaptive_status.setText(txt)
        if hasattr(self, "settings_saved_lbl") and self._settings_dirty():
            self.settings_saved_lbl.setText("")

    def _settings_snapshot(self):
        vals = tuple(sorted((k, s.value()) for k, (s, scale) in self.spins.items()))
        modes = tuple((p, w["mode"].currentData()) for p, w in sorted(getattr(self, "pace", {}).items()))
        return (vals, modes, self.adaptive_chk.isChecked(), self.footer_edit.text(), self.req_yes.isChecked())

    def _settings_dirty(self) -> bool:
        saved = getattr(self, "_saved_snapshot", None)
        return saved is not None and saved != self._settings_snapshot()

    def _refresh_protection(self):
        if not hasattr(self, "adaptive_status"):
            return
        self._update_limit_status()
        lock = self.storage.peer_flood_lockout()
        if lock:
            self.pause_lbl.setText(f"⛔ Sending is paused until {lock.astimezone():%a %b %d, %I:%M %p}.")
        else:
            self.pause_lbl.setText("Sending is not paused.")
        self.clear_pause_btn.setEnabled(True)   # v1.1.6: always clickable; says so when there is no pause
        self._refresh_flood_log()
        for pf in getattr(self, "pace", {}):
            self._update_pacing_readout(pf)

    FLOOD_COLS = ["When", "Type", "Sent in run", "Sent that day", "Time in", "Last delivered to",
                  "Failed on", "Pacing", "Limit before → after", "Pause", "Telegram said"]

    def _refresh_flood_log(self):
        if not hasattr(self, "flood_table"):
            return
        rows = adaptive.flood_log(self.storage)
        self.flood_summary.setText(adaptive.flood_summary(self.storage))
        t = self.flood_table
        t.setRowCount(len(rows))

        def who(name, cid):
            return f"{name} ({cid})" if name and cid else (name or (str(cid) if cid else ""))
        for i, r in enumerate(rows):
            elapsed = adaptive.dur_text(r["run_elapsed_s"] if r.get("run_elapsed_s") is not None else r.get("day_elapsed_s"))
            cells = [
                r["local_at"], r["type_label"] or "",
                "" if r.get("run_delivered") is None else str(r["run_delivered"]), str(r["delivered"]),
                elapsed, who(r.get("last_ok_name"), r.get("last_ok_chat_id")),
                who(r.get("failed_name"), r.get("failed_chat_id")), adaptive.pace_text(r),
                f"{r['effective_cap']} → {r['new_cap']}" if r.get("effective_cap") is not None and r["new_cap"]
                else (str(r["new_cap"]) if r["new_cap"] else "no change"),
                f"{r['cooldown_hours']} h" if r.get("cooldown_hours") else "",
                r.get("error_text") or "",
            ]
            tip = "\n".join(f"{h}: {c}" for h, c in zip(self.FLOOD_COLS, cells) if c)
            if r.get("broadcast_id"):
                tip = f"Broadcast #{r['broadcast_id']}\n" + tip
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text); it.setToolTip(tip)
                t.setItem(i, c, it)
        t.resizeColumnsToContents()

    def _export_flood_log(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Telegram flag log",
                                              str(Path.home() / "telegram-flag-log.csv"), "CSV (*.csv)")
        if path:
            try:
                n = adaptive.export_flood_csv(self.storage, path)
                info_box(self, "Exported", f"Saved {n} flag{'s' if n != 1 else ''} to\n{path}\n\nOpens in Excel or Google Sheets.")
            except OSError as e:
                error_box(self, "Export failed", str(e))

    def _adaptive_reset(self):
        if ask(self, "Use my own limit", "Stop using the automatic lower limit and go back to the daily numbers "
               "typed in Settings? If Telegram flagged the account recently, that can bring the flag back."):
            if self._settings_dirty() and not self._save_settings():
                return                                   # the edits could not be saved (see the message shown)
            adaptive.reset(self.storage)
            self.storage.set_setting("adaptive_user_cleared", 1)   # an explicit clear: never re-seed over it
            self._saved_snapshot = self._settings_snapshot()
            self.refresh_all()
            self._update_estimates()
            self.statusBar().showMessage("Using your own daily limit again.", 6000)

    def _clear_pause(self):
        if not self.storage.peer_flood_lockout():
            info_box(self, "No pause", "Sending is not paused right now."); return
        if ask(self, "Clear the pause?", "Before you do this, open Telegram and message @SpamBot to check the "
               "account.\n\nIf @SpamBot says the account is limited, wait. Sending again too soon can make "
               "Telegram's limit last longer.\n\nClear the pause anyway?"):
            self.storage.clear_peer_flood_lockout()
            log.info("peer flood pause cleared by user")
            self.refresh_header(); self._refresh_protection(); self._update_estimates()

    def _tab_changed(self, idx: int):
        prev = getattr(self, "_last_tab", idx)
        self._last_tab = idx
        if prev == self.tabs.count() - 1 and idx != prev:
            self._autosave_settings()          # leaving Settings: keep what was typed
        self.refresh_all()

    def _autosave_settings(self) -> bool:
        """Save Settings edits that were not saved with the button. True if nothing is left unsaved."""
        if not hasattr(self, "settings_saved_lbl") or not self._settings_dirty():
            return True
        ok = self._save_settings()
        if ok:
            self.statusBar().showMessage("Your changed settings were saved.", 6000)
        return bool(ok)

    def _save_settings(self) -> bool:
        vals = {k: s.value() * scale for k, (s, scale) in self.spins.items()}
        modes = {p: self.pace[p]["mode"].currentData() for p in ("announce", "invite")}
        for p in ("announce", "invite"):
            if modes[p] == "manual":
                if vals[f"{p}_max_delay"] < vals[f"{p}_min_delay"]:
                    error_box(self, "Check delays", "'At most' must be bigger than 'at least'."); return False
                if vals[f"{p}_rest_max"] < vals[f"{p}_rest_min"]:
                    error_box(self, "Check breaks", "Break 'at most' must be bigger than 'at least'."); return False
        # automatic mode: never keep numbers that would go under the 90-second safety floor
        for p in ("announce", "invite"):
            if modes[p] == "auto":
                pl = pacing.plan(vals[f"{p}_daily_cap"], vals[f"{p}_window_hours"])
                if pl.clamped:
                    vals[f"{p}_daily_cap"] = pl.count
                    self.spins[f"{p}_daily_cap"][0].setValue(pl.count)
                    info_box(self, "Lowered to fit", pl.warning)
        risky = any(modes[p] == "manual" and (vals[f"{p}_min_delay"] < int(DEFAULT_SETTINGS[f"{p}_min_delay"])
                                              or vals[f"{p}_daily_cap"] > int(DEFAULT_SETTINGS[f"{p}_daily_cap"]))
                    for p in ("announce", "invite"))
        if risky and not ask(self, "Faster than recommended",
                             "These settings are faster than the safe defaults, which raises the chance Telegram "
                             "restricts your account. Save anyway?"):
            return False
        if not self.footer_edit.text().strip():
            error_box(self, "Unsubscribe line", "The unsubscribe line can't be empty."); return False
        for k, v in vals.items():
            self.storage.set_setting(k, v)
        for p, m in modes.items():
            self.storage.set_setting(f"{p}_pacing_mode", m)
        self.storage.set_setting("adaptive_enabled", int(self.adaptive_chk.isChecked()))
        self.storage.set_setting("footer_text", self.footer_edit.text().strip())
        self.storage.set_setting("require_subscribed", int(self.req_yes.isChecked()))
        self._send_filter_key = None
        self.refresh_send_list()
        self.storage.set_setting("confirm_optout_reply", int(self.conf_out.isChecked()))
        self.storage.set_setting("optout_confirm_text", self.conf_out_text.text().strip())
        self.storage.set_setting("subscribe_confirm_reply", int(self.conf_in.isChecked()))
        self.storage.set_setting("subscribe_confirm_text", self.conf_in_text.text().strip())
        log.info("settings saved")
        self._msg_changed()
        self._refresh_protection()
        self._update_estimates()
        self.statusBar().showMessage("Settings saved.", 5000)
        self._saved_snapshot = self._settings_snapshot()
        self.settings_saved_lbl.setText(f"✔ Settings saved at {datetime.now():%I:%M %p}".replace(" 0", " "))
        self._update_limit_status()
        return True

    def _reset_settings(self):
        for k, (s, scale) in self.spins.items():
            s.setValue(int(DEFAULT_SETTINGS[k]) // scale)
        self.footer_edit.setText(DEFAULT_SETTINGS["footer_text"])
        for p, w in self.pace.items():
            w["mode"].setCurrentIndex(w["mode"].findData("auto"))
        self.adaptive_chk.setChecked(True)
        self.req_yes.setChecked(False)
        self.statusBar().showMessage("Safe defaults restored. Click Save settings to keep them.", 8000)
        self._update_limit_status()

    def _logout(self):
        if self.active:
            info_box(self, "Sending", "Wait for the current send to finish (or cancel it) first."); return
        if ask(self, "Log out", "Log this computer out of Telegram? Your lists and history stay saved."):
            run_async(self.bridge, self.service, self.service.logout(),
                      lambda _: (self.account_lbl.setText("Not connected"),
                                 self.statusBar().showMessage("Logged out.")),
                      lambda e: error_box(self, "Logout", str(e)))

    def _open_docs(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
        guide = base / "docs" / "USER_GUIDE.md"
        if guide.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide)))
        else:
            info_box(self, "User guide", "USER_GUIDE.md is in the docs folder that came with the app.")

    # ================================================================== close
    def closeEvent(self, e):
        if self.active:
            if not ask(self, "Still sending", "A send is in progress. If you close the app it pauses, and you can "
                       "resume it later from History (nobody gets it twice). Close anyway?"):
                e.ignore(); return
            self.active["runner"].pause()
            self.storage.set_broadcast_status(self.active["bid"], B_PAUSED, "App was closed while sending")
        if hasattr(self, "settings_saved_lbl") and self._settings_dirty():
            self._save_settings()          # keep Settings edits typed but not saved
        try:
            self.service.submit(self.service.disconnect()).result(timeout=5)
        except Exception:
            pass
        e.accept()
