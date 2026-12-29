# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Feature tree and property editor. Both only read the document and emit requests."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from forgecad.ui.widgets import LengthSpinBox
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from forgecad.features.base import Feature, FeatureStatus
from forgecad.features.builtin import ImportedBodyFeature, SketchFeature

_STATUS_COLOURS = {FeatureStatus.FAILED: QColor(190, 30, 30), FeatureStatus.BLOCKED: QColor(200, 110, 0),
                   FeatureStatus.SUPPRESSED: QColor(130, 130, 130)}
_ID_ROLE = Qt.ItemDataRole.UserRole


class FeatureTree(QTreeWidget):
    featureSelected = Signal(str)      # "" when nothing is selected
    featureActivated = Signal(str)     # double-click
    menuRequested = Signal(str, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderLabels(["Model", "Status"])
        from PySide6.QtWidgets import QHeaderView
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.setColumnWidth(0, 170)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_menu)
        self.itemSelectionChanged.connect(lambda: self.featureSelected.emit(self.selected_id()))
        self.itemDoubleClicked.connect(lambda item, _c: self._emit_if_feature(self.featureActivated, item))

    def selected_id(self) -> str:
        items = self.selectedItems()
        return (items[0].data(0, _ID_ROLE) or "") if items else ""

    def _emit_if_feature(self, signal, item) -> None:
        fid = item.data(0, _ID_ROLE)
        if fid:
            signal.emit(fid)

    def _on_menu(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        if item is not None and item.data(0, _ID_ROLE):
            self.menuRequested.emit(item.data(0, _ID_ROLE), self.viewport().mapToGlobal(pos))

    ICONS = {"sketch": "sketch", "extrude": "extrude", "relation": "rel_coplanar", "ref_plane": "plane_offset",
             "thin_extrude": "thin", "rib": "rib", "revolve": "revolve", "boolean": "boolean",
             "imported_body": "import", "fillet": "fillet", "pattern": "pattern_linear", "move_body": "move",
             "scale_body": "scale", "plane_cut": "plane_cut", "dimension": "drive_dim", "mesh_to_features": "mesh",
             "merge_faces": "cleanup", "helical_sweep": "helix", "thread_hole": "thread", "edit_cut": "edit_pocket",
             "resize_round": "resize_round", "stretch": "stretch", "edit_hole": "edit_hole", "hole": "hole",
             "push_pull": "pushpull", "remove_faces": "remove_faces", "shell": "shell", "loft": "loft",
             "draft": "plane_angle", "sweep": "sweep"}

    def populate(self, document, select_id: str | None = None) -> None:
        from forgecad.ui.icons import icon
        keep = select_id if select_id is not None else self.selected_id()
        self.blockSignals(True)
        self.clear()
        history = QTreeWidgetItem(self, ["History", ""])
        bodies = QTreeWidgetItem(self, ["Bodies", ""])
        current_bodies = {f.id for f in document.bodies()}
        to_select = None
        for feature in document.features:
            item = QTreeWidgetItem(history, [f"{feature.name}  ({feature.display_type})", feature.status.value])
            item.setData(0, _ID_ROLE, feature.id)
            item.setIcon(0, icon(self.ICONS.get(feature.type_name, "")))
            item.setToolTip(0, feature.message or feature.status.value)
            item.setToolTip(1, feature.message or feature.status.value)
            colour = _STATUS_COLOURS.get(feature.status)
            if colour:
                item.setForeground(0, QBrush(colour))
                item.setForeground(1, QBrush(colour))
            for dep_id in feature.dependencies():
                dep = document.find(dep_id)
                child = QTreeWidgetItem(item, [f"uses {dep.name if dep else 'missing ' + dep_id}", ""])
                child.setFlags(Qt.ItemFlag.ItemIsEnabled)
                child.setForeground(0, QBrush(QColor(110, 110, 120)))
            if feature.id == keep:
                to_select = item
            if feature.id in current_bodies:
                state = "last valid shape" if feature.result_is_stale else "OK"
                body = QTreeWidgetItem(bodies, [f"Body of {feature.name}", state])
                body.setData(0, _ID_ROLE, feature.id)
                body.setIcon(0, icon("view_iso"))
        self.expandAll()
        if to_select is not None:
            self.setCurrentItem(to_select)
        self.blockSignals(False)


class PropertyEditor(QWidget):
    paramsEdited = Signal(str, dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self._title = QLabel("Nothing selected")
        self._title.setStyleSheet("font-weight: bold;")
        self._form = QFormLayout()
        self._apply = QPushButton("Apply")
        self._apply.clicked.connect(self._on_apply)
        self._info = QLabel("")
        self._info.setWordWrap(True)
        self._info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._title)
        layout.addLayout(self._form)
        layout.addWidget(self._apply)
        layout.addWidget(self._info)
        layout.addStretch(1)
        self._feature_id = ""
        self._editors: dict[str, QWidget] = {}
        self._original: dict[str, object] = {}
        self._apply.hide()

    def show_feature(self, feature: Feature | None) -> None:
        while self._form.rowCount():
            self._form.removeRow(0)
        self._editors, self._original = {}, {}
        self._feature_id = feature.id if feature else ""
        if feature is None:
            self._title.setText("Nothing selected")
            self._info.setText("Select a feature in the model tree to see and edit its parameters.")
            self._apply.hide()
            return
        self._title.setText(f"{feature.name} - {feature.display_type}")
        values = feature.params_to_dict()
        for spec in feature.param_specs():
            if spec.kind in ("length", "angle"):
                editor = LengthSpinBox()
                editor.setDecimals(4)
                editor.setRange(spec.minimum if spec.minimum is not None else -1e6,
                                spec.maximum if spec.maximum is not None else 1e6)
                editor.setValue(float(values[spec.name]))
                editor.setKeyboardTracking(False)
            elif spec.kind == "text":
                editor = QLineEdit(str(values[spec.name]))
            elif spec.kind == "choice":
                editor = QComboBox()
                for value, label in spec.options:
                    editor.addItem(label, value)
                editor.setCurrentIndex(max(0, editor.findData(values[spec.name])))
            else:
                editor = QCheckBox()
                editor.setChecked(bool(values[spec.name]))
            self._editors[spec.name] = editor
            self._original[spec.name] = values[spec.name]
            self._form.addRow(spec.label, editor)
        self._apply.setVisible(bool(self._editors))

        lines = [f"Status: {feature.status.value}"]
        if feature.message:
            lines.append(feature.message)
        if feature.result_is_stale:
            lines.append("The shape shown is the last valid one, not the current parameters.")
        if isinstance(feature, SketchFeature):
            sk = feature.sketch
            lines += [f"Plane: {feature.plane_name}", f"{len(sk.lines)} line(s), {len(sk.arcs)} arc(s), {len(sk.circles)} circle(s)",
                      f"Constraints: {sk.constraint_status()}"]
        operation = getattr(feature, "operation", None)
        if operation in ("add", "cut"):
            lines.append(f"Operation: {'add to' if operation == 'add' else 'cut from'} {feature.target}")
        elif operation in ("union", "subtract", "intersect"):
            lines.append(f"Operation: {operation} of {feature.target} with {', '.join(feature.tools)}")
        if isinstance(feature, ImportedBodyFeature) and feature.report:
            lines.append("Import report:\n" + feature.report)
        sig = feature.signature
        if sig is not None and feature.produces_body:
            b = sig.bbox
            lines += [f"Volume: {sig.volume:.4f} mm³", f"Surface area: {sig.area:.4f} mm²",
                      f"Size: {b[3] - b[0]:.4f} x {b[4] - b[1]:.4f} x {b[5] - b[2]:.4f} mm",
                      f"{sig.solids} solid(s), {sig.faces} face(s), {sig.edges} edge(s)"]
        self._info.setText("\n".join(lines))

    def _on_apply(self) -> None:
        changed = {}
        for name, editor in self._editors.items():
            if isinstance(editor, QDoubleSpinBox):
                value = editor.value()
                if abs(value - float(self._original[name])) > 0.5 * 10 ** -editor.decimals():
                    changed[name] = value
            elif isinstance(editor, QLineEdit):
                if editor.text() != self._original[name]:
                    changed[name] = editor.text()
            elif isinstance(editor, QComboBox):
                if editor.currentData() != self._original[name]:
                    changed[name] = editor.currentData()
            elif editor.isChecked() != self._original[name]:
                changed[name] = editor.isChecked()
        if changed and self._feature_id:
            self.paramsEdited.emit(self._feature_id, changed)


class ConstraintPanel(QWidget):
    """Constraints of the active sketch: select to highlight, double-click a
    dimension to change it, Delete or the button to remove."""

    constraintSelected = Signal(list)          # refs of the selected constraint
    valueEditRequested = Signal(str)
    removeRequested = Signal(list)

    def __init__(self, parent=None):
        from PySide6.QtWidgets import QListWidget
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self._status = QLabel("No sketch is being edited.")
        self._status.setWordWrap(True)
        self._list = QListWidget()
        self._remove = QPushButton("Delete constraint")
        layout.addWidget(self._status)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._remove)
        self._refs: dict[str, list[str]] = {}
        self._list.currentItemChanged.connect(self._on_current)
        self._list.itemDoubleClicked.connect(lambda item: self.valueEditRequested.emit(item.data(_ID_ROLE)))
        self._remove.clicked.connect(self._on_remove)

    def show_sketch(self, sketch, analysis) -> None:
        current = self.selected_id()
        self._list.blockSignals(True)
        self._list.clear()
        self._refs = {}
        if sketch is None:
            self._status.setText("No sketch is being edited.")
            self._list.blockSignals(False)
            return
        state_colour = {"full": "#1a1a1a", "under": "#1a46aa", "over": "#c01e1e"}[analysis.state]
        self._status.setText(f"<span style='color:{state_colour}'><b>{analysis.describe()}</b></span>")
        from PySide6.QtWidgets import QListWidgetItem
        bad = set(analysis.conflicting) | set(analysis.redundant)
        for c in sketch.constraints.values():
            item = QListWidgetItem(f"{c.label()}   ({', '.join(c.refs)})")
            item.setData(_ID_ROLE, c.id)
            if c.id in bad:
                item.setForeground(QBrush(QColor(190, 30, 30)))
            self._list.addItem(item)
            self._refs[c.id] = list(c.refs)
            if c.id == current:
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)

    def selected_id(self) -> str:
        item = self._list.currentItem()
        return item.data(_ID_ROLE) if item is not None else ""

    def _on_current(self, item, _previous) -> None:
        self.constraintSelected.emit(self._refs.get(item.data(_ID_ROLE), []) if item else [])

    def _on_remove(self) -> None:
        cid = self.selected_id()
        if cid:
            self.removeRequested.emit([cid])

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._on_remove()
        else:
            super().keyPressEvent(event)


