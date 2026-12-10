"""Entry point: python -m tgbroadcast [--demo] [--smoke-test]"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tgbroadcast")
    ap.add_argument("--demo", action="store_true", help="offline demo with fake contacts; sends nothing")
    ap.add_argument("--smoke-test", action="store_true", help="build the window, then exit (CI/headless check)")
    ap.add_argument("--self-check", action="store_true",
                    help="check that Telegram library and the secure credential store work, then exit")
    args = ap.parse_args(argv)

    if args.self_check:
        return self_check()

    if args.demo:
        from .paths import app_dir
        os.environ["TGB_HOME"] = str(app_dir() / "demo")

    from .logging_setup import setup_logging
    log = setup_logging()
    from . import APP_NAME, __version__
    log.info("starting %s %s demo=%s", APP_NAME, __version__, args.demo)

    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)

    def excepthook(t, v, tb):
        logging.getLogger("tgb").critical("unhandled error:\n%s", "".join(traceback.format_exception(t, v, tb)))
        try:
            QMessageBox.critical(None, "Unexpected error",
                                 f"Something went wrong: {v}\n\nDetails were written to the log file "
                                 "(Help → Open log folder).")
        except Exception:
            pass
    sys.excepthook = excepthook

    from .gui.common import STYLE
    app.setStyleSheet(STYLE)
    try:
        from pathlib import Path
        from PySide6.QtGui import QIcon
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        icon = base / "assets" / "icon.png"
        if icon.exists():
            app.setWindowIcon(QIcon(str(icon)))
    except Exception:
        pass

    from .paths import db_path
    from .storage import Storage
    try:
        storage = Storage(db_path())
    except Exception as e:
        log.exception("cannot open database")
        QMessageBox.critical(None, APP_NAME, f"Could not open the data file:\n{db_path()}\n\n{e}")
        return 1

    if args.demo:
        from .demo_service import DemoTelegramService
        service = DemoTelegramService(storage)
    else:
        from .secrets_store import SecretStore, SecretStoreError
        from .telegram_service import TelegramService
        try:
            secrets = SecretStore()
        except SecretStoreError as e:
            QMessageBox.critical(None, APP_NAME, str(e))
            return 1
        service = TelegramService(storage, secrets)

    from .gui.main_window import MainWindow
    win = MainWindow(storage, service, demo=args.demo)
    win.show()
    if args.smoke_test:
        log.info("smoke test OK")
        win.close()
        return 0
    win.start()
    rc = app.exec()
    storage.close()
    return rc


def self_check() -> int:
    """Verify bundled dependencies (useful after building the .exe). Prints results; exit 0 = OK."""
    ok = True
    lines = []
    try:
        import telethon
        from telethon.sessions import StringSession  # noqa
        from telethon import errors  # noqa
        lines.append(f"telethon {telethon.__version__}: OK")
    except Exception as e:
        ok = False
        lines.append(f"telethon: FAILED {e}")
    try:
        import keyring
        kr = keyring.get_keyring()
        name = type(kr).__module__ + "." + type(kr).__name__
        good = "fail" not in name.lower() and "null" not in name.lower()
        if sys.platform == "win32":
            good = good and "Windows" in name
        lines.append(f"credential store {name}: {'OK' if good else 'NOT AVAILABLE'}")
        ok = ok and (good or sys.platform != "win32")
    except Exception as e:
        ok = False
        lines.append(f"keyring: FAILED {e}")
    try:
        from PySide6 import __version__ as qtv
        lines.append(f"PySide6 {qtv}: OK")
    except Exception as e:
        ok = False
        lines.append(f"PySide6: FAILED {e}")
    from .paths import app_dir
    lines.append(f"data folder: {app_dir()}")
    text = "\n".join(lines) + f"\nRESULT: {'OK' if ok else 'PROBLEM'}"
    try:
        print(text)
    except Exception:
        pass
    try:
        (app_dir() / "self-check.txt").write_text(text, encoding="utf-8")
    except Exception:
        pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
