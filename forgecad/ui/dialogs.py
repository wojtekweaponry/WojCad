# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Small numeric-entry dialogs. They only collect values; commands validate them."""
from __future__ import annotations

from forgecad.ui.widgets import LengthSpinBox
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QLabel)


class _FormDialog(QDialog):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._form = QFormLayout(self)

    def _spin(self, label: str, value: float, minimum: float = -1e6) -> QDoubleSpinBox:
        spin = LengthSpinBox()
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
        self.offset = self._spin("Offset along normal", 0.0)
        self._finish()

    def value(self) -> tuple[str, float]:
        return self.plane.currentData(), self.offset.value()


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
        self.keep = QCheckBox("Keep the tool bodies (e.g. cut a screw's shape and keep the screw)")
        self._form.addRow("", self.keep)
        self._finish()

    def value(self) -> tuple[str, str, list[str]]:
        target = self.target.currentData()
        tools = [i.data(256) for i in self.tools.selectedItems() if i.data(256) != target]
        return self.operation.currentData(), target, tools


class FastenerDialog(_FormDialog):
    """A screw, bolt or nut from the tables: type, thread, length, modeled thread, place."""

    def __init__(self, units: str = "mm", parent=None):
        from PySide6.QtWidgets import QComboBox as _C
        from forgecad.core.fasteners import KINDS
        super().__init__("Screw, bolt or nut", parent)
        self.kind = _C()
        for key, (label, _t) in KINDS.items():
            self.kind.addItem(label, key)
        self._form.addRow("Type", self.kind)
        self.thread = _C()
        self._form.addRow("Thread", self.thread)
        self.length = self._spin("Length (under the head; overall for flat heads)", 20.0 if units == "mm" else 25.4,
                                 0.1)
        self.modeled = QCheckBox("Model the thread (slower; plain shank otherwise)")
        self._form.addRow("", self.modeled)
        self.x, self.y, self.z = self._spin("Place at X", 0.0), self._spin("Y", 0.0), self._spin("Z", 0.0)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self._form.addRow(self.info)
        self._units = units
        self.kind.currentIndexChanged.connect(self._fill)
        self.thread.currentIndexChanged.connect(self._describe)
        self._fill()
        self._finish()

    def _fill(self) -> None:
        from forgecad.core.fasteners import threads_for
        names = threads_for(self.kind.currentData())
        if self._units == "inch":                # inch parts: inch threads first
            names = [n for n in names if not n.startswith("M")] + [n for n in names if n.startswith("M")]
        self.thread.blockSignals(True)
        self.thread.clear()
        self.thread.addItems(names)
        self.thread.blockSignals(False)
        default = "1/4-20 UNC" if self._units == "inch" else "M6"
        i = self.thread.findText(default)
        self.thread.setCurrentIndex(i if i >= 0 else 0)
        self.length.setEnabled(self.kind.currentData() != "hex_nut")
        self._describe()

    def _describe(self) -> None:
        from forgecad.core.fasteners import spec
        try:
            s = spec(self.kind.currentData(), self.thread.currentText())
        except KeyError:
            self.info.setText("")
            return
        bits = [f"{s['callout']}: major Ø {s['major']:.3f}, pitch {s['pitch']:.4g} mm"]
        if "head_d" in s:
            bits.append(f"head Ø {s['head_d']:.3f}" + (f" x {s['head_h']:.3f}" if "head_h" in s else ""))
        if "across" in s:
            bits.append(f"{s['across']:.3f} across flats")
        if "socket" in s:
            bits.append(f"{s['socket']:.3f} hex key")
        self.info.setText(", ".join(bits) + ". Table values: check against your supplier.")

    def values(self) -> dict:
        return {"kind": self.kind.currentData(), "thread": self.thread.currentText(), "length": self.length.value(),
                "modeled_thread": self.modeled.isChecked(), "x": self.x.value(), "y": self.y.value(),
                "z": self.z.value()}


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
        self.mode = QComboBox()
        modes = ((("", "Equal distances"), ("two_distances", "Two distances"), ("distance_angle", "Distance and angle"))
                 if chamfer else (("", "Constant radius"), ("variable", "Variable: start to end radius")))
        for value, label in modes:
            self.mode.addItem(label, value)
        self._form.addRow("Type", self.mode)
        self.size2 = self._spin("Second size / end radius / angle", 2.0 if not chamfer else 45.0, 0.0001)
        self.mode.currentIndexChanged.connect(self._sync)
        self.rule.currentIndexChanged.connect(self._sync)
        self._sync()
        self._finish()

    def _sync(self) -> None:
        rule = self.rule.currentData()
        self.axis.setEnabled(rule in ("parallel", "at"))
        self.value.setEnabled(rule == "at")
        self.size2.setEnabled(bool(self.mode.currentData()))
        self.size2.setSuffix(" \u00b0" if self.mode.currentData() == "distance_angle" else " mm")

    def round_mode(self) -> tuple[str, float]:
        """("", 0) or (mode, second size) for CreateFillet."""
        mode = self.mode.currentData()
        return (mode, self.size2.value()) if mode else ("", 0.0)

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
            self.count2 = QSpinBox()
            self.count2.setRange(1, 1000)
            self.count2.setValue(1)
            self._form.addRow("Rows (second direction)", self.count2)
            self.dx2, self.dy2, self.dz2 = (self._spin("Row spacing X", 0.0), self._spin("Row spacing Y", 20.0),
                                            self._spin("Row spacing Z", 0.0))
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
            self.offset = self._spin("Plane offset", 0.0)
            self.keep = QCheckBox()
            self.keep.setChecked(True)
            self._form.addRow("Keep the original", self.keep)
        self._finish()

    def result(self) -> tuple[str, dict]:
        if self.kind == "linear":
            options = {"dx": self.dx.value(), "dy": self.dy.value(), "dz": self.dz.value(), "count": self.count.value()}
            if self.count2.value() > 1:
                options.update(count2=self.count2.value(), dx2=self.dx2.value(), dy2=self.dy2.value(),
                               dz2=self.dz2.value())
        elif self.kind == "circular":
            options = {"axis": self.axis.currentText(), "count": self.count.value(), "angle": self.angle.value()}
        else:
            options = {"plane": self.plane.currentText(), "offset": self.offset.value(), "keep": self.keep.isChecked()}
        return self.target.currentData(), options


