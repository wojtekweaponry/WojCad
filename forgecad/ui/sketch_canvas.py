# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""2D sketch editor.

Shows the active sketch in its own plane coordinates and turns mouse input
into requests (signals). It never edits the sketch itself: the main window
converts each request into a command, so every sketch edit is validated,
logged and undoable.

Tools
- Select: click geometry to select (Shift adds), Delete removes it. Drag a
  point to move it. Double-click a point to type its coordinates, or a circle
  to type its diameter.
- Line: click points to draw connected lines. Click the first point again to
  close the shape; Esc or Enter ends the chain.
- Rectangle: two opposite corners. Circle: centre, then a point on it.
- Arc: centre, start point, end point (drawn counter-clockwise).
- Polygon: centre, then a corner.

Snapping: points snap to existing end points and centres first (orange
marker), otherwise to a 1 mm grid. Hold Ctrl to place freely.

Colours: blue geometry can still move (under-constrained), black geometry is
fully defined by its constraints, red means the constraints conflict.
Constraints are labelled next to the geometry (H, V, //, perpendicular,
=, T, ...) and dimensions show their value. Points can be selected too, for
constraints that need points.
Middle- or right-drag pans, the wheel zooms.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from forgecad.kernel.types import Seg
from forgecad.sketch.sketch import Sketch

SNAP_MM = 1.0
PICK_PX = 7.0
TOOLS = ("select", "line", "rectangle", "circle", "arc", "arc3", "tangent_arc", "polygon", "slot", "trim", "extend")
_HINTS = {
    "select": "Select: click geometry (Shift adds), Delete removes. Drag points to move; double-click to type values.",
    "line": "Line: click points; click the first point to close. Esc ends the chain.",
    "rectangle": "Rectangle: click two opposite corners. Esc cancels.",
    "circle": "Circle: click the centre, then a point on the circle. Esc cancels.",
    "arc": "Arc: click the centre, the start, then the end (counter-clockwise). Esc cancels.",
    "arc3": "3-point arc: click the start, a point on the arc, then the end. Esc cancels.",
    "tangent_arc": "Tangent arc: click near the end of a line or arc, then where the arc ends. Esc cancels.",
    "trim": "Trim: click the piece of a line, arc or circle to cut away (between crossings).",
    "extend": "Extend: click a line near the end to lengthen to the next line, arc or circle.",
    "polygon": "Polygon: click the centre, then a corner. Esc cancels.",
    "slot": "Slot: click both end centres, then a point setting the width. Esc cancels.",
}


