# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Input widgets: number boxes that take units and small sums."""
from __future__ import annotations

from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel

from forgecad.core.expressions import ExpressionError, parse_length


class LengthSpinBox(QDoubleSpinBox):
    """A spin box that also takes ``1.5in``, ``3/8"``, ``1 1/2 in``, ``2cm`` or
    ``40 - 2*3`` and turns them into millimetres (degrees for angles) when the entry
    is finished."""

    def _parse(self, text: str) -> float | None:
        suffix = self.suffix().strip()
        body = text.strip()
        if suffix and body.endswith(suffix):
            body = body[: -len(suffix)].strip()
        try:
            return parse_length(body)
        except (ExpressionError, ZeroDivisionError, ValueError, OverflowError):
            return None

    def validate(self, text: str, pos: int):
        value = self._parse(text)
        if value is not None and self.minimum() <= value <= self.maximum():
            return QValidator.State.Acceptable, text, pos
        return QValidator.State.Intermediate, text, pos

    def valueFromText(self, text: str) -> float:  # noqa: N802 (Qt override)
        value = self._parse(text)
        return self.value() if value is None else value

    def fixup(self, text: str) -> str:
        value = self._parse(text)
        return self.textFromValue(self.value() if value is None else value)


def ask_length(parent, title: str, label: str, value: float, low: float = -1e6) -> float | None:
    """Ask for one length; units and sums allowed. None when cancelled."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    form = QFormLayout(dialog)
    form.addRow(QLabel(label))
    spin = LengthSpinBox()
    spin.setDecimals(4)
    spin.setRange(low, 1e6)
    spin.setValue(value)
    spin.selectAll()
    form.addRow(spin)
    form.addRow(QLabel("Units can be typed: 1.5in, 3/8\", 2cm (plain numbers are mm)."))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    spin.interpretText()
    return spin.value()