class FillPatternDialog(_FormDialog):
    """Copies of a body on a grid filling a closed sketch outline, kept a margin in from
    its edge; optionally cut from another body (a vent grid or lightening holes)."""

    def __init__(self, bodies, sketches, parent=None, current: dict | None = None):
        super().__init__("Fill pattern", parent)
        o = current or {}
        self.target = QComboBox()
        for body_id, name in bodies:
            self.target.addItem(name, body_id)
        self._form.addRow("Body to copy", self.target)
        self.sketch = QComboBox()
        for sid, name in sketches:
            self.sketch.addItem(name, sid)
        self._form.addRow("Outline sketch (closed)", self.sketch)
        self.spacing = self._spin("Spacing", o.get("spacing", 10.0), 0.001)
        self.spacing2 = self._spin("Row spacing (0 = same)", o.get("spacing2", 0.0), 0.0)
        self.stagger = QCheckBox("Shift every other row by half")
        self.stagger.setChecked(bool(o.get("stagger", False)))
        self._form.addRow("", self.stagger)
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-360.0, 360.0)
        self.angle.setValue(o.get("angle", 0.0))
        self.angle.setSuffix(" \u00b0")
        self._form.addRow("Grid angle", self.angle)
        self.margin = self._spin("Margin from the outline", o.get("margin", 2.0), 0.0)
        self.cut = QComboBox()
        self.cut.addItem("Nothing (keep the copies as a body)", "")
        for body_id, name in bodies:
            self.cut.addItem(name, body_id)
        self._form.addRow("Cut the copies out of", self.cut)
        for combo, key in ((self.sketch, "sketch"), (self.cut, "cut_from")):
            i = combo.findData(o.get(key, ""))
            if i >= 0:
                combo.setCurrentIndex(i)
        if not current and self.cut.count() > 2:
            self.target.setCurrentIndex(self.target.count() - 1)     # usually: the tool was made last
            self.cut.setCurrentIndex(self.cut.count() - 2)
        self._finish()

    def result(self) -> tuple[str, dict]:
        options = {"sketch": self.sketch.currentData(), "spacing": self.spacing.value(),
                   "spacing2": self.spacing2.value(), "stagger": self.stagger.isChecked(),
                   "angle": self.angle.value(), "margin": self.margin.value()}
        if self.cut.currentData():
            options["cut_from"] = self.cut.currentData()
        return self.target.currentData(), options


