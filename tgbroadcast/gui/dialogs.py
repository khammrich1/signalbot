"""Dialogs: login, consent, contact edit, preview/confirm, progress, details."""
from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem, QTextBrowser,
                               QVBoxLayout, QWidget)

from ..sender import render
from ..storage import KIND_ANNOUNCEMENT, Contact
from ..throttle import human_duration
from ..telegram_service import LoginError
from .common import BROADCAST_LABELS, Bridge, local_time, run_async

log = logging.getLogger("tgb.gui")


# --------------------------------------------------------------------------- login
class LoginDialog(QDialog):
    """Step 1 API keys -> Step 2 phone -> Step 3 code -> (Step 4 2FA password)."""

    def __init__(self, parent, service, bridge: Bridge):
        super().__init__(parent)
        self.service, self.bridge = service, bridge
        self.setWindowTitle("Connect your Telegram account")
        self.setMinimumWidth(480)
        self.stack = QStackedWidget()
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color:#b00020")
        lay = QVBoxLayout(self)
        lay.addWidget(self.stack)
        lay.addWidget(self.msg)

        # page 0: API keys
        p0 = QWidget(); f0 = QFormLayout(p0)
        t0 = QLabel("<b>Step 1 of 3: Telegram app keys</b><br>Get these once from "
                    "<a href='https://my.telegram.org/apps'>my.telegram.org</a> "
                    "(see TELEGRAM_API_SETUP guide). They're stored in Windows Credential Manager.")
        t0.setWordWrap(True); t0.setOpenExternalLinks(True)
        self.api_id = QLineEdit(self.service.storage.get_setting("api_id"))
        self.api_id.setPlaceholderText("e.g. 1234567")
        self.api_hash = QLineEdit(); self.api_hash.setEchoMode(QLineEdit.Password)
        self.api_hash.setPlaceholderText("32 letters and numbers")
        b0 = QPushButton("Next"); b0.setObjectName("primary"); b0.clicked.connect(self._save_keys)
        f0.addRow(t0); f0.addRow("api_id", self.api_id); f0.addRow("api_hash", self.api_hash); f0.addRow(b0)
        self.stack.addWidget(p0)

        # page 1: phone
        p1 = QWidget(); f1 = QFormLayout(p1)
        t1 = QLabel("<b>Step 2 of 3: Your phone number</b><br>The number of the Telegram account you "
                    "send announcements from. Include the country code.")
        t1.setWordWrap(True)
        self.phone = QLineEdit(self.service.storage.get_setting("phone")); self.phone.setPlaceholderText("+1 425 555 0100")
        self.b1 = QPushButton("Send me a code"); self.b1.setObjectName("primary"); self.b1.clicked.connect(self._send_code)
        f1.addRow(t1); f1.addRow("Phone", self.phone); f1.addRow(self.b1)
        self.stack.addWidget(p1)

        # page 2: code
        p2 = QWidget(); f2 = QFormLayout(p2)
        t2 = QLabel("<b>Step 3 of 3: Enter the code</b><br>Telegram sent a login code to your Telegram app "
                    "(look for a message from 'Telegram'). Never share this code with anyone.")
        t2.setWordWrap(True)
        self.code = QLineEdit(); self.code.setPlaceholderText("12345")
        self.b2 = QPushButton("Log in"); self.b2.setObjectName("primary"); self.b2.clicked.connect(self._sign_in)
        f2.addRow(t2); f2.addRow("Code", self.code); f2.addRow(self.b2)
        self.stack.addWidget(p2)

        # page 3: 2FA
        p3 = QWidget(); f3 = QFormLayout(p3)
        t3 = QLabel("<b>Two-step verification</b><br>Your account has a cloud password. Type it here.")
        t3.setWordWrap(True)
        self.pw = QLineEdit(); self.pw.setEchoMode(QLineEdit.Password)
        self.b3 = QPushButton("Log in"); self.b3.setObjectName("primary"); self.b3.clicked.connect(self._password)
        f3.addRow(t3); f3.addRow("Password", self.pw); f3.addRow(self.b3)
        self.stack.addWidget(p3)

        if self.service.has_saved_credentials():
            self.stack.setCurrentIndex(1)

    def _busy(self, btn: Optional[QPushButton], busy: bool):
        if btn:
            btn.setEnabled(not busy)
        self.setCursor(Qt.WaitCursor if busy else Qt.ArrowCursor)
        if busy:
            self.msg.setText("")

    def _fail(self, btn, e: Exception):
        self._busy(btn, False)
        self.msg.setText(str(e) if isinstance(e, LoginError) else f"Something went wrong: {type(e).__name__}: {e}")

    def _save_keys(self):
        try:
            self.service.save_api_credentials(self.api_id.text(), self.api_hash.text())
        except Exception as e:
            self.msg.setText(str(e)); return
        self.api_hash.clear()
        self.msg.setText("")
        self.stack.setCurrentIndex(1)

    def _send_code(self):
        phone = self.phone.text().strip()
        if len([c for c in phone if c.isdigit()]) < 7:
            self.msg.setText("Please enter your full phone number with country code."); return
        self._busy(self.b1, True)

        async def go():
            if await self.service.connect():
                return "already"
            await self.service.send_code(phone)
            return "sent"

        def ok(r):
            self._busy(self.b1, False)
            if r == "already":
                self.accept()
            else:
                self.stack.setCurrentIndex(2); self.code.setFocus()
        run_async(self.bridge, self.service, go(), ok, lambda e: self._fail(self.b1, e))

    def _sign_in(self):
        self._busy(self.b2, True)

        def ok(r):
            self._busy(self.b2, False)
            if r == "password":
                self.stack.setCurrentIndex(3); self.pw.setFocus()
            else:
                self.accept()
        run_async(self.bridge, self.service, self.service.sign_in_code(self.code.text()), ok,
                  lambda e: self._fail(self.b2, e))

    def _password(self):
        self._busy(self.b3, True)
        pw = self.pw.text()
        self.pw.clear()
        run_async(self.bridge, self.service, self.service.sign_in_password(pw),
                  lambda _: (self._busy(self.b3, False), self.accept()), lambda e: self._fail(self.b3, e))


