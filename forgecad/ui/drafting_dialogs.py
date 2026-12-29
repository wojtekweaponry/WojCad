# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Dialogs for the drafting workspace: new drawing, title block, units and style,
add view, view scale, and the thread choice for hole callouts."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout,
                               QGroupBox, QInputDialog, QLineEdit, QPlainTextEdit, QRadioButton, QSpinBox,
                               QVBoxLayout)

from forgecad.drafting.model import SCALES, SHEETS, THREADS, VIEW_NAMES, scale_text


def _buttons(dialog, layout):
    b = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    b.accepted.connect(dialog.accept)
    b.rejected.connect(dialog.reject)
    layout.addWidget(b) if isinstance(layout, QVBoxLayout) else layout.addRow(b)


class NewDrawingDialog(QDialog):
    def __init__(self, units: str = "inch", parent=None):
        super().__init__(parent)
        self.setWindowTitle("New drawing from part")
        layout = QVBoxLayout(self)
        box = QGroupBox("Views")
        grid = QGridLayout(box)
        self.views = {}
        for i, name in enumerate(VIEW_NAMES):
            c = QCheckBox(name.capitalize() if name != "iso" else "Isometric")
            c.setChecked(name in ("front", "top", "right", "iso"))
            self.views[name] = c
            grid.addWidget(c, i // 4, i % 4)
        layout.addWidget(box)
        lay = QGroupBox("Layout")
        v = QVBoxLayout(lay)
        self.separate = QRadioButton("One view per sheet (each its own page)")
        self.single = QRadioButton("All views on one sheet (third-angle layout)")
        self.separate.setChecked(True)
        v.addWidget(self.separate)
        v.addWidget(self.single)
        layout.addWidget(lay)
        form = QFormLayout()
        self.size = QComboBox()
        self.size.addItems(list(SHEETS))
        self.size.setCurrentText("D" if units == "inch" else "A3")
        form.addRow("Sheet size", self.size)
        self.units = QComboBox()
        self.units.addItem("Inches (.xxx)", "inch")
        self.units.addItem("Millimetres (0.xx)", "mm")
        self.units.setCurrentIndex(0 if units == "inch" else 1)
        form.addRow("Dimensions in", self.units)
        layout.addLayout(form)
        _buttons(self, layout)

    def values(self) -> dict:
        return {"orients": [k for k, c in self.views.items() if c.isChecked()],
                "layout": "single" if self.single.isChecked() else "separate",
                "size": self.size.currentText(), "units": self.units.currentData()}


class TitleBlockDialog(QDialog):
    FIELDS = (("title", "Title"), ("drawing_number", "Drawing number"), ("revision", "Revision"),
              ("company", "Company"), ("drawn_by", "Drawn by"), ("drawn_date", "Date"),
              ("checked_by", "Checked by"), ("eng_approval", "Engineering approval"),
              ("mgr_approval", "Manager approval"), ("material", "Material"), ("finish", "Finish"),
              ("tolerances", "Tolerance note (blank = by units)"))

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Title block")
        form = QFormLayout(self)
        self.edits = {}
        for key, text in self.FIELDS:
            e = QLineEdit(str(getattr(title, key)))
            self.edits[key] = e
            form.addRow(text, e)
        self.revisions = QPlainTextEdit("\n".join(" | ".join(map(str, r)) for r in title.revisions))
        self.revisions.setPlaceholderText("One per line:  A | Initial release | 12/28/26 | WS")
        self.revisions.setFixedHeight(90)
        form.addRow("Revision history", self.revisions)
        _buttons(self, form)

    def values(self) -> dict:
        out = {k: e.text().strip() for k, e in self.edits.items()}
        rows = []
        for line in self.revisions.toPlainText().splitlines():
            if line.strip():
                parts = [p.strip() for p in line.split("|")]
                rows.append((parts + ["", "", "", ""])[:4])
        out["revisions"] = rows
        return out


class StyleDialog(QDialog):
    def __init__(self, style, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Units and style")
        form = QFormLayout(self)
        self.units = QComboBox()
        self.units.addItem("Inches", "inch")
        self.units.addItem("Millimetres", "mm")
        self.units.setCurrentIndex(0 if style.units == "inch" else 1)
        form.addRow("Dimensions in", self.units)
        self.decimals = QSpinBox()
        self.decimals.setRange(0, 6)
        self.decimals.setValue(style.decimals)
        form.addRow("Decimal places", self.decimals)
        self.leading = QCheckBox("Show the zero before the point (0.320, not .320)")
        self.leading.setChecked(style.leading_zero)
        form.addRow("", self.leading)
        _buttons(self, form)

    def values(self) -> dict:
        return {"units": self.units.currentData(), "decimals": self.decimals.value(),
                "leading_zero": self.leading.isChecked()}


class AddViewDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add view")
        form = QFormLayout(self)
        self.orient = QComboBox()
        for name in VIEW_NAMES:
            self.orient.addItem(name.capitalize() if name != "iso" else "Isometric", name)
        form.addRow("View", self.orient)
        self.scale = QComboBox()
        self.scale.addItem("Fit the sheet", 0.0)
        for s in SCALES:
            self.scale.addItem(scale_text(s), s)
        form.addRow("Scale", self.scale)
        _buttons(self, form)

    def values(self) -> dict:
        return {"orient": self.orient.currentData(), "scale": self.scale.currentData() or None}


def ask_scale(parent, current: float):
    items = [scale_text(s) for s in SCALES]
    text, ok = QInputDialog.getItem(parent, "View scale", "Scale:", items,
                                    items.index(scale_text(current)) if scale_text(current) in items else 0, False)
    return SCALES[items.index(text)] if ok else None


def ask_thread(parent):
    """'' for a plain hole, a thread callout, or None when cancelled."""
    items = ["Plain hole (diameter only)"] + THREADS
    text, ok = QInputDialog.getItem(parent, "Hole callout", "Thread:", items, 0, True)
    if not ok:
        return None
    return "" if text == items[0] else text.strip()


class FcfDialog(QDialog):
    """A geometric tolerance: characteristic, tolerance, diameter zone, material modifier,
    up to three datums, and whether it has a leader."""

    def __init__(self, parent=None, units: str = "inch", current: dict | None = None):
        super().__init__(parent)
        from forgecad.drafting.model import GDT
        self.setWindowTitle("Geometric tolerance")
        form = QFormLayout(self)
        self.symbol = QComboBox()
        for key, name in GDT.items():
            self.symbol.addItem(name, key)
        form.addRow("Characteristic", self.symbol)
        self.tolerance = QLineEdit("0.1" if units == "mm" else ".005")
        form.addRow("Tolerance", self.tolerance)
        self.diameter = QCheckBox("Ø (round tolerance zone)")
        form.addRow("", self.diameter)
        self.modifier = QComboBox()
        for text, key in (("None", ""), ("(M) maximum material", "M"), ("(L) least material", "L")):
            self.modifier.addItem(text, key)
        form.addRow("Material", self.modifier)
        self.datums = [QLineEdit() for _ in range(3)]
        for label, edit in zip(("Primary datum", "Secondary datum", "Tertiary datum"), self.datums):
            edit.setMaxLength(2)
            form.addRow(label, edit)
        self.leader = QCheckBox("Leader to the feature clicked")
        self.leader.setChecked(True)
        form.addRow("", self.leader)
        self.symbol.currentIndexChanged.connect(self._sync)
        self._sync()
        if current:                                   # editing a frame: start from its values
            self.symbol.setCurrentIndex(self.symbol.findData(current["symbol"]))
            self.tolerance.setText(current.get("tol", ""))
            self.diameter.setChecked(bool(current.get("dia")))
            self.modifier.setCurrentIndex(self.modifier.findData(current.get("mod", "")))
            for edit, d in zip(self.datums, list(current.get("datums", [])) + ["", "", ""]):
                edit.setText(d)
            self.leader.setVisible(False)
        _buttons(self, form)

    def _sync(self) -> None:
        from forgecad.drafting.model import GDT_NEEDS_DATUM
        key = self.symbol.currentData()
        self.diameter.setChecked(key in ("position", "concentricity"))
        if key in GDT_NEEDS_DATUM and not self.datums[0].text():
            self.datums[0].setText("A")

    def values(self) -> dict:
        return {"symbol": self.symbol.currentData(), "tolerance": self.tolerance.text().strip(),
                "diameter": self.diameter.isChecked(), "modifier": self.modifier.currentData(),
                "datums": [e.text().strip() for e in self.datums if e.text().strip()],
                "leader": self.leader.isChecked()}
