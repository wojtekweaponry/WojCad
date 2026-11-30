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


class _OperationMixin:
    """Operation (new / add / cut) and target body selectors."""

    def _operation_rows(self, bodies, default: str = "new") -> None:
        self.operation = QComboBox()
        for value, label in (("new", "New body"), ("add", "Add to body"), ("cut", "Cut from body")):
            self.operation.addItem(label, value)
        self.target = QComboBox()
        for body_id, body_name in bodies:
            self.target.addItem(body_name, body_id)
        self._form.addRow("Operation", self.operation)
        self._form.addRow("Target body", self.target)
        if not bodies:
            self.operation.model().item(1).setEnabled(False)
            self.operation.model().item(2).setEnabled(False)
        index = self.operation.findData(default if bodies else "new")
        self.operation.setCurrentIndex(max(index, 0))
        self.operation.currentIndexChanged.connect(self._sync_target)
        self._sync_target()

    def _sync_target(self) -> None:
        self.target.setEnabled(self.operation.currentData() != "new")

    def operation_value(self) -> tuple[str, str]:
        op = self.operation.currentData()
        return op, (self.target.currentData() or "") if op != "new" else ""


class ExtrudeDialog(_FormDialog, _OperationMixin):
    def __init__(self, sketch_name: str, parent=None, bodies=(), default_operation: str = "new"):
        super().__init__(f"Extrude {sketch_name}", parent)
        self.distance = self._spin("Distance", 10.0, 0.0001)
        self.reverse = QCheckBox("Reverse direction")
        self.symmetric = QCheckBox("Symmetric about sketch plane")
        self._form.addRow(self.reverse)
        self._form.addRow(self.symmetric)
        self._operation_rows(list(bodies), default_operation)
        self._finish()

    def value(self) -> tuple[float, bool, bool, str, str]:
        return (self.distance.value(), self.reverse.isChecked(), self.symmetric.isChecked(),
                *self.operation_value())


class RevolveDialog(_FormDialog, _OperationMixin):
    def __init__(self, sketch_name: str, lines, parent=None, bodies=(), default_operation: str = "new"):
        super().__init__(f"Revolve {sketch_name}", parent)
        self.axis = QComboBox()
        self.axis.addItem("Sketch Y axis", "Y")
        self.axis.addItem("Sketch X axis", "X")
        for line_id, text in lines:
            self.axis.addItem(text, line_id)
        self._form.addRow("Axis", self.axis)
        self.angle = QDoubleSpinBox()
        self.angle.setDecimals(4)
        self.angle.setRange(0.0001, 360.0)
        self.angle.setValue(360.0)
        self.angle.setSuffix(" \u00b0")
        self._form.addRow("Angle", self.angle)
        self.reverse = QCheckBox("Reverse direction")
        self._form.addRow(self.reverse)
        self._operation_rows(list(bodies), default_operation)
        self._finish()

    def value(self) -> tuple[str, float, bool, str, str]:
        return (self.axis.currentData(), self.angle.value(), self.reverse.isChecked(), *self.operation_value())


class BooleanDialog(_FormDialog):
    def __init__(self, bodies, parent=None):
        from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem
        super().__init__("Boolean", parent)
        self.operation = QComboBox()
        for value, label in (("union", "Union (add)"), ("subtract", "Subtract"), ("intersect", "Intersect")):
            self.operation.addItem(label, value)
        self._form.addRow("Operation", self.operation)
        self.target = QComboBox()
        self.tools = QListWidget()
        self.tools.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for body_id, name in bodies:
            self.target.addItem(name, body_id)
            item = QListWidgetItem(name)
            item.setData(256, body_id)
            self.tools.addItem(item)
        self._form.addRow("Target body", self.target)
        self._form.addRow("Tool bodies", self.tools)
        self._finish()

    def value(self) -> tuple[str, str, list[str]]:
        target = self.target.currentData()
        tools = [i.data(256) for i in self.tools.selectedItems() if i.data(256) != target]
        return self.operation.currentData(), target, tools