class HoleDialog(_FormDialog):
    """Standard metric holes at the circle centres of a sketch."""

    def __init__(self, sketch_name: str, bodies, parent=None):
        from forgecad.features.hole_standards import METRIC
        super().__init__(f"Holes at circles of {sketch_name}", parent)
        self.target = QComboBox()
        for body_id, name in bodies:
            self.target.addItem(name, body_id)
        self._form.addRow("Body", self.target)
        self.kind = QComboBox()
        for value, label in (("simple", "Simple"), ("counterbore", "Counterbore"), ("countersink", "Countersink")):
            self.kind.addItem(label, value)
        self._form.addRow("Type", self.kind)
        self.size = QComboBox()
        self.size.addItem("Custom", "")
        from forgecad.features.hole_standards import INCH
        for size in METRIC:
            self.size.addItem(size, size)
        for size in INCH:
            self.size.addItem(size.replace(" UNC", ""), size)
        self.size.setCurrentIndex(self.size.findData("M6"))
        self._form.addRow("Size", self.size)
        self.purpose = QComboBox()
        for value, label in (("clearance", "Clearance (bolt passes through)"), ("tapped", "Tap drill (thread)")):
            self.purpose.addItem(label, value)
        self._form.addRow("Purpose", self.purpose)
        self.fit = QComboBox()
        self.fit.addItems(["normal", "close", "loose"])
        self._form.addRow("Fit", self.fit)
        self.diameter = self._spin("Diameter", 6.6, 0.001)
        self.cb_d = self._spin("Counterbore diameter", 11.0, 0.001)
        self.cb_h = self._spin("Counterbore depth", 6.4, 0.001)
        self.cs_d = self._spin("Countersink diameter", 13.44, 0.001)
        self.cs_a = QDoubleSpinBox()
        self.cs_a.setRange(1.0, 179.0)
        self.cs_a.setValue(90.0)
        self.cs_a.setSuffix(" \u00b0")
        self._form.addRow("Countersink angle", self.cs_a)
        self.depth = self._spin("Depth (0 = through all)", 0.0, 0.0)
        self.reverse = QCheckBox("Reverse direction")
        self._form.addRow(self.reverse)
        for w in (self.size, self.purpose, self.fit):
            w.currentIndexChanged.connect(self._fill)
        self.kind.currentIndexChanged.connect(self._sync)
        self._fill()
        self._finish()

    def _fill(self) -> None:
        from forgecad.features.hole_standards import hole_defaults
        size = self.size.currentData()
        if size:
            d = hole_defaults(size, self.purpose.currentData(), self.fit.currentText())
            self.diameter.setValue(d["diameter"])
            self.cb_d.setValue(d["counterbore_diameter"])
            self.cb_h.setValue(d["counterbore_depth"])
            if d["countersink_diameter"]:
                self.cs_d.setValue(d["countersink_diameter"])
            self.cs_a.setValue(d["countersink_angle"])
        self._sync()

    def _sync(self) -> None:
        kind = self.kind.currentData()
        self.fit.setEnabled(self.purpose.currentData() == "clearance")
        for w in (self.cb_d, self.cb_h):
            w.setEnabled(kind == "counterbore")
        for w in (self.cs_d, self.cs_a):
            w.setEnabled(kind == "countersink")

    def result(self) -> dict:
        size = self.size.currentData()
        out = {"target": self.target.currentData(), "kind": self.kind.currentData(), "size": size,
               "purpose": self.purpose.currentData(), "fit": self.fit.currentText(),
               "depth": self.depth.value(), "reversed": self.reverse.isChecked(),
               "diameter": self.diameter.value()}
        if out["kind"] == "counterbore":
            out.update(counterbore_diameter=self.cb_d.value(), counterbore_depth=self.cb_h.value())
        if out["kind"] == "countersink":
            out.update(countersink_diameter=self.cs_d.value(), countersink_angle=self.cs_a.value())
        return out