class VariablesPanel(QWidget):
    """Named variables (e.g. width = 40, thick = width / 8). Features and sketch
    dimensions can be driven by them (Model tree right-click > Drive by Expression)."""

    setRequested = Signal(str, str)        # name, expression ("" name = ask for a new one)
    deleteRequested = Signal(str)

    def __init__(self, parent=None):
        from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QTableWidget
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["Name", "Expression", "Value"])
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._error = QLabel("")
        self._error.setWordWrap(True)
        self._error.setStyleSheet("color: #c01e1e")
        buttons = QHBoxLayout()
        add, edit, remove = QPushButton("Add..."), QPushButton("Edit..."), QPushButton("Delete")
        for b in (add, edit, remove):
            buttons.addWidget(b)
        layout.addWidget(self._table, 1)
        layout.addWidget(self._error)
        layout.addLayout(buttons)
        add.clicked.connect(lambda: self.setRequested.emit("", ""))
        edit.clicked.connect(self._edit)
        self._table.cellDoubleClicked.connect(lambda *_: self._edit())
        remove.clicked.connect(lambda: self.selected_name() and self.deleteRequested.emit(self.selected_name()))

    def show_variables(self, variables: dict) -> None:
        from forgecad.core.expressions import evaluate_all
        from PySide6.QtWidgets import QTableWidgetItem
        try:
            values, error = evaluate_all(variables), ""
        except Exception as exc:   # shown to the user; the table must still render
            values, error = {}, str(exc)
        self._error.setText(error)
        self._table.setRowCount(len(variables))
        for row, (name, expr) in enumerate(variables.items()):
            value = values.get(name)
            for col, text in enumerate((name, expr, "" if value is None else f"{value:.6g}")):
                self._table.setItem(row, col, QTableWidgetItem(text))

    def selected_name(self) -> str:
        row = self._table.currentRow()
        item = self._table.item(row, 0) if row >= 0 else None
        return item.text() if item else ""

    def _edit(self) -> None:
        row = self._table.currentRow()
        if row >= 0:
            self.setRequested.emit(self._table.item(row, 0).text(), self._table.item(row, 1).text())
