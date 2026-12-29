# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""The drafting workspace: a sheet you zoom and pan, sheet tabs, and tools that
snap to the drawn geometry to place dimensions, callouts, notes and balloons.

Clicks are turned into paper millimetres and handed to `click(x, y)` / `hover(x, y)`,
which the tests drive directly. Tools:
  select       click an annotation or view; drag to move it; Delete removes it;
               double-click edits its text
  dimension    smart: click two points, then where the dimension goes (horizontal,
               vertical or aligned from where you put it)
  horizontal / vertical / aligned   the same, forced
  radius / diameter / hole          click a circle or arc, then where the text goes
  note         click where the note goes
  leader       click what it points at, then where the text goes
  balloon      click what it points at, then where the balloon goes
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QTransform
from PySide6.QtWidgets import QHBoxLayout, QTabBar, QToolButton, QVBoxLayout, QWidget

from forgecad.core.errors import ForgeCadError
from forgecad.drafting.model import to_paper, to_view
from forgecad.drafting.render import paper_transform, render_sheet

TOOLS = ("select", "dimension", "horizontal", "vertical", "aligned", "radius", "diameter", "hole", "note",
         "leader", "balloon", "angle", "section", "detail", "fcf", "datum", "finish", "ordinate_x", "ordinate_y",
         "centerline", "offset_section", "auxiliary", "breakout")
PROMPTS = {
    "select": "Select: click a dimension, note or view; drag to move; Delete removes; double-click edits text.",
    "dimension": "Dimension: click the first point (ends, midpoints and centres snap).",
    "horizontal": "Horizontal dimension: click the first point.",
    "vertical": "Vertical dimension: click the first point.",
    "aligned": "Aligned dimension: click the first point.",
    "radius": "Radius: click a circle or arc.",
    "diameter": "Diameter: click a circle.",
    "hole": "Hole callout: click a hole (a circle seen end on).",
    "note": "Note: click where the note goes.",
    "leader": "Leader note: click what the note points at.",
    "balloon": "Balloon: click the part it points at.",
    "angle": "Angle: click the first straight edge.",
    "section": "Section: click one end of the cutting line across a view (centres and ends snap).",
    "detail": "Detail: click the middle of the area to enlarge.",
    "fcf": "Geometric tolerance: click the feature the frame points at.",
    "datum": "Datum: click the edge or surface that is the datum.",
    "finish": "Surface finish: click the straight edge of the surface.",
    "ordinate_x": "Ordinate (horizontal values): click the zero point.",
    "ordinate_y": "Ordinate (vertical values): click the zero point.",
    "centerline": "Centre line: click the first of two parallel edges.",
    "offset_section": "Offset section: click the corners of a stepped cutting line (cut, step, cut...); "
                      "double-click the last corner, then click where the section goes.",
    "breakout": "Broken-out section: click the corners of the area to cut away on a view; double-click the "
                "last corner, then click the depth in another view (a hole centre snaps) or on empty paper to type it.",
    "auxiliary": "Auxiliary view: click the sloped edge, then where the view goes (on the side it looks from).",
}


