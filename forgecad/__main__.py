# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Application entry point:  python -m forgecad [document.fcad]"""
from __future__ import annotations

import logging
import os
import sys


def _configure_logging() -> str:
    from forgecad.app_info import user_data_dir
    path = str(user_data_dir() / "forgecad.log")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(path, encoding="utf-8")])
    return path


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    log_path = _configure_logging()
    if sys.platform.startswith("linux"):
        # The OCCT viewer needs an X11 window; under Wayland this selects XWayland.
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print("PySide6 is not installed. Run:  pip install -r requirements.txt", file=sys.stderr)
        return 1

    from forgecad.app_info import APP_NAME, ORG_NAME

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    from forgecad.ui import theme
    theme.apply(app)

    def excepthook(exc_type, exc, tb):
        logging.getLogger("forgecad").critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        QMessageBox.critical(None, APP_NAME,
                             "An unexpected internal error occurred.\n\n"
                             f"Details were written to:\n{log_path}")

    sys.excepthook = excepthook

    try:
        from forgecad.kernel.occt_kernel import OcctKernel
        kernel = OcctKernel()
    except ImportError as exc:
        logging.getLogger("forgecad").exception("OCCT bindings failed to import")
        QMessageBox.critical(None, APP_NAME,
                             "The OCCT geometry kernel could not be loaded.\n\n"
                             "Install it with:  pip install -r requirements.txt\n\n"
                             f"({exc})")
        return 1

    from forgecad.app_info import user_data_dir
    from forgecad.document.recovery import RecoveryStore
    from forgecad.ui.main_window import MainWindow
    from forgecad.ui.qt_lock import QtLock

    try:
        store = RecoveryStore(str(user_data_dir() / "recovery"), QtLock)
    except OSError:
        logging.getLogger("forgecad").exception("Crash recovery unavailable")
        store = None
    seconds = int(os.environ.get("FORGECAD_AUTOSAVE_SECONDS", "60") or 0)
    window = MainWindow(kernel, use_3d_viewport=os.environ.get("FORGECAD_NO_VIEWPORT") != "1",
                        recovery_store=store, autosave_seconds=seconds)
    window.show()
    recovered = window.offer_recovery()
    if len(argv) > 1 and not recovered:
        window.open_document(argv[1])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
