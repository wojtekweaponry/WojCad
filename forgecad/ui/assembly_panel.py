# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""The assembly's parts list: one row per part with a check box to show or hide it,
its mates underneath, and a right-click menu (edit the part, hide others, show all,
ground). The panel only reports what was asked; the window changes the assembly."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMenu, QTreeWidget, QTreeWidgetItem

from forgecad.ui.icons import icon

_NAME = Qt.ItemDataRole.UserRole


class AssemblyPanel(QTreeWidget):
    visibilityChanged = Signal(str, bool)     # part name, shown
    actionRequested = Signal(str, list)       # action, part names

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderLabels(["Part", "Placed by"])
        self.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.itemChanged.connect(self._changed)
        self._filling = False

    def show_assembly(self, asm, report_lines=()) -> None:
        self._filling = True
        self.clear()
        how = {}
        for line in report_lines:
            name, _sep, rest = line.partition(": ")
            how[name] = rest
        for comp in asm.components:
            item = QTreeWidgetItem(self, [comp.name + ("  (grounded)" if comp.grounded else ""),
                                          how.get(comp.name, "")])
            item.setData(0, _NAME, comp.name)
            item.setIcon(0, icon("ground" if comp.grounded else "asm_add"))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Unchecked if comp.hidden else Qt.CheckState.Checked)
            for m in asm.mates:
                if comp.name in (m.a, m.b):
                    other = m.b if m.a == comp.name else m.a
                    stops = "" if not m.limits else "limits " + " to ".join("any" if v is None else f"{v:g}"
                                                                             for v in m.limits)
                    child = QTreeWidgetItem(item, [f"{m.kind} with {other}", stops])
                    child.setIcon(0, icon({"rigid": "rigid", "turn": "angle"}.get(m.kind, m.kind if m.kind in (
                        "mate", "align", "axial", "connect", "parallel", "angle", "tangent", "center") else "mate")))
                    child.setFlags(Qt.ItemFlag.ItemIsEnabled)
        for c in asm.couplings:
            d, f = asm.mates[c["driver"]], asm.mates[c["follower"]]
            how = "table" if c["kind"] == "cam" else f"{c['ratio']:.4g} : 1"
            row = QTreeWidgetItem(self, [f"{c['kind'].capitalize()} coupling: {f.a} follows {d.a}", how])
            row.setIcon(0, icon("angle"))
            row.setFlags(Qt.ItemFlag.ItemIsEnabled)
        if asm.explode:
            ex = QTreeWidgetItem(self, [f"Exploded view: {len(asm.explode)} step(s)"
                                        + ("  (showing)" if asm.exploded else ""), ""])
            ex.setIcon(0, icon("move"))
            for k, step in enumerate(asm.explode, 1):
                d = ", ".join(f"{v:g}" for v in step["move"])
                QTreeWidgetItem(ex, [f"{k}. {', '.join(step['parts'])}", f"move {d} mm"])
        self.expandToDepth(0)
        self.resizeColumnToContents(0)
        self._filling = False

    def selected_names(self) -> list:
        return [i.data(0, _NAME) for i in self.selectedItems() if i.data(0, _NAME)]

    def _changed(self, item, column) -> None:
        if self._filling or column != 0 or not item.data(0, _NAME):
            return
        self.visibilityChanged.emit(item.data(0, _NAME), item.checkState(0) == Qt.CheckState.Checked)

    def _menu(self, pos) -> None:
        item = self.itemAt(pos)
        if item is not None and item.data(0, _NAME) and not item.isSelected():
            self.clearSelection()
            item.setSelected(True)
        names = self.selected_names()
        menu = QMenu(self)
        for action, text, needs in (("edit", "Edit Part", True), ("isolate", "Hide Others", True),
                                    ("hide", "Hide", True), ("show_all", "Show All Parts", False),
                                    ("ground", "Ground / Unground", True),
                                    ("explode", "Explode These Parts...", True)):
            act = menu.addAction(text)
            act.setEnabled(bool(names) or not needs)
            act.triggered.connect(lambda _c=False, a=action: self.actionRequested.emit(a, self.selected_names()))
        menu.exec(self.viewport().mapToGlobal(pos))
