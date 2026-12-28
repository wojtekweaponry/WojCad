# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Tabbed command ribbon: pages of labelled groups holding large buttons (icon over
text) and columns of small buttons (icon beside text). Every button shows an
existing QAction, so menus, shortcuts and enabled state stay in one place."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

from forgecad.ui.icons import icon

STYLE = """
QTabWidget#Ribbon::pane { border: none; border-top: 1px solid #c6d0da; background: #f7f9fb; }
QTabWidget#Ribbon > QTabBar::tab { padding: 5px 16px; margin-right: 1px; border: none; color: #2b3a4a;
                                   background: transparent; font-weight: 500; }
QTabWidget#Ribbon > QTabBar::tab:selected { background: #f7f9fb; border: 1px solid #c6d0da;
                                            border-bottom: 2px solid #f7f9fb; color: #10426e; }
QTabWidget#Ribbon > QTabBar::tab:hover:!selected { background: #e6edf4; }
QFrame#RibbonGroup { border-right: 1px solid #d5dde5; }
QLabel#RibbonGroupTitle { color: #5d6d7e; font-size: 11px; }
QToolButton { border: 1px solid transparent; border-radius: 4px; padding: 2px; color: #1f2d3a; }
QToolButton:hover { background: #e3ecf6; border-color: #b9cde3; }
QToolButton:pressed, QToolButton:checked { background: #cfe0f3; border-color: #8fb3d9; }
QToolButton:disabled { color: #9aa6b2; }
"""


class RibbonButton(QToolButton):
    """Shows its action but keeps its own short label when the action changes."""

    def __init__(self, label: str = ""):
        super().__init__()
        self._label = label

    def actionEvent(self, event) -> None:
        super().actionEvent(event)
        if self._label:
            self.setText(self._label)


class RibbonGroup(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("RibbonGroup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 2, 6, 0)
        outer.setSpacing(0)
        self._row = QHBoxLayout()
        self._row.setSpacing(2)
        outer.addLayout(self._row, 1)
        label = QLabel(title)
        label.setObjectName("RibbonGroupTitle")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(label)
        self._column: QVBoxLayout | None = None
        self.buttons: list[QToolButton] = []

    def _button(self, action: QAction, text: str, icon_name: str, large: bool) -> QToolButton:
        b = RibbonButton(text)
        b.setDefaultAction(action)
        if icon_name:
            action.setIcon(icon(icon_name))           # menus show the same icon
        b.setText(text or action.text().replace("&", ""))
        b.setToolTip(action.text().replace("&", "") + (f"  ({action.shortcut().toString()})"
                                                       if not action.shortcut().isEmpty() else ""))
        if large:
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(32, 32))
            b.setMinimumWidth(54)
            b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        else:
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setIconSize(QSize(16, 16))
            b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        b.setAutoRaise(True)
        self.buttons.append(b)
        return b

    def large(self, action: QAction, text: str = "", icon_name: str = "") -> QToolButton:
        self._column = None
        b = self._button(action, text, icon_name, True)
        self._row.addWidget(b)
        return b

    def small(self, action: QAction, text: str = "", icon_name: str = "") -> QToolButton:
        """Small buttons stack three to a column."""
        if self._column is None or self._column.count() >= 3:
            holder = QWidget()
            self._column = QVBoxLayout(holder)
            self._column.setContentsMargins(0, 0, 0, 0)
            self._column.setSpacing(0)
            self._column.setAlignment(Qt.AlignmentFlag.AlignTop)
            self._row.addWidget(holder)
        b = self._button(action, text, icon_name, False)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._column.addWidget(b)
        return b

    def grid(self, items, columns: int) -> None:
        """Icon-only buttons in a grid (sketch relationships)."""
        self._column = None
        holder = QWidget()
        g = QGridLayout(holder)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(0)
        for i, (action, icon_name) in enumerate(items):
            b = self._button(action, "", icon_name, False)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            b.setIconSize(QSize(20, 20))
            g.addWidget(b, i // columns, i % columns)
        self._row.addWidget(holder)


class RibbonPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(4, 2, 4, 2)
        self._layout.setSpacing(4)
        self._layout.addStretch(1)
        self.groups: list[RibbonGroup] = []

    def group(self, title: str) -> RibbonGroup:
        g = RibbonGroup(title)
        self._layout.insertWidget(self._layout.count() - 1, g)
        self.groups.append(g)
        return g


class Ribbon(QTabWidget):
    HEIGHT = 118

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Ribbon")
        self.setStyleSheet(STYLE)
        self.setDocumentMode(True)
        self.setFixedHeight(self.HEIGHT)
        self.pages: dict[str, RibbonPage] = {}

    def page(self, title: str) -> RibbonPage:
        if title not in self.pages:
            self.pages[title] = RibbonPage()
            self.addTab(self.pages[title], title)
        return self.pages[title]

    def show_page(self, title: str) -> None:
        if title in self.pages:
            self.setCurrentWidget(self.pages[title])

    def actions_shown(self) -> set:
        return {b.defaultAction() for p in self.pages.values() for g in p.groups for b in g.buttons}