class FaceRuleDialog(_FormDialog):
    """Pick a body and a face rule (until faces can be clicked in the 3D view)."""

    def __init__(self, title: str, bodies, with_distance: bool, parent=None):
        super().__init__(title, parent)
        self.target = QComboBox()
        for body_id, name in bodies:
            self.target.addItem(name, body_id)
        self._form.addRow("Body", self.target)
        self.rule = QComboBox()
        for value, label in (("plane", "Flat faces facing an axis"), ("cylinder", "Cylindrical faces (holes, bosses)")):
            self.rule.addItem(label, value)
        self._form.addRow("Faces", self.rule)
        self.axis = QComboBox()
        self.axis.addItems(["Z", "X", "Y"])
        self._form.addRow("Axis", self.axis)
        self.use_value = QCheckBox("Only faces at coordinate / of radius:")
        self.use_value.setChecked(True)
        self._form.addRow(self.use_value)
        self.value = self._spin("Coordinate / radius", 10.0)
        self.distance = self._spin("Distance (+ adds, - removes)", 5.0) if with_distance else None
        self.rule.currentIndexChanged.connect(self._sync)
        self.use_value.toggled.connect(self._sync)
        self._sync()
        self._finish()

    def _sync(self) -> None:
        self.value.setEnabled(self.use_value.isChecked())

    def result(self) -> tuple[str, dict, float | None]:
        rule = self.rule.currentData()
        faces: dict = {"select": rule}
        if rule == "plane":
            faces["normal"] = self.axis.currentText()
            if self.use_value.isChecked():
                faces["value"] = self.value.value()
        elif self.use_value.isChecked():
            faces["radius"] = self.value.value()
        return self.target.currentData(), faces, (self.distance.value() if self.distance else None)


class CutSettingsDialog(_FormDialog):
    """Settings for profile-cutting G-code (plasma, laser, waterjet)."""

    def __init__(self, parent=None):
        from PySide6.QtWidgets import QLabel, QLineEdit
        super().__init__("Cutting G-code", parent)
        note = QLabel("With kerf 0 the torch follows the drawn line; with a kerf, outlines move out and\n"
                      "holes in by half of it. Always dry-run the file in your controller's simulator.")
        note.setWordWrap(True)
        self._form.addRow(note)
        self.feed = self._spin("Feed rate", 2000.0, 1.0)
        self.feed.setSuffix(" mm/min")
        self.pierce = self._spin("Pierce delay", 0.5, 0.0)
        self.pierce.setSuffix(" s")
        self.lead = self._spin("Lead-in length", 3.0, 0.0)
        self.kerf = self._spin("Kerf width", 0.0, 0.0)
        self.kerf.setSuffix(" mm")
        self.torch_on = QLineEdit("M3")
        self.torch_off = QLineEdit("M5")
        self._form.addRow("Torch / beam on", self.torch_on)
        self._form.addRow("Torch / beam off", self.torch_off)
        self._finish()

    def settings(self):
        from forgecad.cam.profile import CutSettings
        return CutSettings(feed=self.feed.value(), pierce_delay=self.pierce.value(), lead_in=self.lead.value(),
                           kerf=self.kerf.value(),
                           torch_on=self.torch_on.text().strip().upper(),
                           torch_off=self.torch_off.text().strip().upper())