class PointDialog(_FormDialog):
    def __init__(self, x: float, y: float, parent=None):
        super().__init__("Point position", parent)
        self.x = self._spin("X", x)
        self.y = self._spin("Y", y)
        self._finish()

    def value(self) -> tuple[float, float]:
        return self.x.value(), self.y.value()


class FilletDialog(_FormDialog):
    """Size plus a rule for which edges: all, parallel to an axis, at a height, or circular."""

    def __init__(self, bodies, chamfer: bool = False, parent=None):
        super().__init__("Chamfer" if chamfer else "Fillet", parent)
        self.target = QComboBox()
        for body_id, name in bodies:
            self.target.addItem(name, body_id)
        self._form.addRow("Body", self.target)
        self.size = self._spin("Distance" if chamfer else "Radius", 1.0, 0.0001)
        self.rule = QComboBox()
        for value, label in (("all", "All edges"), ("parallel", "Straight edges parallel to an axis"),
                             ("at", "Edges lying at a coordinate"), ("circular", "Circular edges (hole rims)")):
            self.rule.addItem(label, value)
        self._form.addRow("Edges", self.rule)
        self.axis = QComboBox()
        self.axis.addItems(["Z", "X", "Y"])
        self._form.addRow("Axis", self.axis)
        self.value = self._spin("Coordinate", 0.0)
        self.rule.currentIndexChanged.connect(self._sync)
        self._sync()
        self._finish()

    def _sync(self) -> None:
        rule = self.rule.currentData()
        self.axis.setEnabled(rule in ("parallel", "at"))
        self.value.setEnabled(rule == "at")

    def result(self) -> tuple[str, float, dict]:
        rule = self.rule.currentData()
        edges: dict = {"select": rule}
        if rule in ("parallel", "at"):
            edges["axis"] = self.axis.currentText()
        if rule == "at":
            edges["value"] = self.value.value()
        return self.target.currentData(), self.size.value(), edges


class PatternDialog(_FormDialog):
    def __init__(self, bodies, kind: str, parent=None):
        from PySide6.QtWidgets import QSpinBox
        super().__init__({"linear": "Linear pattern", "circular": "Circular pattern", "mirror": "Mirror"}[kind], parent)
        self.kind = kind
        self.target = QComboBox()
        for body_id, name in bodies:
            self.target.addItem(name, body_id)
        self._form.addRow("Body", self.target)
        if kind in ("linear", "circular"):
            self.count = QSpinBox()
            self.count.setRange(2, 1000)
            self.count.setValue(3 if kind == "linear" else 6)
            self._form.addRow("Count (incl. original)", self.count)
        if kind == "linear":
            self.dx, self.dy, self.dz = self._spin("Spacing X", 20.0), self._spin("Spacing Y", 0.0), self._spin("Spacing Z", 0.0)
        elif kind == "circular":
            self.axis = QComboBox()
            self.axis.addItems(["Z", "X", "Y"])
            self._form.addRow("Axis (through origin)", self.axis)
            self.angle = QDoubleSpinBox()
            self.angle.setRange(0.0001, 360.0)
            self.angle.setValue(360.0)
            self.angle.setSuffix(" \u00b0")
            self._form.addRow("Total angle", self.angle)
        else:
            self.plane = QComboBox()
            self.plane.addItems(["YZ", "XZ", "XY"])
            self._form.addRow("Mirror plane", self.plane)
        self._finish()

    def result(self) -> tuple[str, dict]:
        if self.kind == "linear":
            options = {"dx": self.dx.value(), "dy": self.dy.value(), "dz": self.dz.value(), "count": self.count.value()}
        elif self.kind == "circular":
            options = {"axis": self.axis.currentText(), "count": self.count.value(), "angle": self.angle.value()}
        else:
            options = {"plane": self.plane.currentText()}
        return self.target.currentData(), options
