# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""The application's look: Fusion style, a light blue-grey palette and a few
style rules for panels. Applied once at start-up."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

STYLE = """
QMainWindow { background: #eef2f6; }
QDockWidget { font-weight: 600; color: #2b3a4a; }
QDockWidget::title { background: #e3e9ef; padding: 4px 8px; border-bottom: 1px solid #c6d0da; }
QTreeWidget, QTableWidget, QPlainTextEdit { border: 1px solid #c6d0da; background: #ffffff;
                                            selection-background-color: #cfe0f3; selection-color: #10263d; }
QTreeWidget::item { padding: 2px 0; }
QHeaderView::section { background: #eef2f6; border: none; border-bottom: 1px solid #c6d0da; padding: 3px 6px;
                       color: #5d6d7e; }
QStatusBar { background: #e3e9ef; color: #2b3a4a; border-top: 1px solid #c6d0da; }
QToolBar#ViewBar { background: transparent; border: none; spacing: 1px; }
QSplitter::handle { background: #d5dde5; }
QTabBar::tab { padding: 4px 12px; }
"""


def apply(app) -> None:
    app.setStyle("Fusion")
    pal = app.palette()
    for role, colour in ((QPalette.ColorRole.Window, "#eef2f6"), (QPalette.ColorRole.Base, "#ffffff"),
                         (QPalette.ColorRole.AlternateBase, "#f4f7fa"), (QPalette.ColorRole.Button, "#e9eef3"),
                         (QPalette.ColorRole.Highlight, "#2f6fb0"), (QPalette.ColorRole.HighlightedText, "#ffffff"),
                         (QPalette.ColorRole.Text, "#1f2d3a"), (QPalette.ColorRole.WindowText, "#1f2d3a"),
                         (QPalette.ColorRole.ButtonText, "#1f2d3a"), (QPalette.ColorRole.ToolTipBase, "#fffbe6")):
        pal.setColor(role, QColor(colour))
    app.setPalette(pal)
    app.setStyleSheet(STYLE)