class RasterDialog(_FormDialog):
    """Cutter and pass settings for 3D raster finishing."""

    def __init__(self, parent=None):
        from PySide6.QtWidgets import QLabel
        super().__init__("3D finishing G-code", parent)
        note = QLabel("Parallel passes over all bodies; Z is the tool tip, the part's own origin is the\n"
                      "work zero. Always simulate the file before cutting.")
        note.setWordWrap(True)
        self._form.addRow(note)
        self.kind = QComboBox()
        self.kind.addItem("Ball-end mill", "ball")
        self.kind.addItem("Flat end mill", "flat")
        self._form.addRow("Cutter", self.kind)
        self.diameter = self._spin("Cutter diameter", 6.0, 0.01)
        self.stepover = self._spin("Stepover", 0.5, 0.001)
        self.step = self._spin("Point spacing", 0.25, 0.001)
        self.direction = QComboBox()
        self.direction.addItems(["X", "Y"])
        self._form.addRow("Passes along", self.direction)
        self.safe = self._spin("Clearance above the part", 5.0, 0.1)
        self.feed = self._spin("Feed rate", 1000.0, 1.0)
        self.feed.setSuffix(" mm/min")
        self.plunge = self._spin("Plunge rate", 300.0, 1.0)
        self.plunge.setSuffix(" mm/min")
        self.spindle = self._spin("Spindle speed", 12000.0, 1.0)
        self.spindle.setSuffix(" rpm")
        self._finish()

    def values(self):
        from forgecad.cam.surface import RasterSettings, Tool
        return (Tool(self.kind.currentData(), self.diameter.value()),
                RasterSettings(stepover=self.stepover.value(), step=self.step.value(),
                               direction=self.direction.currentText(), safe_z=self.safe.value(),
                               feed=self.feed.value(), plunge=self.plunge.value(), spindle=self.spindle.value()))


class EditHoleDialog(_FormDialog):
    """Change a hole found from one picked face; starts with its current values."""

    def __init__(self, info: dict, parent=None):
        from PySide6.QtWidgets import QComboBox
        super().__init__("Edit hole", parent)
        self.diameter = self._spin("Diameter (mm)", info.get("diameter", 6.0), 0.001)
        self.kind = QComboBox()
        self.kind.addItems(["Through", "Blind"])
        self.kind.setCurrentIndex(0 if info.get("through", True) else 1)
        self._form.addRow("Through or blind", self.kind)
        self.depth = self._spin("Blind depth (mm)", info.get("depth", 10.0), 0.001)
        stage = (info.get("stages") or [{}])[0]
        self.head = QComboBox()
        self.head.addItems(["None (plain)", "Counterbore", "Countersink"])
        self.head.setCurrentIndex({"counterbore": 1, "countersink": 2}.get(stage.get("type"), 0))
        self._form.addRow("Head", self.head)
        d = info.get("diameter", 6.0)
        self.head_diameter = self._spin("Head diameter (mm)", stage.get("diameter", round(d * 1.8, 2)), 0.001)
        self.head_depth = self._spin("Counterbore depth (mm)", stage.get("depth", round(d, 2)), 0.001)
        self.head_angle = self._spin("Countersink angle (degrees)", stage.get("angle", 90.0), 1.0)
        self._finish()

    def values(self) -> dict:
        head = ["none", "counterbore", "countersink"][self.head.currentIndex()]
        return {"diameter": self.diameter.value(), "through": "yes" if self.kind.currentIndex() == 0 else "no",
                "depth": self.depth.value() if self.kind.currentIndex() == 1 else 0.0, "head": head,
                "head_diameter": self.head_diameter.value(), "head_depth": self.head_depth.value(),
                "head_angle": self.head_angle.value()}


class HelicalSweepDialog(_FormDialog, _OperationMixin):
    """Wind a sketch profile along a helix: axis, pitch, turns, hand, operation."""

    def __init__(self, sketch_name: str, lines, parent=None, bodies=()):
        super().__init__(f"Helical sweep of {sketch_name}", parent)
        self.axis = QComboBox()
        self.axis.addItem("Sketch Y axis", "Y")
        self.axis.addItem("Sketch X axis", "X")
        for line_id, text in lines:
            self.axis.addItem(text, line_id)
        self._form.addRow("Axis", self.axis)
        self.pitch = self._spin("Pitch (per turn)", 5.0, 0.001)
        self.turns = self._spin("Turns", 3.0, 0.001)
        self.left = QCheckBox("Left-handed")
        self._form.addRow(self.left)
        self._operation_rows(list(bodies), "new")
        self._finish()

    def value(self) -> dict:
        op, target = self.operation_value()
        return {"axis": self.axis.currentData(), "pitch": self.pitch.value(), "turns": self.turns.value(),
                "left": self.left.isChecked(), "operation": op, "target": target}