# --------------------------------------------------------------------------- consent
CONSENT_METHODS = ["Said yes in a Telegram chat", "Replied YES to my permission request", "In person",
                   "Sign-up form / website", "Phone call", "Email", "Other"]


class ConsentDialog(QDialog):
    def __init__(self, parent, names: list[str]):
        super().__init__(parent)
        self.setWindowTitle("Mark as said YES")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        who = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        intro = QLabel(f"<b>{html.escape(who)}</b><br><br>Only mark people who told you they want your "
                       "updates. This is optional: you can send to open chats without it.")
        intro.setWordWrap(True)
        self.method = QComboBox(); self.method.addItems(CONSENT_METHODS)
        self.source = QLineEdit(); self.source.setPlaceholderText("e.g. Said 'yes send me deals' on Nov 20")
        f = QFormLayout(); f.addRow("How did they agree?", self.method); f.addRow("Note (required)", self.source)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok); bb.rejected.connect(self.reject)
        lay.addWidget(intro); lay.addLayout(f); lay.addWidget(bb)

    def _ok(self):
        if len(self.source.text().strip()) < 3:
            QMessageBox.warning(self, "Note needed", "Please write a short note about how they agreed. "
                                "It protects you if anyone ever complains."); return
        self.accept()

    def values(self) -> tuple[str, str]:
        return self.source.text().strip(), self.method.currentText()


