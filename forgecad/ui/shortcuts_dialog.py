# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Keyboard Shortcuts window: every command, its keys, and a box to press new ones."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QKeySequenceEdit,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from forgecad.ui.shortcuts import ShortcutError, ShortcutManager


class ShortcutsDialog(QDialog):
    def __init__(self, manager: ShortcutManager, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.resize(760, 560)
        self.m = manager
        # answers the dialog asks for (tests replace these)
        self.ask_take = lambda keys, other: QMessageBox.question(
            self, "Keys already used", f"{keys} is used by {other}. Move it to this command?") \
            == QMessageBox.StandardButton.Yes
        self.ask_path = self._ask_path
        lay = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a command or keys (e.g. extrude, Ctrl+E)")
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Command", "Menu", "Keys"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._on_row)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(QLabel("New keys:"))
        self.keys = QKeySequenceEdit()
        self.keys.setMaximumSequenceLength(1) if hasattr(self.keys, "setMaximumSequenceLength") else None
        row.addWidget(self.keys, 1)
        for text, slot in (("Set", self.set_current), ("No Keys", self.clear_current),
                           ("Default", self.reset_current)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bottom = QHBoxLayout()
        for text, slot in (("Reset All to Defaults", self.reset_all), ("Import...", self.import_file),
                           ("Export...", self.export_file)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bottom.addWidget(b)
        bottom.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        lay.addLayout(bottom)
        self.refresh()

    # ---- table ------------------------------------------------------------------------------
    def refresh(self) -> None:
        current = self.current()
        ids = sorted(self.m.commands, key=lambda c: (self.m.commands[c]["menu"], self.m.commands[c]["name"]))
        self.table.setRowCount(len(ids))
        clash = {c for _k, cs in self.m.conflicts() for c in cs}
        for r, cid in enumerate(ids):
            c = self.m.commands[cid]
            keys = self.m.keys(cid)
            cells = [c["name"], c["menu"], keys + ("  (changed)" if cid in self.m.custom else "")]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, cid)
                if cid in clash:
                    item.setForeground(Qt.GlobalColor.red)
                self.table.setItem(r, col, item)
        self._filter(self.search.text())
        if current:
            self.select(current)
        conflicts = self.m.conflicts()
        if conflicts:
            self.status.setText("Shared keys do nothing until one command gives them up: " + "; ".join(
                f"{k}: " + ", ".join(self.m.commands[c]["name"] for c in cs) for k, cs in conflicts))

    def _filter(self, text: str) -> None:
        t = text.strip().lower()
        for r in range(self.table.rowCount()):
            row = " ".join(self.table.item(r, c).text().lower() for c in range(3))
            self.table.setRowHidden(r, bool(t) and t not in row)

    def select(self, cid: str) -> None:
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == cid:
                self.table.selectRow(r)
                self.table.scrollToItem(self.table.item(r, 0))
                return

    def current(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None

    def _on_row(self) -> None:
        cid = self.current()
        if cid:
            c = self.m.commands[cid]
            self.keys.setKeySequence(self.m.keys(cid))
            self.status.setText(f"{c['name']}: default keys {c['default'] or 'none'}. Click the box and press "
                                "the keys you want, then Set.")

    # ---- changes ------------------------------------------------------------------------
    def _change(self, run, done: str) -> None:
        try:
            run()
            self.m.save()
        except ShortcutError as exc:
            self.status.setText(str(exc))
            return
        self.refresh()
        self.status.setText(done)

    def set_keys(self, cid: str, keys: str) -> None:
        name = self.m.commands[cid]["name"]
        other = self.m.owner(keys, besides=cid)
        if other and not self.ask_take(keys, self.m.commands[other]["name"]):
            self.status.setText(f"{keys} stays with {self.m.commands[other]['name']}.")
            return
        self._change(lambda: self.m.set(cid, keys, take=True),
                     f"{name}: {keys or 'no keys'}" + (f" (taken from {self.m.commands[other]['name']})" if other else "")
                     + ".")

    def set_current(self) -> None:
        cid = self.current()
        if not cid:
            self.status.setText("Choose a command in the list first.")
            return
        from forgecad.ui.shortcuts import keys_text
        keys = keys_text(self.keys.keySequence())
        if not keys:
            self.status.setText("Click the keys box and press the keys first (or use No Keys).")
            return
        self.set_keys(cid, keys)

    def clear_current(self) -> None:
        cid = self.current()
        if cid:
            self._change(lambda: self.m.set(cid, ""), f"{self.m.commands[cid]['name']}: no keys.")

    def reset_current(self) -> None:
        cid = self.current()
        if cid:
            self._change(lambda: self.m.reset(cid), f"{self.m.commands[cid]['name']}: default keys again.")

    def reset_all(self) -> None:
        self._change(lambda: self.m.reset(), "Every command has its default keys again.")

    # ---- files ----------------------------------------------------------------------------
    def _ask_path(self, save: bool) -> str:
        f = QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName
        path, _ = f(self, "Export shortcuts" if save else "Import shortcuts", "forgecad-shortcuts.json",
                    "Shortcuts (*.json)")
        return path

    def export_file(self) -> None:
        path = self.ask_path(True)
        if path:
            self._change(lambda: self.m.save(path), f"Exported {len(self.m.custom)} changed shortcut(s) to {path}.")

    def import_file(self) -> None:
        path = self.ask_path(False)
        if not path:
            return
        skipped = []

        def run():
            skipped.extend(self.m.load(path))
        self._change(run, f"Imported shortcuts from {path}." +
                     (f" Not in this version, skipped: {', '.join(skipped)}." if skipped else ""))