class ExportSetDialog(_FormDialog):
    """Which formats to write together, where, how many backups, and whether every
    save writes the set again."""

    def __init__(self, settings, default_folder: str = "", parent=None):
        from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QWidget
        from forgecad.exchange.publish import PUBLISH_FORMATS
        super().__init__("Export set", parent)
        self.checks = {}
        for fmt, (_suffix, label) in PUBLISH_FORMATS.items():
            box = QCheckBox(label)
            box.setChecked(fmt in settings.formats)
            self.checks[fmt] = box
            self._form.addRow("Formats" if len(self.checks) == 1 else "", box)
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        self.folder = QLineEdit(settings.folder)
        self.folder.setPlaceholderText(default_folder or "next to the document")
        browse = QPushButton("Browse...")
        browse.clicked.connect(lambda: self.folder.setText(
            QFileDialog.getExistingDirectory(self, "Export folder", self.folder.text() or default_folder)
            or self.folder.text()))
        lay.addWidget(self.folder)
        lay.addWidget(browse)
        self._form.addRow("Folder", row)
        self.quality = QComboBox()
        for value, label in (("fine", "Fine"), ("standard", "Standard"), ("coarse", "Coarse")):
            self.quality.addItem(label, value)
        self.quality.setCurrentIndex(max(0, self.quality.findData(settings.quality)))
        self._form.addRow("Mesh quality", self.quality)
        self.unit = QComboBox()
        for value, label in (("", "Document's unit"), ("mm", "mm"), ("inch", "inch")):
            self.unit.addItem(label, value)
        self.unit.setCurrentIndex(max(0, self.unit.findData(settings.unit)))
        self._form.addRow("STEP / IGES unit", self.unit)
        self.backup = QCheckBox("Keep a dated backup of the part and every file")
        self.backup.setChecked(settings.backup)
        self._form.addRow("Backup", self.backup)
        self.keep = QSpinBox()
        self.keep.setRange(1, 999)
        self.keep.setValue(settings.keep)
        self._form.addRow("Backups kept", self.keep)
        self.on_save = QCheckBox("Write the set again every time I save")
        self.on_save.setChecked(settings.on_save)
        self._form.addRow("Automatic", self.on_save)
        self._finish()

    def values(self) -> dict:
        return {"formats": [f for f, box in self.checks.items() if box.isChecked()],
                "folder": self.folder.text().strip(), "on_save": self.on_save.isChecked(),
                "backup": self.backup.isChecked(), "keep": self.keep.value(),
                "quality": self.quality.currentData(), "unit": self.unit.currentData()}


class McMasterDialog(_FormDialog):
    """McMaster-Carr API access: account, client certificate, whether to remember passwords."""

    def __init__(self, values: dict, parent=None):
        from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLineEdit, QPushButton, QWidget
        super().__init__("McMaster-Carr", parent)
        note = QLabel("McMaster-Carr's product API is for approved customers: ask eprocurement@mcmaster.com "
                      "for access. They send a client certificate and its password; you log in with your "
                      "mcmaster.com account.")
        note.setWordWrap(True)
        self._form.addRow(note)
        self.username = QLineEdit(values.get("username", ""))
        self._form.addRow("User name", self.username)
        self.password = QLineEdit(values.get("password", ""))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self._form.addRow("Password", self.password)
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        self.cert = QLineEdit(values.get("cert_path", ""))
        browse = QPushButton("Browse...")
        browse.clicked.connect(lambda: self.cert.setText(QFileDialog.getOpenFileName(
            self, "Client certificate", "", "Certificates (*.pfx *.p12 *.pem)")[0] or self.cert.text()))
        lay.addWidget(self.cert, 1)
        lay.addWidget(browse)
        self._form.addRow("Client certificate", row)
        self.cert_password = QLineEdit(values.get("cert_password", ""))
        self.cert_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._form.addRow("Certificate password", self.cert_password)
        self.remember = QCheckBox("Remember the passwords on this computer (stored readable by you only)")
        self.remember.setChecked(bool(values.get("remember")))
        self._form.addRow("", self.remember)
        self._finish()

    def values(self) -> dict:
        return {"username": self.username.text().strip(), "password": self.password.text(),
                "cert_path": self.cert.text().strip(), "cert_password": self.cert_password.text(),
                "remember": self.remember.isChecked()}
