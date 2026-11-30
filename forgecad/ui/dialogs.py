"""Small numeric-entry dialogs. They only collect values; commands validate them."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout)


class _FormDialog(QDialog):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._form = QFormLayout(self)

    def _spin(self, label: str, value: float, minimum: float = -1e6) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setDecimals(4)
        spin.setRange(minimum, 1e6)
        spin.setValue(value)
        spin.setSuffix(" mm")
        self._form.addRow(label, spin)
        return spin

    def _finish(self) -> None:
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._form.addRow(buttons)


class PlaneDialog(_FormDialog):
    def __init__(self, parent=None):
        super().__init__("New sketch", parent)
        self.plane = QComboBox()
        self.plane.addItem("XY plane (top)", "XY")
        self.plane.addItem("XZ plane (front)", "XZ")
        self.plane.addItem("YZ plane (right)", "YZ")
        self._form.addRow("Sketch plane", self.plane)
        self._finish()

    def value(self) -> str:
        return self.plane.currentData()


class RectangleDialog(_FormDialog):
    def __init__(self, parent=None):
        super().__init__("Rectangle by size", parent)
        self.cx = self._spin("Centre X", 0.0)
        self.cy = self._spin("Centre Y", 0.0)
        self.w = self._spin("Width", 40.0, 0.0001)
        self.h = self._spin("Height", 30.0, 0.0001)
        self._finish()

    def value(self) -> tuple[float, float, float, float]:
        cx, cy, w, h = self.cx.value(), self.cy.value(), self.w.value(), self.h.value()
        return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


class CircleDialog(_FormDialog):
    def __init__(self, parent=None):
        super().__init__("Circle by size", parent)
        self.cx = self._spin("Centre X", 0.0)
        self.cy = self._spin("Centre Y", 0.0)
        self.d = self._spin("Diameter", 10.0, 0.0001)
        self._finish()

    def value(self) -> tuple[float, float, float]:
        return self.cx.value(), self.cy.value(), self.d.value() / 2


class ExtrudeDialog(_FormDialog):
    def __init__(self, sketch_name: str, parent=None):
        super().__init__(f"Extrude {sketch_name}", parent)
        self.distance = self._spin("Distance", 10.0, 0.0001)
        self.reverse = QCheckBox("Reverse direction")
        self.symmetric = QCheckBox("Symmetric about sketch plane")
        self._form.addRow(self.reverse)
        self._form.addRow(self.symmetric)
        self._finish()

    def value(self) -> tuple[float, bool, bool]:
        return self.distance.value(), self.reverse.isChecked(), self.symmetric.isChecked()


class PointDialog(_FormDialog):
    def __init__(self, x: float, y: float, parent=None):
        super().__init__("Point position", parent)
        self.x = self._spin("X", x)
        self.y = self._spin("Y", y)
        self._finish()

    def value(self) -> tuple[float, float]:
        return self.x.value(), self.y.value()