class ContactEditDialog(QDialog):
    """Edit backup contact details (email / other contact / notes) or add a person."""

    def __init__(self, parent, contact: Optional[Contact] = None):
        super().__init__(parent)
        self.setWindowTitle("Contact details" if contact else "Add a person")
        f = QFormLayout(self)
        self.first = QLineEdit(contact.first_name if contact else "")
        self.last = QLineEdit(contact.last_name if contact else "")
        self.username = QLineEdit(("@" + contact.username) if contact and contact.username else "")
        self.phone = QLineEdit(contact.phone if contact else "")
        self.email = QLineEdit(contact.email if contact else "")
        self.other = QLineEdit(contact.other_contact if contact else "")
        self.other.setPlaceholderText("WhatsApp, Signal, Instagram…")
        self.notes = QLineEdit(contact.notes if contact else "")
        for lbl, w in [("First name", self.first), ("Last name", self.last), ("Telegram @username", self.username),
                       ("Phone", self.phone), ("Email", self.email), ("Other contact", self.other),
                       ("Notes", self.notes)]:
            f.addRow(lbl, w)
        hint = QLabel("Email and other contacts are your backup if Telegram ever restricts your account.")
        hint.setObjectName("hint"); hint.setWordWrap(True)
        f.addRow(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        f.addRow(bb)

    def values(self) -> dict:
        return {"first_name": self.first.text().strip(), "last_name": self.last.text().strip(),
                "username": self.username.text().strip(), "phone": self.phone.text().strip(),
                "email": self.email.text().strip(), "other_contact": self.other.text().strip(),
                "notes": self.notes.text().strip()}


# --------------------------------------------------------------------------- preview
class PreviewDialog(QDialog):
    def __init__(self, parent, kind: str, text: str, attachment: str, att_kind: str, sample: Optional[Contact],
                 queued: int, skipped: list[tuple[int, str]], est_text: str, names_by_id: dict[int, str],
                 recipients: Optional[list[str]] = None, hotcold_text: str = ""):
        super().__init__(parent)
        is_ann = kind == KIND_ANNOUNCEMENT
        self.setWindowTitle("Preview: check before sending" if is_ann else "Preview: permission request")
        self.setMinimumSize(560, 560)
        lay = QVBoxLayout(self)
        head = QLabel(f"<span style='font-size:13pt'><b>This is what "
                      f"{html.escape(sample.first_name or sample.display_name) if sample else 'each person'} "
                      f"will see:</b></span>")
        lay.addWidget(head)

        bubble = QTextBrowser()
        from ..formatting import to_display_html
        body = to_display_html(render(text, sample) if sample else text)
        bubble.setHtml(f"<div style='background:#effdde;padding:10px;border-radius:8px;font-size:11pt'>{body}</div>")
        if attachment:
            if att_kind == "image":
                pm = QPixmap(attachment)
                if not pm.isNull():
                    img = QLabel(); img.setPixmap(pm.scaled(360, 220, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    lay.addWidget(img)
            lay.addWidget(QLabel(f"📎 Attachment ({att_kind}): <b>{html.escape(Path(attachment).name)}</b>"))
        lay.addWidget(bubble, 1)

        summary = (f"<b>{queued}</b> {'person' if queued == 1 else 'people'} will get this, one at a time.")
        if skipped:
            summary += f" <b>{len(skipped)}</b> left out (see below)."
        s = QLabel(summary); s.setWordWrap(True)
        lay.addWidget(s)
        # estimated send time for the queued people, from the current pacing settings
        self.estimate = QLabel(est_text or "Estimated send time: —")
        self.estimate.setObjectName("estimate")
        self.estimate.setWordWrap(True)
        self.estimate.setStyleSheet("QLabel#estimate { background:#eef7fd; border:1px solid #b9def3; "
                                    "padding:6px; border-radius:4px; font-weight:bold; }")
        lay.addWidget(self.estimate)
        if recipients:
            head_txt = "<b>Who gets it</b>" + (f" &nbsp; {html.escape(hotcold_text)}" if hotcold_text else "")
            rl_lbl = QLabel(head_txt)
            rl_lbl.setToolTip("Hot = they've messaged you before. Cold = they never have. "
                              "Telegram is much stricter about messaging Cold contacts.")
            lay.addWidget(rl_lbl)
            self.recipients_list = QListWidget(); self.recipients_list.setMaximumHeight(110)
            self.recipients_list.addItems(recipients)
            lay.addWidget(self.recipients_list)
        if skipped:
            lst = QListWidget(); lst.setMaximumHeight(90)
            for cid, reason in skipped:
                lst.addItem(f"{names_by_id.get(cid, cid)}: {reason}")
            lay.addWidget(lst)

        self.chk = QCheckBox("I checked the message and the number of people. Send it." if is_ann else
                             "I understand each person gets this ONE time, sent slowly over several days")
        lay.addWidget(self.chk)
        row = QHBoxLayout()
        back = QPushButton("◀ Back to edit"); back.clicked.connect(self.reject)
        self.send = QPushButton(f"Send to {queued}" if is_ann else f"Start asking {queued}")
        self.send.setObjectName("primary"); self.send.setEnabled(False)
        self.send.clicked.connect(self.accept)
        self.chk.toggled.connect(lambda on: self.send.setEnabled(on and queued > 0))
        row.addWidget(back); row.addStretch(1); row.addWidget(self.send)
        lay.addLayout(row)


# --------------------------------------------------------------------------- progress
class ProgressWindow(QDialog):
    """Non-modal progress window. Closing it keeps sending in the background."""

    def __init__(self, parent, title: str, total: int, runner, storage=None, policy=None, kind: str = ""):
        super().__init__(parent)
        self.runner = runner
        self.storage = storage if storage is not None else getattr(runner, "storage", None)
        self.policy = policy if policy is not None else getattr(runner, "policy", None)
        self.kind = kind or getattr(runner, "kind", "")
        self.bid = getattr(runner, "bid", None)
        self.finished = False
        self.setWindowTitle(title)
        self.setMinimumSize(520, 480)
        self.setModal(False)
        lay = QVBoxLayout(self)
        self.status = QLabel("Starting…"); self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size:12pt")
        self.bar = QProgressBar(); self.bar.setRange(0, max(1, total)); self.bar.setValue(0)
        self.counts = QLabel("")
        self.eta = QLabel(""); self.eta.setObjectName("estimate")
        self.eta.setStyleSheet("QLabel#estimate { font-weight: bold; }")
        lay.addWidget(self.status); lay.addWidget(self.bar); lay.addWidget(self.counts); lay.addWidget(self.eta)
        cols = QHBoxLayout()
        left, right = QVBoxLayout(), QVBoxLayout()
        left.addWidget(QLabel("✅ Delivered")); self.ok_list = QListWidget(); left.addWidget(self.ok_list)
        right.addWidget(QLabel("❌ Not delivered")); self.bad_list = QListWidget(); right.addWidget(self.bad_list)
        cols.addLayout(left); cols.addLayout(right)
        lay.addLayout(cols, 1)
        row = QHBoxLayout()
        self.pause_btn = QPushButton("⏸ Pause"); self.pause_btn.clicked.connect(self._toggle_pause)
        self.cancel_btn = QPushButton("✖ Cancel"); self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(self._cancel)
        self.close_btn = QPushButton("Hide (keeps sending)"); self.close_btn.clicked.connect(self.hide)
        row.addWidget(self.pause_btn); row.addWidget(self.cancel_btn); row.addStretch(1); row.addWidget(self.close_btn)
        lay.addLayout(row)
        self.sent = self.failed = self.skipped = 0
        self.total = total
        self._countdown = 0
        self._wait_text = ""
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(1000)
        self._update_counts()
        self._update_eta()

    def _update_counts(self):
        done = self.sent + self.failed
        self.bar.setValue(done)
        self.counts.setText(f"{done} of {self.total} done: {self.sent} delivered, {self.failed} not delivered"
                            + (f", {self.skipped} skipped" if self.skipped else ""))

    def _tick(self):
        if self._countdown > 0 and not self.runner.paused:
            self._countdown -= 1
            self.status.setText(f"{self._wait_text}. Next message in {human_duration(self._countdown)}. "
                                "(The pause is on purpose, to protect your account.)")
        self._update_eta()

    def _pending(self) -> int:
        if self.storage is not None and self.bid is not None:
            try:
                return len(self.storage.pending_deliveries(self.bid))
            except Exception:
                pass
        return max(0, self.total - self.sent - self.failed - self.skipped)

    def _update_eta(self):
        """Live 'Est. time remaining' from the messages still waiting and the current pacing."""
        from ..throttle import remaining_label
        if self.finished or self.policy is None:
            self.eta.setText("Est. time remaining: —" if self.finished else "")
            return
        pending = self._pending()
        sent_today = 0
        if self.storage is not None:
            try:
                sent_today = self.storage.sent_today(self.kind or None)
            except Exception:
                sent_today = 0
        wait = self._countdown if (self._countdown > 0 and not self.runner.paused) else 0
        self.eta.setText(remaining_label(self.policy, pending, sent_today, paused=bool(self.runner.paused),
                                         current_wait=wait))

    def _toggle_pause(self):
        if self.runner.paused:
            self.runner.resume(); self.pause_btn.setText("⏸ Pause")
        else:
            self.runner.pause(); self.pause_btn.setText("▶ Resume")
        self._update_eta()

    def _cancel(self):
        if QMessageBox.question(self, "Cancel?", "Stop sending? People not reached yet will NOT get the message.",
                                QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            self.runner.cancel()
            self.status.setText("Cancelling…")

    def handle(self, ev: dict):
        t = ev["type"]
        if t == "sent":
            self.sent += 1; self.ok_list.addItem(ev["name"]); self.ok_list.scrollToBottom()
            self.status.setText(f"Sent to {ev['name']}")
        elif t == "failed":
            self.failed += 1; self.bad_list.addItem(f"{ev['name']}: {ev['error']}")
        elif t == "skipped":
            self.skipped += 1; self.bad_list.addItem(f"{ev['name']}: skipped ({ev['error']})")
        elif t == "waiting":
            self._countdown = int(ev["seconds"]); self._wait_text = ev.get("text") or "Waiting"
        elif t == "status":
            self.status.setText(ev.get("text", ""))
        elif t == "alert":
            QMessageBox.warning(self, "Telegram limit", ev["text"])
        elif t == "finished":
            self._countdown = 0
            label = BROADCAST_LABELS.get(ev["status"], ev["status"])
            self.status.setText(f"<b>{label}</b>. {html.escape(ev.get('text', ''))}")
            self.pause_btn.setEnabled(False); self.cancel_btn.setEnabled(False)
            self.close_btn.setText("Close")
            self.finished = True
            self.show(); self.raise_()
        self._update_counts()
        self._update_eta()


# --------------------------------------------------------------------------- history details
class DetailsDialog(QDialog):
    def __init__(self, parent, broadcast: dict, rows: list[dict]):
        super().__init__(parent)
        self.setWindowTitle(f"Broadcast #{broadcast['id']} details")
        self.setMinimumSize(720, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{local_time(broadcast['created_at'])}</b> · "
                             f"{BROADCAST_LABELS.get(broadcast['status'], broadcast['status'])} · "
                             f"{html.escape(broadcast.get('status_detail') or '')}"))
        from .editor import MessageEditor
        txt = MessageEditor(); txt.set_stored_text(broadcast["text"]); txt.setReadOnly(True); txt.setMaximumHeight(110)
        lay.addWidget(txt)
        if broadcast.get("attachment_path"):
            lay.addWidget(QLabel(f"📎 {html.escape(Path(broadcast['attachment_path']).name)}"))
        tbl = QTableWidget(len(rows), 4)
        tbl.setHorizontalHeaderLabels(["Person", "Result", "Time", "Details"])
        for i, r in enumerate(rows):
            name = f"{r['first_name']} {r['last_name']}".strip() or ("@" + r["username"] if r["username"] else r["phone"])
            for j, val in enumerate([name, r["status"], local_time(r["sent_at"]), r["error"] or ""]):
                tbl.setItem(i, j, QTableWidgetItem(val))
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.resizeColumnsToContents()
        lay.addWidget(tbl, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close); bb.rejected.connect(self.reject)
        lay.addWidget(bb)
