"""Shared headless-GUI helpers (offscreen Qt, offline demo service)."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


def app():
    return QApplication.instance() or QApplication([])


def wait_until(cond, timeout=60):
    a = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        a.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    a.processEvents()
    return bool(cond())


def demo_loaded(storage, w, n=20) -> bool:
    """True once the demo contacts are saved AND both recipient lists have been filled.

    Waiting only for the database rows is racy: the GUI callback that fills the lists runs a
    moment later on the GUI thread.
    """
    return (len(storage.list_contacts()) == n and w.send_list.list.count() == n
            and w.ask_list.list.count() == n and "Loading" not in w.statusBar().currentMessage())


def make_window(storage, monkeypatch, n=20):
    app()
    from tgbroadcast.demo_service import DemoTelegramService
    from tgbroadcast.gui import main_window as mw
    monkeypatch.setattr(mw.PreviewDialog, "exec", lambda self: (self.chk.setChecked(True), 1)[1])
    monkeypatch.setattr(mw, "info_box", lambda *a, **k: None)
    monkeypatch.setattr(mw, "error_box", lambda *a, **k: (_ for _ in ()).throw(AssertionError(a[2])))
    svc = DemoTelegramService(storage, fail_rate=0.0)
    w = mw.MainWindow(storage, svc, demo=True)
    w.show()
    w.start()
    assert wait_until(lambda: demo_loaded(storage, w, n))
    return w, svc


def close_window(w, svc):
    if w.active and w.active.get("runner"):
        w.active["runner"].cancel()
        wait_until(lambda: w.active is None, timeout=20)
    w.active = None
    w.close()
    svc.worker.stop()
    try:
        svc.worker.thread.join(5)
    except Exception:
        pass
    w.deleteLater()                 # kills the window's timers before the test database closes
    QApplication.instance().processEvents()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
