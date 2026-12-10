"""Generate docs/img screenshots from the offline demo (headless). Sends nothing."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["TGB_HOME"] = tempfile.mkdtemp()

from PySide6.QtWidgets import QApplication  # noqa
from PySide6.QtGui import QColor, QImage, QPainter, QFont  # noqa

from tgbroadcast.demo_service import DemoTelegramService  # noqa
from tgbroadcast.gui import main_window as mw  # noqa
from tgbroadcast.gui.common import STYLE  # noqa
from tgbroadcast.gui.dialogs import ConsentDialog, LoginDialog, PreviewDialog  # noqa
from tgbroadcast.storage import KIND_ANNOUNCEMENT, Storage, utcnow  # noqa
from tgbroadcast.consent import process_reply  # noqa

OUT = ROOT / "docs" / "img"
OUT.mkdir(parents=True, exist_ok=True)
app = QApplication([])
app.setStyleSheet(STYLE)
f = app.font(); f.setPointSize(10); app.setFont(f)


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents(); time.sleep(0.01)


def shot(widget, name):
    pump(0.2)
    widget.grab().save(str(OUT / name))
    print("saved", name)


storage = Storage(Path(os.environ["TGB_HOME"]) / "data.db")
svc = DemoTelegramService(storage, fail_rate=0.0)
mw.info_box = lambda *a, **k: None
win = mw.MainWindow(storage, svc, demo=True)
win.resize(1100, 700)
win.show()
win.start()
while len(storage.list_contacts()) < 20:
    pump(0.1)
win.account_lbl.setText("📨 Rosa's Boutique")

contacts = storage.list_contacts()
for c in contacts[:3]:
    storage.mark_subscribed(c.id, "Said yes in chat", "Said yes in a Telegram chat")
for c in contacts[7:12]:
    storage.mark_invited(c.id)
process_reply(storage, contacts[7].id, "YES")
process_reply(storage, contacts[8].id, "Yes please!")
process_reply(storage, contacts[9].id, "stop")
storage.mark_opted_out(contacts[12].id, "Asked me in person", "manual")
storage.set_setting("last_backup_at", "")
# a finished broadcast for history
bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "Black Friday: 30% off everything until Sunday!\n\nReply STOP to unsubscribe.",
                                     [c.id for c in contacts[:7]], confirmed=True)
for c in contacts[:6]:
    storage.record_delivery(bid, c.id, "sent")
storage.record_delivery(bid, contacts[6].id, "failed", "Their privacy settings don't allow messages")
storage.set_broadcast_status(bid, "completed", "Done.")
win.refresh_all()

# Login
dlg = LoginDialog(win, svc, win.bridge); dlg.stack.setCurrentIndex(0); dlg.resize(500, 260); dlg.show(); shot(dlg, "01_login_keys.png")
dlg.stack.setCurrentIndex(1); shot(dlg, "02_login_phone.png")
dlg.stack.setCurrentIndex(2); shot(dlg, "03_login_code.png"); dlg.close()

# Send tab
win.tabs.setCurrentIndex(0)
img = Path(os.environ["TGB_HOME"]) / "sale-flyer.jpg"
q = QImage(600, 400, QImage.Format_RGB32); q.fill(QColor("#ff7a59"))
p = QPainter(q); p.setPen(QColor("white")); fnt = QFont(); fnt.setPointSize(48); fnt.setBold(True); p.setFont(fnt)
p.drawText(q.rect(), 0x84, "SALE 30%"); p.end(); q.save(str(img))
win.msg.setPlainText("Hi {first_name}! 🎉 Our holiday sale starts Friday: 30% off everything in store and online.\n\nSee you there!")
win.attachment = str(img); win.att_lbl.setText("image: sale-flyer.jpg (0.1 MB)"); win.att_rm.show()
storage.create_group("VIP customers", [c.id for c in contacts[:4]]); win.refresh_send_list()
win.demo = False; win._update_send_estimate()
shot(win, "04_send_tab.png")
# stale follow-up: they haven't replied in 30 days
from tgbroadcast.filters import F_NO_REPLY
win.filter_combo.setCurrentIndex(win.filter_combo.findData(F_NO_REPLY)); win.days_combo.setCurrentText("30")
win.msg.setPlainText("Hi {first_name}, it's been a while! Just checking in. Anything I can help you with this month?")
win._clear_attachment(); win._update_send_estimate()
shot(win, "04b_send_stale_filter.png")
win.filter_combo.setCurrentIndex(0)
win.msg.setPlainText("Hi {first_name}! 🎉 Our holiday sale starts Friday: 30% off everything in store and online.\n\nSee you there!")
win.attachment = str(img); win.att_lbl.setText("image: sale-flyer.jpg (0.1 MB)"); win.att_rm.show()
win._update_send_estimate()

# Preview
queued, skipped, _ = storage.check_recipients(KIND_ANNOUNCEMENT, win._final_text(),
                                              win.send_list.ordered_selection() + win.send_list.left_out_ids(), str(img))
names = {c.id: c.display_name for c in storage.list_contacts()}
pv = PreviewDialog(win, KIND_ANNOUNCEMENT, win._final_text(), str(img), "image", storage.get_contact(queued[0]),
                   len(queued), skipped, win._estimate(KIND_ANNOUNCEMENT, len(queued)), names)
pv.chk.setChecked(True); pv.resize(580, 640); pv.show(); shot(pv, "05_preview.png"); pv.close()
win.demo = True

# Progress (real demo run)
win.preview_btn.click() if False else None
mw.PreviewDialog.exec = lambda self: (self.chk.setChecked(True), 1)[1]
win._preview_announcement()
t0 = time.time()
while time.time() - t0 < 4:
    pump(0.1)
shot(win.active["window"], "06_progress.png")
while win.active:
    pump(0.2)

# Ask tab
win.demo = False
win.tabs.setCurrentIndex(1); win.refresh_all(); win.ask_list._set_all(True); shot(win, "07_ask_tab.png")
# People tab
win.tabs.setCurrentIndex(2); win.refresh_all(); shot(win, "08_people_tab.png")
cd = ConsentDialog(win, ["Tara Byrne"]); cd.source.setText("Said 'yes send me deals' at the shop on Nov 20"); cd.show(); shot(cd, "09_mark_subscribed.png"); cd.close()
# History
win.tabs.setCurrentIndex(3); win.refresh_all(); shot(win, "10_history_tab.png")
# Settings
win.tabs.setCurrentIndex(4); shot(win, "11_settings_tab.png")
svc.worker.stop()
print("done")
