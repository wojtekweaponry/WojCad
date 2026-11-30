"""2D sketch editor.

Shows the active sketch in its own plane coordinates and turns mouse input
into requests (signals). It never edits the sketch itself: the main window
converts each request into a command, so every sketch edit is validated,
logged and undoable.

Mouse: left-click places points for the active tool or selects geometry,
middle- or right-drag pans, wheel zooms. Points snap to a 1 mm grid; hold
Ctrl to place freely. Esc cancels, Delete removes the selection.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from forgecad.sketch.sketch import Sketch

SNAP_MM = 1.0
PICK_PX = 7.0


class SketchCanvas(QWidget):
    rectangleDrawn = Signal(float, float, float, float)
    circleDrawn = Signal(float, float, float)
    deleteRequested = Signal(list)
    cursorMoved = Signal(float, float)
    toolChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._sketch: Sketch | None = None
        self._scale = 5.0                    # pixels per mm
        self._origin: QPointF | None = None  # screen position of sketch (0, 0)
        self._tool = "select"
        self._first: tuple[float, float] | None = None
        self._cursor = (0.0, 0.0)
        self._selected: set[str] = set()
        self._pan_from: QPointF | None = None

    # --- API --------------------------------------------------------------
    def set_sketch(self, sketch: Sketch | None) -> None:
        self._sketch = sketch
        if sketch is not None:
            self._selected &= set(sketch.lines) | set(sketch.circles)
        else:
            self._selected.clear()
        self.update()

    def set_tool(self, tool: str) -> None:
        self._tool, self._first = tool, None
        self.toolChanged.emit(tool)
        self.update()

    def tool(self) -> str:
        return self._tool

    def selected_ids(self) -> list[str]:
        return sorted(self._selected)

    # --- coordinates ------------------------------------------------------
    def _ensure_origin(self) -> QPointF:
        if self._origin is None:
            self._origin = QPointF(self.width() / 2, self.height() / 2)
        return self._origin

    def _to_screen(self, x: float, y: float) -> QPointF:
        o = self._ensure_origin()
        return QPointF(o.x() + x * self._scale, o.y() - y * self._scale)

    def _to_world(self, pos: QPointF, snap: bool) -> tuple[float, float]:
        o = self._ensure_origin()
        x, y = (pos.x() - o.x()) / self._scale, (o.y() - pos.y()) / self._scale
        if snap:
            x, y = round(x / SNAP_MM) * SNAP_MM, round(y / SNAP_MM) * SNAP_MM
        return x, y

    # --- painting ---------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(250, 250, 252))
        self._paint_grid(p)
        if self._sketch is not None:
            for lid, ln in self._sketch.lines.items():
                a, b = self._sketch.points[ln.p1], self._sketch.points[ln.p2]
                p.setPen(self._pen(lid))
                p.drawLine(self._to_screen(a.x, a.y), self._to_screen(b.x, b.y))
            for cid, c in self._sketch.circles.items():
                centre = self._sketch.points[c.center]
                p.setPen(self._pen(cid))
                r = c.radius * self._scale
                p.drawEllipse(self._to_screen(centre.x, centre.y), r, r)
        self._paint_preview(p)
        p.setPen(QColor(70, 70, 80))
        hints = {"select": "Select: click geometry, Delete removes it.",
                 "rectangle": "Rectangle: click two opposite corners. Esc cancels.",
                 "circle": "Circle: click the centre, then a point on the circle. Esc cancels."}
        p.drawText(QRectF(10, 8, self.width() - 20, 20), hints.get(self._tool, ""))
        p.end()

    def _pen(self, entity_id: str) -> QPen:
        if entity_id in self._selected:
            return QPen(QColor(230, 120, 0), 2.6)
        return QPen(QColor(20, 70, 170), 1.8)

    def _paint_grid(self, p: QPainter) -> None:
        o = self._ensure_origin()
        step = next(s for s in (1, 5, 10, 50, 100, 500, 1000, 5000, 10**9) if s * self._scale >= 14)
        p.setPen(QPen(QColor(226, 228, 234), 1))
        first_x = math.floor((0 - o.x()) / self._scale / step) * step
        x = first_x
        while o.x() + x * self._scale <= self.width():
            sx = o.x() + x * self._scale
            p.drawLine(QPointF(sx, 0), QPointF(sx, self.height()))
            x += step
        first_y = math.floor((o.y() - self.height()) / self._scale / step) * step
        y = first_y
        while o.y() - y * self._scale >= 0:
            sy = o.y() - y * self._scale
            p.drawLine(QPointF(0, sy), QPointF(self.width(), sy))
            y += step
        p.setPen(QPen(QColor(200, 70, 70), 1.2))   # X axis
        p.drawLine(QPointF(0, o.y()), QPointF(self.width(), o.y()))
        p.setPen(QPen(QColor(60, 150, 70), 1.2))   # Y axis
        p.drawLine(QPointF(o.x(), 0), QPointF(o.x(), self.height()))

    def _paint_preview(self, p: QPainter) -> None:
        if self._first is None:
            return
        pen = QPen(QColor(90, 90, 100), 1.2, Qt.PenStyle.DashLine)
        p.setPen(pen)
        (x1, y1), (x2, y2) = self._first, self._cursor
        if self._tool == "rectangle":
            p.drawRect(QRectF(self._to_screen(x1, y1), self._to_screen(x2, y2)).normalized())
            label = f"{abs(x2 - x1):g} x {abs(y2 - y1):g} mm"
        else:
            r = math.hypot(x2 - x1, y2 - y1)
            p.drawEllipse(self._to_screen(x1, y1), r * self._scale, r * self._scale)
            label = f"R {r:g} mm"
        p.setPen(QColor(40, 40, 50))
        p.drawText(self._to_screen(x2, y2) + QPointF(12, -8), label)

    # --- interaction ------------------------------------------------------
    def _pick(self, pos: QPointF) -> str | None:
        if self._sketch is None:
            return None
        x, y = self._to_world(pos, snap=False)
        best, best_d = None, PICK_PX / self._scale
        for lid, ln in self._sketch.lines.items():
            a, b = self._sketch.points[ln.p1], self._sketch.points[ln.p2]
            dx, dy = b.x - a.x, b.y - a.y
            t = max(0.0, min(1.0, ((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy)))
            d = math.hypot(x - (a.x + t * dx), y - (a.y + t * dy))
            if d < best_d:
                best, best_d = lid, d
        for cid, c in self._sketch.circles.items():
            centre = self._sketch.points[c.center]
            d = abs(math.hypot(x - centre.x, y - centre.y) - c.radius)
            if d < best_d:
                best, best_d = cid, d
        return best

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan_from = event.position()
            return
        if event.button() != Qt.MouseButton.LeftButton or self._sketch is None:
            return
        snap = not (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        point = self._to_world(event.position(), snap)
        if self._tool == "select":
            hit = self._pick(event.position())
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self._selected.clear()
            if hit:
                self._selected.add(hit)
        elif self._first is None:
            self._first = point
        else:
            first, self._first = self._first, None
            if self._tool == "rectangle":
                self.rectangleDrawn.emit(first[0], first[1], point[0], point[1])
            elif self._tool == "circle":
                self.circleDrawn.emit(first[0], first[1], math.hypot(point[0] - first[0], point[1] - first[1]))
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._pan_from is not None:
            delta = event.position() - self._pan_from
            self._origin = self._ensure_origin() + delta
            self._pan_from = event.position()
        snap = not (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        self._cursor = self._to_world(event.position(), snap)
        self.cursorMoved.emit(*self._cursor)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan_from = None

    def wheelEvent(self, event) -> None:
        if not event.angleDelta().y():
            return
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        new_scale = max(0.02, min(2000.0, self._scale * factor))
        pos, o = event.position(), self._ensure_origin()
        ratio = new_scale / self._scale          # keep the point under the cursor fixed
        self._origin = QPointF(pos.x() - (pos.x() - o.x()) * ratio, pos.y() - (pos.y() - o.y()) * ratio)
        self._scale = new_scale
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if self._first is not None:
                self._first = None
            else:
                self.set_tool("select")
            self.update()
        elif event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._selected:
            self.deleteRequested.emit(self.selected_ids())
        else:
            super().keyPressEvent(event)