class SketchCanvas(QWidget):
    lineDrawn = Signal(float, float, float, float)
    rectangleDrawn = Signal(float, float, float, float)
    circleDrawn = Signal(float, float, float)
    arcDrawn = Signal(float, float, float, float, float, float)
    polygonDrawn = Signal(float, float, float, float)
    slotDrawn = Signal(float, float, float, float, float)
    arc3Drawn = Signal(float, float, float, float, float, float)
    tangentArcDrawn = Signal(str, str, float, float)       # from entity, its end point, arc end x, y
    trimRequested = Signal(str, float, float)
    extendRequested = Signal(str, str)                     # line, end point
    pointMoved = Signal(str, float, float)
    pointEditRequested = Signal(str)
    circleEditRequested = Signal(str)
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
        self._clicks: list[tuple[float, float]] = []   # points placed so far by the active tool
        self._chain_start: tuple[float, float] | None = None
        self._cursor = (0.0, 0.0)
        self._snapped = False
        self._selected: set[str] = set()
        self._pan_from: QPointF | None = None
        self._drag_point: str | None = None
        self._drag_pos: tuple[float, float] | None = None
        self._press_pos: QPointF | None = None
        self._analysis = None
        self._highlight: set[str] = set()
        self.polygon_sides = 6

    # --- API --------------------------------------------------------------
    def set_sketch(self, sketch: Sketch | None, analysis=None) -> None:
        self._sketch = sketch
        self._analysis = analysis
        if sketch is not None:
            self._selected &= sketch.entity_ids() | set(sketch.points)
        else:
            self._selected.clear()
        self.update()

    def set_highlight(self, ids) -> None:
        """Emphasise geometry, e.g. the items a constraint selected in a list refers to."""
        self._highlight = set(ids)
        self.update()

    def clear_selection(self) -> None:
        self._selected.clear()
        self.update()

    def set_tool(self, tool: str) -> None:
        if tool not in TOOLS:
            raise ValueError(tool)
        self._tool, self._clicks, self._chain_start = tool, [], None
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

    def _raw_world(self, pos: QPointF) -> tuple[float, float]:
        o = self._ensure_origin()
        return (pos.x() - o.x()) / self._scale, (o.y() - pos.y()) / self._scale

    def _xy(self, pid: str) -> tuple[float, float]:
        if pid == self._drag_point and self._drag_pos is not None:
            return self._drag_pos
        p = self._sketch.points[pid]
        return p.x, p.y

    def _point_at(self, pos: QPointF) -> str | None:
        if self._sketch is None:
            return None
        x, y = self._raw_world(pos)
        best, best_d = None, PICK_PX / self._scale
        for pid, p in self._sketch.points.items():
            d = math.hypot(p.x - x, p.y - y)
            if d < best_d:
                best, best_d = pid, d
        return best

    def _snap(self, pos: QPointF, modifiers) -> tuple[float, float]:
        self._snapped = False
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            return self._raw_world(pos)
        hit = self._point_at(pos)
        if hit is not None and hit != self._drag_point:
            self._snapped = True
            p = self._sketch.points[hit]
            return p.x, p.y
        if self._chain_start is not None:
            sx, sy = self._chain_start
            x, y = self._raw_world(pos)
            if math.hypot(sx - x, sy - y) * self._scale < PICK_PX:
                self._snapped = True
                return self._chain_start
        x, y = self._raw_world(pos)
        return round(x / SNAP_MM) * SNAP_MM, round(y / SNAP_MM) * SNAP_MM

    # --- painting ---------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(250, 250, 252))
        self._paint_grid(p)
        sk = self._sketch
        if sk is not None:
            for lid, ln in sk.lines.items():
                p.setPen(self._pen(lid))
                p.drawLine(self._to_screen(*self._xy(ln.p1)), self._to_screen(*self._xy(ln.p2)))
            for aid, arc in sk.arcs.items():
                p.setPen(self._pen(aid))
                self._draw_arc(p, self._xy(arc.center), self._xy(arc.start), self._xy(arc.end))
            for cid, c in sk.circles.items():
                p.setPen(self._pen(cid))
                r = c.radius * self._scale
                p.drawEllipse(self._to_screen(*self._xy(c.center)), r, r)
            self._paint_points(p)
            self._paint_constraints(p)
        self._paint_preview(p)
        if self._snapped:
            p.setPen(QPen(QColor(235, 120, 0), 2))
            p.drawRect(QRectF(self._to_screen(*self._cursor) - QPointF(5, 5), QRectF(0, 0, 10, 10).size()))
        p.setPen(QColor(70, 70, 80))
        p.drawText(QRectF(10, 8, self.width() - 20, 20), _HINTS.get(self._tool, ""))
        p.end()

    def _draw_arc(self, p: QPainter, c, s, e, ccw: bool = True) -> None:
        seg = Seg(s, e, c, ccw)
        n = max(8, int(abs(seg.sweep) / (math.pi / 90)))
        path = QPainterPath(self._to_screen(*s))
        for i in range(1, n + 1):
            path.lineTo(self._to_screen(*seg.point_at(i / n)))
        p.drawPath(path)

    _GLYPHS = {"horizontal": "H", "vertical": "V", "parallel": "//", "perpendicular": "\u22a5",
               "equal_length": "=", "equal_radius": "=", "tangent": "T", "concentric": "\u25ce",
               "coincident": "\u2022", "point_on_line": "\u2022", "point_on_circle": "\u2022",
               "fix": "F"}

    def _anchor(self, ref: str) -> tuple[float, float]:
        sk = self._sketch
        if ref in sk.lines:
            a, b = self._xy(sk.lines[ref].p1), self._xy(sk.lines[ref].p2)
            return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if ref in sk.circles:
            c = self._xy(sk.circles[ref].center)
            return (c[0], c[1] + sk.circles[ref].radius)
        if ref in sk.arcs:
            arc = sk.arcs[ref]
            seg = Seg(self._xy(arc.start), self._xy(arc.end), self._xy(arc.center), True)
            return seg.point_at(0.5)
        if ref in sk.points:
            return self._xy(ref)
        return (0.0, 0.0)

    def _paint_constraints(self, p: QPainter) -> None:
        sk = self._sketch
        stack: dict[str, int] = {}
        conflicting = set(self._analysis.conflicting) if self._analysis is not None else set()
        for c in sk.constraints.values():
            ref = c.refs[0] if c.refs[0] != "origin" else (c.refs[1] if len(c.refs) > 1 else c.refs[0])
            n = stack.get(ref, 0)
            stack[ref] = n + 1
            at = self._to_screen(*self._anchor(ref)) + QPointF(6, -6 - 14 * n)
            text = c.label().split(" ", 1)[1] if c.is_dimension and c.type != "angle" else None
            if c.type == "angle":
                text = f"{c.value:g}\u00b0"
            elif c.is_dimension:
                text = ("\u00d8" if c.type == "diameter" else "R " if c.type == "radius" else "") + f"{abs(c.value):g}"
            else:
                text = self._GLYPHS.get(c.type, "?")
            colour = QColor(200, 30, 30) if c.id in conflicting else (
                QColor(230, 120, 0) if c.id in self._selected or c.id in self._highlight else QColor(90, 60, 140))
            p.setPen(colour)
            p.drawText(at, text)

    def _paint_points(self, p: QPainter) -> None:
        sk = self._sketch
        centres = {c.center for c in sk.circles.values()} | {a.center for a in sk.arcs.values()}
        origin = self._to_screen(0.0, 0.0)
        p.setPen(QPen(QColor(60, 60, 60), 1.5))
        p.drawEllipse(origin, 3.5, 3.5)
        for pid in sk.points:
            sp = self._to_screen(*self._xy(pid))
            if pid in self._selected:
                p.setPen(QPen(QColor(230, 120, 0), 2))
                p.drawEllipse(sp, 6, 6)
            if pid in centres:
                p.setPen(QPen(QColor(120, 120, 140), 1))
                p.drawLine(sp - QPointF(4, 0), sp + QPointF(4, 0))
                p.drawLine(sp - QPointF(0, 4), sp + QPointF(0, 4))
            else:
                p.setPen(QPen(QColor(20, 70, 170), 1))
                p.setBrush(QColor(255, 255, 255))
                p.drawRect(QRectF(sp.x() - 2.5, sp.y() - 2.5, 5, 5))
                p.setBrush(Qt.BrushStyle.NoBrush)

    def _entity_free(self, entity_id: str) -> bool:
        a, sk = self._analysis, self._sketch
        if a is None:
            return True
        if entity_id in sk.lines:
            pts = [sk.lines[entity_id].p1, sk.lines[entity_id].p2]
        elif entity_id in sk.arcs:
            arc = sk.arcs[entity_id]
            pts = [arc.center, arc.start, arc.end]
        elif entity_id in sk.circles:
            if entity_id in a.free_circles:
                return True
            pts = [sk.circles[entity_id].center]
        else:
            pts = [entity_id]
        return any(p in a.free_points for p in pts)

    def _pen(self, entity_id: str) -> QPen:
        pen = self._base_pen(entity_id)
        if self._sketch is not None and entity_id in self._sketch.construction:
            pen.setStyle(Qt.PenStyle.DashDotLine)
            pen.setWidthF(1.2)
        return pen

    def _base_pen(self, entity_id: str) -> QPen:
        if entity_id in self._selected:
            return QPen(QColor(230, 120, 0), 2.6)
        if entity_id in self._highlight:
            return QPen(QColor(0, 160, 120), 2.6)
        if self._analysis is not None and not self._analysis.solved:
            return QPen(QColor(200, 30, 30), 1.8)
        if not self._entity_free(entity_id):
            return QPen(QColor(25, 25, 30), 1.8)
        return QPen(QColor(20, 70, 170), 1.8)

    def _paint_grid(self, p: QPainter) -> None:
        o = self._ensure_origin()
        step = next(s for s in (1, 5, 10, 50, 100, 500, 1000, 5000, 10**9) if s * self._scale >= 14)
        p.setPen(QPen(QColor(226, 228, 234), 1))
        x = math.floor((0 - o.x()) / self._scale / step) * step
        while o.x() + x * self._scale <= self.width():
            sx = o.x() + x * self._scale
            p.drawLine(QPointF(sx, 0), QPointF(sx, self.height()))
            x += step
        y = math.floor((o.y() - self.height()) / self._scale / step) * step
        while o.y() - y * self._scale >= 0:
            sy = o.y() - y * self._scale
            p.drawLine(QPointF(0, sy), QPointF(self.width(), sy))
            y += step
        p.setPen(QPen(QColor(200, 70, 70), 1.2))   # X axis
        p.drawLine(QPointF(0, o.y()), QPointF(self.width(), o.y()))
        p.setPen(QPen(QColor(60, 150, 70), 1.2))   # Y axis
        p.drawLine(QPointF(o.x(), 0), QPointF(o.x(), self.height()))

    def _paint_preview(self, p: QPainter) -> None:
        if not self._clicks:
            return
        p.setPen(QPen(QColor(90, 90, 100), 1.2, Qt.PenStyle.DashLine))
        first, cur = self._clicks[0], self._cursor
        label = ""
        if self._tool == "line":
            p.drawLine(self._to_screen(*self._clicks[-1]), self._to_screen(*cur))
            label = f"L {math.dist(self._clicks[-1], cur):g} mm"
        elif self._tool == "rectangle":
            p.drawRect(QRectF(self._to_screen(*first), self._to_screen(*cur)).normalized())
            label = f"{abs(cur[0] - first[0]):g} x {abs(cur[1] - first[1]):g} mm"
        elif self._tool == "circle":
            r = math.dist(first, cur)
            p.drawEllipse(self._to_screen(*first), r * self._scale, r * self._scale)
            label = f"Ø {2 * r:g} mm"
        elif self._tool == "polygon":
            r = math.dist(first, cur)
            if r > 0:
                a0 = math.atan2(cur[1] - first[1], cur[0] - first[0])
                n = self.polygon_sides
                pts = [self._to_screen(first[0] + r * math.cos(a0 + 2 * math.pi * i / n),
                                       first[1] + r * math.sin(a0 + 2 * math.pi * i / n)) for i in range(n + 1)]
                for a, b in zip(pts, pts[1:]):
                    p.drawLine(a, b)
            label = f"{self.polygon_sides} sides, R {r:g} mm"
        elif self._tool == "slot":
            p.drawLine(self._to_screen(*first), self._to_screen(*(self._clicks[1] if len(self._clicks) > 1 else cur)))
            label = "slot"
        elif self._tool in ("arc3", "tangent_arc"):
            for a, b in zip(self._clicks, self._clicks[1:] + [cur]):
                p.drawLine(self._to_screen(*a), self._to_screen(*b))
            label = "arc"
        elif self._tool == "arc":
            if len(self._clicks) == 1:
                p.drawLine(self._to_screen(*first), self._to_screen(*cur))
                label = f"R {math.dist(first, cur):g} mm"
            elif math.dist(first, cur) > 0:
                r = math.dist(first, self._clicks[1])
                a = math.atan2(cur[1] - first[1], cur[0] - first[0])
                end = (first[0] + r * math.cos(a), first[1] + r * math.sin(a))
                if math.dist(end, self._clicks[1]) > 1e-9:
                    self._draw_arc(p, first, self._clicks[1], end)
                label = f"R {r:g} mm"
        p.setPen(QColor(40, 40, 50))
        p.drawText(self._to_screen(*cur) + QPointF(12, -8), label)

    # --- picking ----------------------------------------------------------
    def _pick_entity(self, pos: QPointF) -> str | None:
        if self._sketch is None:
            return None
        x, y = self._raw_world(pos)
        sk = self._sketch
        best, best_d = None, PICK_PX / self._scale
        for lid, ln in sk.lines.items():
            a, b = sk.points[ln.p1], sk.points[ln.p2]
            dx, dy = b.x - a.x, b.y - a.y
            t = max(0.0, min(1.0, ((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy)))
            d = math.hypot(x - (a.x + t * dx), y - (a.y + t * dy))
            if d < best_d:
                best, best_d = lid, d
        for cid, c in sk.circles.items():
            centre = sk.points[c.center]
            d = abs(math.hypot(x - centre.x, y - centre.y) - c.radius)
            if d < best_d:
                best, best_d = cid, d
        for aid, arc in sk.arcs.items():
            c, s, e = sk.points[arc.center], sk.points[arc.start], sk.points[arc.end]
            seg = Seg((s.x, s.y), (e.x, e.y), (c.x, c.y), True)
            ang = (math.atan2(y - c.y, x - c.x) - math.atan2(s.y - c.y, s.x - c.x)) % (2 * math.pi)
            if ang <= seg.sweep:
                d = abs(math.hypot(x - c.x, y - c.y) - seg.radius)
                if d < best_d:
                    best, best_d = aid, d
        return best

    # --- interaction ------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan_from = event.position()
            return
        if event.button() != Qt.MouseButton.LeftButton or self._sketch is None:
            return
        if self._tool == "select":
            point = self._point_at(event.position())
            if point is not None:
                # A press on a point selects it on release, or drags it if the mouse moves.
                self._drag_point, self._drag_pos = point, None
                self._press_pos = event.position()
                return
            hit = self._pick_entity(event.position())
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self._selected.clear()
            if hit:
                self._selected.add(hit)
            self.update()
            return
        if self._tool in ("trim", "extend") or (self._tool == "tangent_arc" and not self._clicks):
            self._pick_tool(event.position())
            self.update()
            return
        self._place(self._snap(event.position(), event.modifiers()))
        self.update()

    def _pick_tool(self, pos: QPointF) -> None:
        """Trim, extend and the first click of a tangent arc pick existing geometry."""
        hit = self._pick_entity(pos)
        sk = self._sketch
        if hit is None or sk is None:
            return
        x, y = self._raw_world(pos)
        if self._tool == "trim":
            self.trimRequested.emit(hit, x, y)
            return
        if hit in sk.lines:
            ends = (sk.lines[hit].p1, sk.lines[hit].p2)
        elif hit in sk.arcs and self._tool == "tangent_arc":
            ends = (sk.arcs[hit].start, sk.arcs[hit].end)
        else:
            return
        end = min(ends, key=lambda pid: math.hypot(sk.points[pid].x - x, sk.points[pid].y - y))
        if self._tool == "extend":
            self.extendRequested.emit(hit, end)
        else:
            self._tangent_from = (hit, end)
            self._clicks = [(sk.points[end].x, sk.points[end].y)]

    def _place(self, pt: tuple[float, float]) -> None:
        tool, clicks = self._tool, self._clicks
        if tool == "line":
            if not clicks:
                clicks.append(pt)
                self._chain_start = pt
                return
            prev = clicks[-1]
            if math.dist(prev, pt) == 0:
                return
            self.lineDrawn.emit(prev[0], prev[1], pt[0], pt[1])
            if self._chain_start is not None and math.dist(pt, self._chain_start) < 1e-12:
                self._clicks, self._chain_start = [], None     # closed the shape
            else:
                self._clicks = [pt]
            return
        if tool == "tangent_arc":
            hit, end = getattr(self, "_tangent_from", (None, None))
            self._clicks = []
            if hit is not None:
                self.tangentArcDrawn.emit(hit, end, pt[0], pt[1])
            return
        clicks.append(pt)
        needed = 3 if tool in ("arc", "arc3", "slot") else 2
        if len(clicks) < needed:
            return
        self._clicks = []
        if tool == "rectangle":
            self.rectangleDrawn.emit(clicks[0][0], clicks[0][1], pt[0], pt[1])
        elif tool == "circle":
            self.circleDrawn.emit(clicks[0][0], clicks[0][1], math.dist(clicks[0], pt))
        elif tool == "polygon":
            self.polygonDrawn.emit(clicks[0][0], clicks[0][1], pt[0], pt[1])
        elif tool == "arc":
            (cx, cy), (sx, sy) = clicks[0], clicks[1]
            self.arcDrawn.emit(cx, cy, sx, sy, pt[0], pt[1])
        elif tool == "arc3":
            (x1, y1), (x2, y2) = clicks[0], clicks[1]
            self.arc3Drawn.emit(x1, y1, x2, y2, pt[0], pt[1])
        elif tool == "slot":
            (x1, y1), (x2, y2) = clicks[0], clicks[1]
            length = math.hypot(x2 - x1, y2 - y1)
            if length > 0:
                half = abs((x2 - x1) * (pt[1] - y1) - (y2 - y1) * (pt[0] - x1)) / length
                self.slotDrawn.emit(x1, y1, x2, y2, 2 * half)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._tool != "select" or event.button() != Qt.MouseButton.LeftButton:
            return
        self._drag_point, self._drag_pos = None, None
        point = self._point_at(event.position())
        if point is not None:
            self.pointEditRequested.emit(point)
            return
        hit = self._pick_entity(event.position())
        if hit and self._sketch is not None and hit in self._sketch.circles:
            self.circleEditRequested.emit(hit)

    def mouseMoveEvent(self, event) -> None:
        if self._pan_from is not None:
            self._origin = self._ensure_origin() + (event.position() - self._pan_from)
            self._pan_from = event.position()
        self._cursor = self._snap(event.position(), event.modifiers())
        if self._drag_point is not None and event.buttons() & Qt.MouseButton.LeftButton:
            moved = self._press_pos is None or (event.position() - self._press_pos).manhattanLength() > 3
            if moved or self._drag_pos is not None:
                self._drag_pos = self._cursor
        self.cursorMoved.emit(*self._cursor)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan_from = None
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag_point is not None:
            point, pos = self._drag_point, self._drag_pos
            self._drag_point, self._drag_pos, self._press_pos = None, None, None
            if pos is not None:
                p = self._sketch.points.get(point) if self._sketch else None
                if p is not None and (p.x, p.y) != pos:
                    self.pointMoved.emit(point, pos[0], pos[1])
            else:   # a click: select the point
                if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    self._selected.clear()
                self._selected.add(point)
            self.update()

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
        key = event.key()
        if key in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._clicks:
                self._clicks, self._chain_start = [], None
            elif key == Qt.Key.Key_Escape:
                self.set_tool("select")
            self.update()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._selected:
            self.deleteRequested.emit(self.selected_ids())
        else:
            super().keyPressEvent(event)