class SheetCanvas(QWidget):
    message = Signal(str)
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(300, 200)
        self.session = None
        self.sheet_index = 0
        self.zoom, self.pan = 1.0, [0.0, 0.0]
        self.tool = "select"
        self.selected = ""
        self.selected_view = ""
        self._clicks: list = []
        self._snap = None             # (x, y, kind) on paper, for the marker
        self._preview = None
        self._drag = None             # (start paper point, what) while dragging
        self._pan_from = None
        # answers the editor asks for (the window replaces these with dialogs)
        self.ask_text = lambda title, current="": None
        self.ask_thread = lambda: ""
        self.ask_fcf = lambda current=None: None   # {"symbol", "tolerance", "diameter", "modifier", "datums", "leader"}
        self._ordinate = ""                   # the ordinate group being added to

    # ---- plumbing -----------------------------------------------------------------------
    @property
    def sheet(self):
        if self.session is None or not self.session.drawing.sheets:
            return None
        self.sheet_index = min(self.sheet_index, len(self.session.drawing.sheets) - 1)
        return self.session.drawing.sheets[self.sheet_index]

    def set_session(self, session) -> None:
        self.session = session
        self.sheet_index = 0
        self.reset_view()
        self.set_tool("select")

    def reset_view(self) -> None:
        self.zoom, self.pan = 0.95, [0.0, 0.0]
        self.update()

    def set_tool(self, tool: str) -> None:
        self._ordinate = ""
        if tool not in TOOLS:
            raise ValueError(tool)
        self.tool = tool
        self._clicks, self._preview = [], None
        self.message.emit(PROMPTS[tool])
        self.update()

    def _transform(self) -> QTransform:
        t = QTransform()
        if self.sheet is None:
            return t
        # build the same transform paper_transform applies, without painting
        from forgecad.drafting.model import SHEETS
        W, H = SHEETS[self.sheet.size]
        k = min(self.width() / W, self.height() / H) * self.zoom
        t.translate(self.width() / 2 + self.pan[0], self.height() / 2 + self.pan[1])
        t.scale(k, -k)
        t.translate(-W / 2, -H / 2)
        return t

    def to_paper_point(self, x: float, y: float) -> tuple[float, float]:
        inv, _ok = self._transform().inverted()
        q = inv.map(QPointF(x, y))
        return q.x(), q.y()

    def mm_per_pixel(self) -> float:
        a, b = self.to_paper_point(0, 0), self.to_paper_point(10, 0)
        return abs(b[0] - a[0]) / 10

    def _fail(self, exc) -> None:
        self.message.emit(f"Not done: {exc}")

    # ---- painting -----------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#7d8894"))
        if self.sheet is None:
            p.setPen(QColor("white"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       "No drawing open. Drawing > New Drawing from Part makes one.")
            return
        p.save()
        paper_transform(p, self.sheet, self.width(), self.height(), self.zoom, self.pan)
        render_sheet(p, self.session, self.sheet, self.selected, self._snap, self._preview)
        if self.tool == "breakout" and self._clicks:             # the outline so far
            from PySide6.QtCore import QPointF
            from PySide6.QtGui import QPen
            pts = [QPointF(*q) for q in self._clicks if q != "end"]
            if "end" in self._clicks:
                pts.append(pts[0])
            p.setPen(QPen(QColor("#1e88e5"), 0.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(pts)
        if self.selected_view:
            for v in self.sheet.views:
                if v.id == self.selected_view:
                    from PySide6.QtCore import QRectF
                    from PySide6.QtGui import QPen
                    x0, y0, x1, y1 = self.session.view_bounds_paper(v, 3.0)
                    pen = QPen(QColor("#1e88e5"), 0.4)
                    pen.setStyle(Qt.PenStyle.DashLine)
                    p.setPen(pen)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(QRectF(x0, y0, x1 - x0, y1 - y0))
        p.restore()

    # ---- the tools (paper coordinates) ---------------------------------------------------
    def reach(self) -> float:
        return max(1.0, 8 * self.mm_per_pixel()) if self.width() > 0 else 3.0

    def hover(self, x: float, y: float) -> None:
        if self.session is None or self.sheet is None:
            return
        self._snap = None
        self._preview = None
        sheet = self.sheet
        dim_tools = ("dimension", "horizontal", "vertical", "aligned")
        if self.tool in dim_tools + ("leader", "balloon") and len(self._clicks) < (2 if self.tool in dim_tools else 1):
            hit = self.session.snap(sheet, x, y, self.reach())
            if hit:
                self._snap = (*hit[2], hit[1][2])
        elif self.tool in ("radius", "diameter", "hole") and not self._clicks:
            hit = self.session.circle_at(sheet, x, y, self.reach())
            if hit:
                v, (cx, cy, r, _f) = hit
                self._snap = (*to_paper(v, cx, cy), "centre")
        if self.tool in dim_tools and len(self._clicks) == 2:
            self._preview = self._dimension_preview(x, y)
        elif self.tool in ("radius", "diameter", "hole") and len(self._clicks) == 1:
            v, (cx, cy, r, _f) = self._clicks[0]
            self._preview = {"id": "preview", "type": self.tool, "view": v.id, "center": [cx, cy], "r": r,
                             "at": list(to_view(v, x, y))}
        self.update()

    def _dimension_preview(self, x, y):
        (va, a), (vb, b) = self._clicks
        orient = self.tool if self.tool != "dimension" else "auto"
        if orient == "auto":
            pa, pb = to_paper(va, *a[:2]), to_paper(vb, *b[:2])
            if min(pa[0], pb[0]) <= x <= max(pa[0], pb[0]) and not min(pa[1], pb[1]) <= y <= max(pa[1], pb[1]):
                orient = "horizontal"
            elif min(pa[1], pb[1]) <= y <= max(pa[1], pb[1]) and not min(pa[0], pb[0]) <= x <= max(pa[0], pb[0]):
                orient = "vertical"
            else:
                orient = "aligned"
        return {"id": "preview", "type": "linear", "view": va.id, "orient": orient, "p1": list(a[:2]),
                "p2": list(b[:2]), "at": list(to_view(va, x, y))}

    def click(self, x: float, y: float, double: bool = False) -> None:
        if self.session is None or self.sheet is None:
            return
        sheet = self.sheet
        try:
            if self.tool == "select":
                self._select(x, y, double)
            elif self.tool in ("dimension", "horizontal", "vertical", "aligned"):
                if len(self._clicks) < 2:
                    hit = self.session.snap(sheet, x, y, self.reach())
                    if hit is None:
                        self.message.emit("Click on an end, midpoint or centre (they light up when near).")
                        return
                    self._clicks.append((hit[0], hit[1]))
                    self.message.emit("Click the second point." if len(self._clicks) == 1
                                      else "Click where the dimension goes.")
                else:
                    (va, a), (vb, b) = self._clicks
                    self._clicks = []
                    orient = "auto" if self.tool == "dimension" else self.tool
                    ann = self.session.add_dimension(sheet, to_paper(va, *a[:2]), to_paper(vb, *b[:2]), (x, y),
                                                     orient, reach=0.01)
                    self._done(ann, PROMPTS[self.tool])
            elif self.tool in ("radius", "diameter", "hole"):
                if not self._clicks:
                    hit = self.session.circle_at(sheet, x, y, self.reach())
                    if hit is None:
                        self.message.emit("Click on the line of a circle or arc.")
                        return
                    self._clicks.append(hit)
                    self.message.emit("Click where the text goes.")
                else:
                    v, (cx, cy, r, _f) = self._clicks.pop()
                    thread = self.ask_thread() if self.tool == "hole" else ""
                    if thread is None:
                        return
                    edge = to_paper(v, cx + r, cy)
                    ann = self.session.add_circle_note(sheet, self.tool, edge, (x, y), thread, reach=0.01)
                    self._done(ann, PROMPTS[self.tool])
            elif self.tool in ("angle", "section", "detail"):
                self._clicks.append((x, y))
                if len(self._clicks) < 3:
                    self.message.emit({"angle": ("Click the second straight edge.", "Click where the angle goes."),
                                       "section": ("Click the other end of the cutting line.",
                                                   "Click where the section view goes (on this sheet)."),
                                       "detail": ("Click to set the size of the circle.",
                                                  "Click where the enlarged detail goes.")}[self.tool][len(self._clicks) - 1])
                    return
                a, b, c = self._clicks
                self._clicks = []
                if self.tool == "angle":
                    ann = self.session.add_angle(sheet, a, b, c, self.reach())
                    self._done(ann, PROMPTS["angle"])
                else:
                    if self.tool == "section":
                        v = self.session.add_section_view(sheet, a, b, c, reach=self.reach())
                    else:
                        v = self.session.add_detail_view(sheet, a, b, c, reach=self.reach())
                    self.selected, self.selected_view = "", v.id
                    self.changed.emit()
                    self.message.emit(f"Added {('section ' + v.ref['letter'] + '-' + v.ref['letter']) if v.kind == 'section' else 'detail ' + v.ref['letter']}.")
            elif self.tool == "note":
                text = self.ask_text("Note")
                if text:
                    self._done(self.session.add_note(sheet, text, (x, y)), PROMPTS["note"])
            elif self.tool in ("leader", "balloon"):
                if not self._clicks:
                    self._clicks.append((x, y))
                    self.message.emit("Click where the " + ("text" if self.tool == "leader" else "balloon") + " goes.")
                else:
                    target = self._clicks.pop()
                    text = "" if self.tool == "balloon" else self.ask_text("Leader note")
                    if self.tool == "leader" and not text:
                        return
                    ann = self.session.add_note(sheet, text or "", (x, y), leader=target,
                                                balloon=self.tool == "balloon", reach=self.reach())
                    self._done(ann, PROMPTS[self.tool])
            elif self.tool in ("fcf", "datum"):
                if not self._clicks:
                    self._clicks.append((x, y))
                    self.message.emit("Click where the " + ("frame" if self.tool == "fcf" else "datum letter")
                                      + " goes.")
                    return
                target = self._clicks.pop()
                if self.tool == "datum":
                    ann = self.session.add_datum(sheet, target, (x, y), reach=self.reach())
                else:
                    spec = self.ask_fcf(None)
                    if not spec:
                        return
                    ann = self.session.add_fcf(sheet, spec["symbol"], spec["tolerance"], (x, y),
                                               leader=target if spec.get("leader", True) else None,
                                               diameter=spec.get("diameter", False), modifier=spec.get("modifier", ""),
                                               datums=spec.get("datums", ()), reach=self.reach())
                self._done(ann, PROMPTS[self.tool])
            elif self.tool == "finish":
                default = "Ra 1.6" if self.session.drawing.style.units == "mm" else "Ra 63"
                text = self.ask_text("Surface finish (roughness value)", default)
                if text is None:
                    return
                self._done(self.session.add_finish(sheet, (x, y), text, reach=self.reach()), PROMPTS["finish"])
            elif self.tool in ("ordinate_x", "ordinate_y"):
                if not self._ordinate:
                    ann = self.session.add_ordinate(sheet, (x, y), self.tool[-1], reach=self.reach())
                    self._ordinate = ann["id"]
                    self.selected = ann["id"]
                    self.changed.emit()
                    self.message.emit("Click each point to give a value; right-click or Esc when done. "
                                      "Drag the values afterwards to move their row.")
                else:
                    self.session.add_ordinate_point(self._ordinate, (x, y), reach=self.reach())
                    self.changed.emit()
            elif self.tool == "offset_section":
                if self._clicks and self._clicks[-1] == "end":
                    pts = self._clicks[:-1]
                    self._clicks = []
                    v = self.session.add_offset_section(sheet, pts, (x, y), reach=self.reach())
                    self.selected, self.selected_view = "", v.id
                    self.changed.emit()
                    self.message.emit(f"Added offset section {v.ref['letter']}-{v.ref['letter']}.")
                elif double:
                    if not self._clicks or self._clicks[-1] != (x, y):
                        self._clicks.append((x, y))
                    self._clicks.append("end")
                    self.message.emit("Click where the section view goes.")
                else:
                    self._clicks.append((x, y))
                    self.message.emit(f"Corner {len(self._clicks)}: click the next corner; double-click the last.")
            elif self.tool == "breakout":
                if self._clicks and self._clicks[-1] == "end":
                    pts = self._clicks[:-1]
                    if self.session.view_at(sheet, x, y) is None:        # empty paper: type the depth
                        inch = self.session.drawing.style.units == "inch"
                        text = self.ask_text(f"Break-out depth from the nearest surface ({'inch' if inch else 'mm'})")
                        if text is None:
                            return
                        try:
                            depth = float(text) * (25.4 if inch else 1.0)
                        except ValueError:
                            self.message.emit("Type the depth as a number, or click it in another view.")
                            return
                        v = self.session.add_breakout(sheet, pts, depth=depth)
                    else:
                        v = self.session.add_breakout(sheet, pts, depth_at=(x, y), reach=self.reach())
                    self._clicks = []
                    self.selected, self.selected_view = "", v.id
                    self.changed.emit()
                    self.message.emit("Added a broken-out section. Drawing > Remove Broken-out Sections takes it off.")
                elif double:
                    if not self._clicks or self._clicks[-1] != (x, y):
                        self._clicks.append((x, y))
                    self._clicks.append("end")
                    self.message.emit("Click the depth in another view (a hole centre snaps), or on empty paper to "
                                      "type it.")
                else:
                    self._clicks.append((x, y))
                    self.message.emit(f"Corner {len(self._clicks)}: click the next corner; double-click the last.")
            elif self.tool == "auxiliary":
                if not self._clicks:
                    self._clicks.append((x, y))
                    self.message.emit("Click where the auxiliary view goes, on the side it looks from.")
                    return
                pick = self._clicks.pop()
                v = self.session.add_auxiliary_view(sheet, pick, (x, y), reach=self.reach())
                self.selected, self.selected_view = "", v.id
                self.changed.emit()
                self.message.emit(f"Added view {v.ref['letter']}.")
            elif self.tool == "centerline":
                if not self._clicks:
                    self._clicks.append((x, y))
                    self.message.emit("Click the second, parallel edge.")
                    return
                a = self._clicks.pop()
                self._done(self.session.add_centerline(sheet, a, (x, y), reach=self.reach()), PROMPTS["centerline"])
        except ForgeCadError as exc:
            self._clicks = []
            self._fail(exc)
        self.update()

    def _done(self, ann, prompt):
        self.selected = ann["id"]
        self.changed.emit()
        self.message.emit(prompt)

    def _anchor(self, ann):
        sheet = self.sheet
        if "sheet_at" in ann:
            return ann["sheet_at"]
        for v in sheet.views:
            if v.id == ann.get("view"):
                if ann["type"] == "finish":
                    return to_paper(v, *ann["point"])
                if ann["type"] == "ordinate":
                    return to_paper(v, *ann["origin"])
                if ann["type"] == "centerline":
                    (a, b), (c, d) = ann["l1"], ann["l2"]
                    return to_paper(v, (a[0] + b[0] + c[0] + d[0]) / 4, (a[1] + b[1] + c[1] + d[1]) / 4)
                return to_paper(v, *ann["at"]) if "at" in ann else None
        return None

    def annotation_at(self, x, y):
        best, best_d = None, self.reach() * 1.5
        for ann in self.sheet.annotations:
            a = self._anchor(ann)
            if a is None:
                continue
            d = math.hypot(a[0] - x, a[1] - y)
            if d <= best_d:
                best, best_d = ann, d
        return best

    def _select(self, x, y, double):
        ann = self.annotation_at(x, y)
        self.selected = ann["id"] if ann else ""
        view = None if ann else self.session.view_at(self.sheet, x, y, 0.0)
        self.selected_view = view.id if view else ""
        if double and ann is not None:
            self.edit_selected()
        elif ann is not None:
            self.message.emit("Selected. Drag to move, Delete to remove, double-click to edit the text.")
        elif view is not None:
            self.message.emit(f"{view.orient.capitalize()} view selected: drag to move it.")

    def edit_selected(self) -> None:
        if not self.selected:
            return
        _s, ann = self.session.find(self.selected)
        from forgecad.drafting.model import label
        if ann["type"] == "centerline":
            return
        if ann["type"] == "fcf":
            spec = self.ask_fcf(ann)
            if spec:
                try:
                    self.session.edit_fcf(ann["id"], spec["symbol"], spec["tolerance"], spec.get("diameter", False),
                                          spec.get("modifier", ""), spec.get("datums", ()))
                except ForgeCadError as exc:
                    self._fail(exc)
            self.changed.emit()
            self.update()
            return
        if ann["type"] in ("note", "balloon", "datum", "finish"):
            text = self.ask_text("Edit text", ann.get("text", ""))
            if text is not None:
                self.session.edit_annotation(ann["id"], text=text)
        else:
            current = "\n".join(label(self.session.drawing, ann))
            text = self.ask_text("Text shown (clear it to show the measured value again)", current)
            if text is not None:
                rows = [r for r in text.splitlines()]
                measured = label(self.session.drawing, {**ann, "override": None})
                self.session.edit_annotation(ann["id"], override=None if (not text.strip() or rows == measured) else rows)
        self.changed.emit()
        self.update()

    def delete_selected(self) -> bool:
        try:
            if self.selected:
                self.session.delete_annotation(self.selected)
                self.selected = ""
            elif self.selected_view:
                self.session.delete_view(self.selected_view)
                self.selected_view = ""
            else:
                return False
        except ForgeCadError as exc:
            self._fail(exc)
            return False
        self.changed.emit()
        self.update()
        return True

    def drag(self, start, end) -> None:
        """Move the selected annotation (or view) from paper point start to end."""
        try:
            if self.selected:
                self.session.move_annotation(self.selected, end)
            elif self.selected_view:
                self.session.set_view(self.selected_view, move=(end[0] - start[0], end[1] - start[1]))
            else:
                return
        except ForgeCadError as exc:
            self._fail(exc)
            return
        self.changed.emit()
        self.update()

    # ---- mouse --------------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._pan_from = (event.position().x(), event.position().y(), tuple(self.pan))
            return
        if event.button() != Qt.MouseButton.LeftButton:
            if event.button() == Qt.MouseButton.RightButton:     # right click cancels the tool's clicks
                self._clicks, self._preview, self._ordinate = [], None, ""
                self.message.emit(PROMPTS[self.tool])
                self.update()
            return
        x, y = self.to_paper_point(event.position().x(), event.position().y())
        if self.tool == "select":
            self.click(x, y)
            if self.selected or self.selected_view:
                self._drag = (x, y)
        else:
            self.click(x, y)

    def mouseDoubleClickEvent(self, event) -> None:
        if self.tool in ("offset_section", "breakout") and event.button() == Qt.MouseButton.LeftButton:
            x, y = self.to_paper_point(event.position().x(), event.position().y())
            self.click(x, y, double=True)
            return
        if self.tool == "select" and event.button() == Qt.MouseButton.LeftButton:
            x, y = self.to_paper_point(event.position().x(), event.position().y())
            self.click(x, y, double=True)

    def mouseMoveEvent(self, event) -> None:
        if self._pan_from is not None:
            x0, y0, (px, py) = self._pan_from
            self.pan = [px + event.position().x() - x0, py + event.position().y() - y0]
            self.update()
            return
        x, y = self.to_paper_point(event.position().x(), event.position().y())
        if self._drag is None:
            self.hover(x, y)

    def mouseReleaseEvent(self, event) -> None:
        if self._pan_from is not None:
            self._pan_from = None
            return
        if self._drag is not None:
            start, self._drag = self._drag, None
            x, y = self.to_paper_point(event.position().x(), event.position().y())
            if math.hypot(x - start[0], y - start[1]) > 2 * self.mm_per_pixel():
                self.drag(start, (x, y))

    def wheelEvent(self, event) -> None:
        if self.sheet is None:
            return
        step = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        # zoom about the cursor
        cx, cy = event.position().x() - self.width() / 2, event.position().y() - self.height() / 2
        self.pan = [cx - (cx - self.pan[0]) * step, cy - (cy - self.pan[1]) * step]
        self.zoom *= step
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
        elif event.key() == Qt.Key.Key_Escape:
            if self._ordinate:                  # Esc finishes an ordinate group and keeps the tool
                self._ordinate = ""
                self.message.emit(PROMPTS[self.tool])
                return
            self.set_tool("select")
        elif event.key() == Qt.Key.Key_F:
            self.reset_view()
        else:
            super().keyPressEvent(event)


class DrawingEditor(QWidget):
    """The sheet canvas with sheet tabs underneath."""

    message = Signal(str)
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvas = SheetCanvas()
        self.tabs = QTabBar()
        self.tabs.setShape(QTabBar.Shape.RoundedSouth)
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self._on_tab)
        self.add_button = QToolButton()
        self.add_button.setText("+")
        self.add_button.setToolTip("Add a sheet")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.canvas, 1)
        row = QHBoxLayout()
        row.setContentsMargins(4, 0, 4, 2)
        row.addWidget(self.tabs)
        row.addWidget(self.add_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.canvas.message.connect(self.message)
        self.canvas.changed.connect(self._on_changed)

    @property
    def session(self):
        return self.canvas.session

    def set_session(self, session) -> None:
        self.canvas.set_session(session)
        self.sync_tabs()

    def sync_tabs(self) -> None:
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        if self.session is not None:
            for s in self.session.drawing.sheets:
                self.tabs.addTab(s.name)
            self.tabs.setCurrentIndex(min(self.canvas.sheet_index, max(0, self.tabs.count() - 1)))
        self.tabs.blockSignals(False)
        self.canvas.update()

    def _on_tab(self, index: int) -> None:
        self.canvas.sheet_index = max(0, index)
        self.canvas.selected = self.canvas.selected_view = ""
        self.canvas.reset_view()

    def _on_changed(self) -> None:
        if self.session is not None and self.tabs.count() != len(self.session.drawing.sheets):
            self.sync_tabs()
        self.changed.emit()

    def show_sheet(self, index: int) -> None:
        self.tabs.setCurrentIndex(index)
        self.canvas.sheet_index = index
        self.canvas.update()
