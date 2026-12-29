# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Draws a sheet with QPainter in paper millimetres. The editor and the PDF export
use this same code, so the screen shows exactly what prints.

Line weights and text sizes follow the sheet's text height (thick visible edges,
thin dimensions and hidden lines). Text is drawn as outlines from a scaled font,
so it lands at the same size on any device.
"""
from __future__ import annotations

import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF

from forgecad.drafting.model import (SHEETS, VIEW_NAMES, default_tolerances, label, margin,
                                     scale_text, text_height, title_block_rect, to_paper)

INK = QColor("#111111")
DIM = QColor("#0b3a75")
DETACHED = QColor("#c62828")
SELECT = QColor("#1e88e5")
_FONT_EM = 100.0


_APP = None


def ensure_gui() -> None:
    """Fonts and PDF writing need a Qt GUI application; make a headless one when the
    drawing is used without the window (command line, tests)."""
    global _APP
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication
    if QGuiApplication.instance() is None:
        import sys
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _APP = QApplication(["forgecad"])           # the widget kind, so a window can follow


def _font() -> QFont:
    f = QFont("DejaVu Sans")
    f.setStyleHint(QFont.StyleHint.SansSerif)
    f.setPixelSize(int(_FONT_EM))
    return f


class Painter:
    """Paper-millimetre drawing helpers on a QPainter whose transform maps paper mm
    (y up) to the device."""

    def __init__(self, p: QPainter, th: float):
        ensure_gui()
        self.p, self.th = p, th
        self.font = _font()
        self.metrics = QFontMetricsF(self.font)

    def pen(self, colour, width, dash=None):
        pen = QPen(colour, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dash:
            pen.setDashPattern([d / max(width, 1e-6) for d in dash])
        self.p.setPen(pen)
        self.p.setBrush(Qt.BrushStyle.NoBrush)

    def line(self, a, b):
        self.p.drawLine(QPointF(*a), QPointF(*b))

    def text_size_w(self, text: str, h: float) -> float:
        return self.text_size(text, h)[0]

    def text_size(self, text: str, h: float) -> tuple[float, float]:
        k = h / (0.72 * _FONT_EM)
        return self.metrics.horizontalAdvance(text) * k, h

    def text(self, text: str, x: float, y: float, h: float, colour=INK, align="center", bold=False, box=False,
             angle: float = 0.0):
        """Text with cap height h; (x, y) is the anchor at the text's vertical middle
        (align: left, center, right); `angle` in degrees, counter-clockwise about the anchor."""
        if not text:
            return
        if angle:
            self.p.save()
            self.p.translate(x, y)
            self.p.rotate(angle)          # paper y is up, so positive is counter-clockwise
            self.text(text, 0.0, 0.0, h, colour, align, bold, box)
            self.p.restore()
            return
        k = h / (0.72 * _FONT_EM)
        f = QFont(self.font)
        f.setBold(bold)
        width = QFontMetricsF(f).horizontalAdvance(text) * k
        x0 = {"left": x, "center": x - width / 2, "right": x - width}[align]
        if box:
            self.p.setPen(Qt.PenStyle.NoPen)
            self.p.setBrush(QBrush(QColor("white")))
            self.p.drawRect(QRectF(x0 - 0.3 * h, y - 0.8 * h, width + 0.6 * h, 1.6 * h))
        path = QPainterPath()
        path.addText(0, 0, f, text)
        self.p.save()
        self.p.translate(x0, y - h / 2)
        self.p.scale(k, -k)                    # paper y is up; font y is down
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(QBrush(colour))
        self.p.drawPath(path)
        self.p.restore()

    def lines(self, rows: list[str], x: float, y: float, h: float, colour=INK, box=False) -> tuple:
        """Several centred lines, the first at the top; returns their box."""
        gap = 1.6 * h
        widths = [self.text_size(r, h)[0] for r in rows]
        w = max(widths, default=0.0)
        top = y + (len(rows) - 1) * gap / 2
        if box:
            self.p.setPen(Qt.PenStyle.NoPen)
            self.p.setBrush(QBrush(QColor("white")))
            self.p.drawRect(QRectF(x - w / 2 - 0.3 * h, top - (len(rows) - 1) * gap - 0.8 * h,
                                   w + 0.6 * h, (len(rows) - 1) * gap + 1.6 * h))
        for i, r in enumerate(rows):
            self.text(r, x, top - i * gap, h, colour)
        return (x - w / 2, top - (len(rows) - 1) * gap - 0.8 * h, x + w / 2, top + 0.8 * h)

    def arrow(self, tip, toward, colour, size):
        """Filled arrowhead at `tip`, pointing away from `toward`."""
        dx, dy = tip[0] - toward[0], tip[1] - toward[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        L, W = size, size * 0.33
        base = (tip[0] - ux * L, tip[1] - uy * L)
        pts = [tip, (base[0] - uy * W, base[1] + ux * W), (base[0] + uy * W, base[1] - ux * W)]
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(QBrush(colour))
        self.p.drawPolygon(QPolygonF([QPointF(*q) for q in pts]))

    def entity(self, e, view):
        kind = e[0]
        if kind == "line":
            self.line(to_paper(view, *e[1]), to_paper(view, *e[2]))
        elif kind == "poly":
            self.p.drawPolyline(QPolygonF([QPointF(*to_paper(view, *q)) for q in e[1]]))
        elif kind == "circle":
            c = to_paper(view, *e[1])
            r = e[2] * view.scale
            self.p.drawEllipse(QPointF(*c), r, r)
        elif kind == "arc":
            (cx, cy), r, a0, a1 = e[1], e[2], e[3], e[4]
            c = to_paper(view, cx, cy)
            rr = r * view.scale
            sweep = (a1 - a0) % 360.0 or 360.0
            # QPainter angles are counter-clockwise on a y-down device; our y is up, so mirror
            path = QPainterPath()
            steps = max(8, int(sweep / 4))
            for i in range(steps + 1):
                a = math.radians(a0 + sweep * i / steps)
                q = QPointF(c[0] + rr * math.cos(a), c[1] + rr * math.sin(a))
                path.moveTo(q) if i == 0 else path.lineTo(q)
            self.p.drawPath(path)


def paper_transform(p: QPainter, sheet, width_px: float, height_px: float, zoom: float = 1.0, pan=(0.0, 0.0)):
    """Map the sheet (mm, y up) onto a device area of width x height pixels."""
    W, H = SHEETS[sheet.size]
    k = min(width_px / W, height_px / H) * zoom
    p.translate(width_px / 2 + pan[0], height_px / 2 + pan[1])
    p.scale(k, -k)
    p.translate(-W / 2, -H / 2)
    return k


def render_sheet(p: QPainter, session, sheet, selected: str = "", snap=None, preview=None) -> None:
    """Draw one sheet; the painter's transform must already be paper mm (y up)."""
    d = session.drawing
    th = text_height(d, sheet)
    P = Painter(p, th)
    W, H = SHEETS[sheet.size]
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(QRectF(0, 0, W, H), QColor("white"))
    m = margin(sheet.size)
    P.pen(INK, 0.12 * th)
    p.drawRect(QRectF(m, m, W - 2 * m, H - 2 * m))
    _title_block(P, session, sheet)
    visible_w, thin_w = 0.11 * th, 0.055 * th
    for v in sheet.views:
        g = session.geoms.get(v.id)
        if g is None:
            continue
        p.save()
        if g.clip is not None:                       # a detail shows only its circle of the parent
            cx, cy = to_paper(v, g.clip[0], g.clip[1])
            clip = QPainterPath()
            clip.addEllipse(QPointF(cx, cy), g.clip[2] * v.scale, g.clip[2] * v.scale)
            p.setClipPath(clip)
        if g.hatch:
            _hatch(P, v, g.hatch, thin_w)
        if v.hidden:
            P.pen(INK, thin_w, dash=[1.6 * th / 2, 0.8 * th / 2])
            for e in g.hidden:
                P.entity(e, v)
        P.pen(INK, visible_w)
        for e in g.visible:
            P.entity(e, v)
        p.restore()
        if g.clip is not None:
            cx, cy = to_paper(v, g.clip[0], g.clip[1])
            P.pen(INK, thin_w)
            p.drawEllipse(QPointF(cx, cy), g.clip[2] * v.scale, g.clip[2] * v.scale)
        if v.orient != "iso":                 # centre marks on circles seen end on
            P.pen(DIM, thin_w)
            for cx, cy, r, full in g.circles:
                if full:
                    c = to_paper(v, cx, cy)
                    s = min(r * v.scale * 0.5, 1.2 * th)
                    P.line((c[0] - s, c[1]), (c[0] + s, c[1]))
                    P.line((c[0], c[1] - s), (c[0], c[1] + s))
        x0, y0, x1, _y1 = session.view_bounds_paper(v)
        name = {"auxiliary": f"VIEW {v.ref.get('letter', '')}",
                "section": f"SECTION {v.ref.get('letter', '')}-{v.ref.get('letter', '')}",
                "detail": f"DETAIL {v.ref.get('letter', '')}"}.get(v.kind, VIEW_NAMES.get(v.orient, ""))
        caption = v.label or f"{name}   SCALE {scale_text(v.scale)}"
        P.text(caption, (x0 + x1) / 2, y0 - 2.2 * th, 0.7 * th, INK, bold=False)
    _view_marks(P, session, sheet)
    for ann in sheet.annotations:
        colour = SELECT if ann["id"] == selected else (DETACHED if ann.get("detached") else DIM)
        try:
            _annotation(P, session, sheet, ann, colour)
        except Exception:                      # one bad annotation never stops the sheet
            continue
    if preview is not None:
        _annotation(P, session, sheet, preview, SELECT)
    if snap is not None:
        x, y, kind = snap
        P.pen(QColor("#e65100"), 0.08 * th)
        s = 0.8 * th
        if kind == "centre":
            p.drawEllipse(QPointF(x, y), s, s)
        elif kind == "mid":
            p.drawPolygon(QPolygonF([QPointF(x - s, y - s), QPointF(x + s, y - s), QPointF(x, y + s)]))
        else:
            p.drawRect(QRectF(x - s, y - s, 2 * s, 2 * s))


def _hatch(P: Painter, view, loops, width) -> None:
    """45° section lines inside the cut faces (holes in them left clear)."""
    p = P.p
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    xs, ys = [], []
    for loop in loops:
        pts = [to_paper(view, *q) for q in loop]
        xs += [q[0] for q in pts]
        ys += [q[1] for q in pts]
        path.addPolygon(QPolygonF([QPointF(*q) for q in pts + pts[:1]]))
    if not xs:
        return
    p.save()
    p.setClipPath(path, Qt.ClipOperation.IntersectClip)
    P.pen(INK, width)
    step = max(1.2, 0.55 * P.th)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span = (x1 - x0) + (y1 - y0)
    k = 0.0
    while k <= span:
        P.line((x0 - (y1 - y0) + k, y0), (x0 + k, y1))
        k += step
    p.restore()


def _view_marks(P: Painter, session, sheet) -> None:
    from forgecad.kernel.interface import DRAWING_VIEWS
    DRAWING_VIEWS_ = {k: (_unit3(t), x) for k, (t, x) in DRAWING_VIEWS.items()}
    """On a parent view: the cutting line of each section made from it (chain line,
    arrows the way it is seen, letters) and the circle of each detail."""
    here = {v.id: v for v in sheet.views}
    th = P.th
    for s in session.drawing.sheets:
        for v in s.views:
            parent = here.get(v.ref.get("parent"))
            if parent is None:
                continue
            letter = v.ref.get("letter", "")
            if v.kind == "detail":
                cx, cy = to_paper(parent, *v.ref["center"])
                r = v.ref["radius"] * parent.scale
                P.pen(INK, 0.08 * th, dash=[1.6 * th, 0.4 * th, 0.3 * th, 0.4 * th])
                P.p.drawEllipse(QPointF(cx, cy), r, r)
                P.text(letter, cx + r * 0.75 + 0.8 * th, cy + r * 0.75 + 0.8 * th, 1.0 * th, bold=True)
            elif v.kind == "auxiliary":
                (x1, y1), (x2, y2) = (to_paper(parent, *q) for q in v.ref["edge"])
                m = ((x1 + x2) / 2, (y1 + y2) / 2)
                t, xd = DRAWING_VIEWS_[parent.orient]
                tv = v.ref["toward"]
                yd = [t[1] * xd[2] - t[2] * xd[1], t[2] * xd[0] - t[0] * xd[2], t[0] * xd[1] - t[1] * xd[0]]
                sx = sum(tv[i] * xd[i] for i in range(3))
                sy = sum(tv[i] * yd[i] for i in range(3))
                start = (m[0] + sx * 5.0 * th, m[1] + sy * 5.0 * th)       # the arrow looks at the face
                tip = (m[0] + sx * 1.5 * th, m[1] + sy * 1.5 * th)
                P.pen(INK, 0.12 * th)
                P.line(start, tip)
                P.arrow(tip, start, INK, 1.2 * th)
                P.text(letter, start[0] + sx * 1.6 * th, start[1] + sy * 1.6 * th, 1.0 * th, bold=True)
            elif v.kind == "section" and v.ref.get("path"):
                pts = [to_paper(parent, *q) for q in v.ref["path"]]
                P.pen(INK, 0.12 * th, dash=[3.0 * th, 0.5 * th, 0.6 * th, 0.5 * th])
                for a, b in zip(pts, pts[1:]):
                    P.line(a, b)
                toward, _xdir, _o = session.section_plane(v.ref)
                t, xd = DRAWING_VIEWS_[parent.orient]
                yd = [t[1] * xd[2] - t[2] * xd[1], t[2] * xd[0] - t[0] * xd[2], t[0] * xd[1] - t[1] * xd[0]]
                sx = -sum(toward[i] * xd[i] for i in range(3))
                sy = -sum(toward[i] * yd[i] for i in range(3))
                for end in (pts[0], pts[-1]):
                    tip = (end[0] + sx * 3.0 * th, end[1] + sy * 3.0 * th)
                    P.pen(INK, 0.12 * th)
                    P.line(end, tip)
                    P.arrow(tip, end, INK, 1.2 * th)
                    P.text(letter, tip[0] + sx * 1.6 * th, tip[1] + sy * 1.6 * th, 1.0 * th, bold=True)
            elif v.kind == "section":
                a, b = to_paper(parent, *v.ref["p1"]), to_paper(parent, *v.ref["p2"])
                dx, dy = b[0] - a[0], b[1] - a[1]
                L = math.hypot(dx, dy) or 1.0
                ux, uy = dx / L, dy / L
                ext = 2.0 * th
                a2, b2 = (a[0] - ux * ext, a[1] - uy * ext), (b[0] + ux * ext, b[1] + uy * ext)
                P.pen(INK, 0.12 * th, dash=[3.0 * th, 0.5 * th, 0.6 * th, 0.5 * th])
                P.line(a2, b2)
                toward, _xdir, _o = session.section_plane(v.ref)
                from forgecad.kernel.interface import DRAWING_VIEWS
                t, xd = DRAWING_VIEWS[parent.orient]
                tn = math.sqrt(sum(c * c for c in t))
                t = [c / tn for c in t]
                yd = [t[1] * xd[2] - t[2] * xd[1], t[2] * xd[0] - t[0] * xd[2], t[0] * xd[1] - t[1] * xd[0]]
                sx = -sum(toward[i] * xd[i] for i in range(3))      # arrows: the way it is seen
                sy = -sum(toward[i] * yd[i] for i in range(3))
                n = math.hypot(sx, sy) or 1.0
                sx, sy = sx / n, sy / n
                for end in (a2, b2):
                    tip = (end[0] + sx * 3.0 * th, end[1] + sy * 3.0 * th)
                    P.pen(INK, 0.12 * th)
                    P.line(end, tip)
                    P.arrow(tip, end, INK, 1.2 * th)
                    P.text(letter, tip[0] + sx * 1.6 * th, tip[1] + sy * 1.6 * th, 1.0 * th, bold=True)


def _unit3(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v]


def _view_of(session, sheet, ann):
    for v in sheet.views:
        if v.id == ann.get("view"):
            return v
    return None


def _annotation(P: Painter, session, sheet, ann: dict, colour) -> None:
    d = session.drawing
    th = P.th
    h = 0.75 * th
    thin = 0.055 * th
    arrow = 0.9 * th
    t = ann["type"]
    view = _view_of(session, sheet, ann)
    rows = label(d, ann)
    if t == "linear" and view is not None:
        a, b = to_paper(view, *ann["p1"]), to_paper(view, *ann["p2"])
        at = to_paper(view, *ann["at"])
        o = ann["orient"]
        if o == "horizontal":
            d1, d2 = (a[0], at[1]), (b[0], at[1])
        elif o == "vertical":
            d1, d2 = (at[0], a[1]), (at[0], b[1])
        else:
            ux, uy = b[0] - a[0], b[1] - a[1]
            n = math.hypot(ux, uy)
            nx, ny = -uy / n, ux / n
            off = (at[0] - a[0]) * nx + (at[1] - a[1]) * ny
            d1, d2 = (a[0] + nx * off, a[1] + ny * off), (b[0] + nx * off, b[1] + ny * off)
        P.pen(colour, thin)
        gap, over = 0.4 * th, 0.6 * th
        for src, dst in ((a, d1), (b, d2)):          # extension lines: small gap, run a little past
            vx, vy = dst[0] - src[0], dst[1] - src[1]
            n = math.hypot(vx, vy)
            if n > gap:
                ux, uy = vx / n, vy / n
                P.line((src[0] + ux * gap, src[1] + uy * gap), (dst[0] + ux * over, dst[1] + uy * over))
        # dimension line with the text in a gap; arrows point out to the extension lines
        tw, _ = P.text_size(rows[0], h)
        ux, uy = d2[0] - d1[0], d2[1] - d1[1]
        n = math.hypot(ux, uy) or 1.0
        ux, uy = ux / n, uy / n
        proj = (at[0] - d1[0]) * ux + (at[1] - d1[1]) * uy
        centre = (d1[0] + ux * proj, d1[1] + uy * proj)
        half = tw / 2 + 0.5 * h
        lo, hi = min(0.0, proj - half), max(n, proj + half)
        segs = [(lo, proj - half), (proj + half, hi)]
        for s0, s1 in segs:
            if s1 > s0:
                P.line((d1[0] + ux * s0, d1[1] + uy * s0), (d1[0] + ux * s1, d1[1] + uy * s1))
        inside = n > 2.6 * arrow
        P.arrow(d1, (d1[0] + ux, d1[1] + uy) if inside else (d1[0] - ux, d1[1] - uy), colour, arrow)
        P.arrow(d2, (d2[0] - ux, d2[1] - uy) if inside else (d2[0] + ux, d2[1] + uy), colour, arrow)
        P.lines(rows, centre[0], centre[1], h, colour)
        return
    if t in ("radius", "diameter", "hole") and view is not None:
        c = to_paper(view, *ann["center"])
        r = ann["r"] * view.scale
        at = to_paper(view, *ann["at"])
        vx, vy = at[0] - c[0], at[1] - c[1]
        n = math.hypot(vx, vy) or 1.0
        edge = (c[0] + vx / n * r, c[1] + vy / n * r)
        box = P.lines(rows, at[0], at[1], h, colour, box=False)
        start = _box_anchor(box, edge)
        P.pen(colour, thin)
        bend = _shoulder(start, box, edge, th)      # a short level shoulder off the text, then the leader
        P.line(start, bend)
        P.line(bend, edge)
        P.arrow(edge, bend, colour, arrow)
        return
    if t == "angle" and view is not None:
        from forgecad.drafting.model import angle_parts
        vtx, u1, u2, deg = angle_parts(ann)
        c = to_paper(view, *vtx)
        at = to_paper(view, *ann["at"])
        r = math.hypot(at[0] - c[0], at[1] - c[1])
        a1, a2 = math.atan2(u1[1], u1[0]), math.atan2(u2[1], u2[0])
        sweep = (a2 - a1) % (2 * math.pi)
        if sweep > math.pi:                          # draw the short way between the two directions
            a1, a2, sweep = a2, a1, 2 * math.pi - sweep
        P.pen(colour, thin)
        path = QPainterPath()
        steps = max(8, int(math.degrees(sweep) / 3))
        for i in range(steps + 1):
            a = a1 + sweep * i / steps
            q = QPointF(c[0] + r * math.cos(a), c[1] + r * math.sin(a))
            path.moveTo(q) if i == 0 else path.lineTo(q)
        P.p.drawPath(path)
        for a, s in ((a1, 1), (a2, -1)):
            end = (c[0] + r * math.cos(a), c[1] + r * math.sin(a))
            back = (c[0] + r * math.cos(a + s * 0.2), c[1] + r * math.sin(a + s * 0.2))
            P.arrow(end, back, colour, arrow)
        # extension along each line out to the arc
        for (q1, q2) in (ann["l1"], ann["l2"]):
            ends = [to_paper(view, *q1), to_paper(view, *q2)]
            far = max(ends, key=lambda e: math.hypot(e[0] - c[0], e[1] - c[1]))
            if math.hypot(far[0] - c[0], far[1] - c[1]) < r:
                ux, uy = far[0] - c[0], far[1] - c[1]
                n = math.hypot(ux, uy) or 1.0
                P.pen(colour, thin)
                P.line(far, (c[0] + ux / n * (r + 0.6 * th), c[1] + uy / n * (r + 0.6 * th)))
        P.text(rows[0], at[0], at[1], h, colour, box=True)
        return
    if t == "parts_list":
        _parts_list(P, session, sheet, ann, colour)
        return
    from forgecad.drafting.symbols import SYMBOL_TYPES, primitives
    if t in SYMBOL_TYPES:
        _draw_primitives(P, primitives(session, sheet, ann, th, P.text_size_w), colour, thin)
        return
    if t in ("note", "balloon"):
        at = ann["sheet_at"]
        if t == "balloon":
            rr = 1.1 * th
            P.pen(colour, thin * 1.5)
            P.p.drawEllipse(QPointF(*at), rr, rr)
            P.text(rows[0], at[0], at[1], h, colour)
            box = (at[0] - rr, at[1] - rr, at[0] + rr, at[1] + rr)
        else:
            box = P.lines(rows, at[0], at[1], h, colour)
        target = None
        if ann.get("leader_view_point") is not None and view is not None:
            target = to_paper(view, *ann["leader_view_point"])
        elif ann.get("leader_paper") is not None:
            target = tuple(ann["leader_paper"])
        if target is not None:
            if t == "balloon":
                vx, vy = target[0] - at[0], target[1] - at[1]
                n = math.hypot(vx, vy) or 1.0
                start = (at[0] + vx / n * 1.1 * th, at[1] + vy / n * 1.1 * th)
            else:
                start = _box_anchor(box, target)
            P.pen(colour, thin)
            bend = start if t == "balloon" else _shoulder(start, box, target, th)
            P.line(start, bend)
            P.line(bend, target)
            start = bend
            if t == "balloon":
                P.p.setBrush(QBrush(colour))
                P.p.drawEllipse(QPointF(*target), 0.25 * th, 0.25 * th)
            else:
                P.arrow(target, start, colour, arrow)


def _draw_primitives(P: Painter, prims: list, colour, thin: float) -> None:
    for prim in prims:
        kind = prim[0]
        if kind == "line":
            P.pen(colour, thin, dash=[6 * thin * 8, 1.5 * thin * 8, 1.5 * thin * 8, 1.5 * thin * 8]
                  if prim[3] == "center" else None)
            P.line(prim[1], prim[2])
        elif kind == "poly":
            P.pen(colour, thin)
            if prim[3]:
                P.p.setBrush(QBrush(colour))
            poly = QPolygonF([QPointF(*q) for q in prim[1]])
            P.p.drawPolygon(poly) if prim[2] else P.p.drawPolyline(poly)
        elif kind == "circle":
            P.pen(colour, thin)
            if prim[3]:
                P.p.setBrush(QBrush(colour))
            P.p.drawEllipse(QPointF(*prim[1]), prim[2], prim[2])
        elif kind == "arc":
            (cx, cy), r, a0, a1 = prim[1], prim[2], prim[3], prim[4]
            P.pen(colour, thin)
            path = QPainterPath()
            steps = max(8, int((a1 - a0) / 4))
            for i in range(steps + 1):
                a = math.radians(a0 + (a1 - a0) * i / steps)
                q = QPointF(cx + r * math.cos(a), cy + r * math.sin(a))
                path.moveTo(q) if i == 0 else path.lineTo(q)
            P.p.drawPath(path)
        elif kind == "text":
            _k, text, x, y, h, align, angle = prim
            P.text(text, x, y, h, colour, align=align, angle=angle)


def parts_list_cells(session, sheet, ann):
    """[(x0, y0, x1, y1, text, bold)] of the parts list: headings at the bottom, item 1 just
    above them, numbered upward (drafting practice for a list above the title block)."""
    from forgecad.drafting.model import text_height, title_block_rect
    th = text_height(session.drawing, sheet)
    _x, _y, w, _h = title_block_rect(session.drawing, sheet)
    x, y = ann["sheet_at"]
    rh = 1.6 * th
    cols = [0.0, 0.10, 0.62, 0.72, 1.0]
    rows = [("ITEM", "PART", "QTY", "MATERIAL", True)] + \
        [(str(r["item"]), r["part"], str(r["qty"]), r["material"], False) for r in session.bill_of_materials()]
    cells = []
    for k, row in enumerate(rows):
        for c in range(4):
            cells.append((x + cols[c] * w, y + k * rh, x + cols[c + 1] * w, y + (k + 1) * rh, row[c], row[4]))
    return cells


def _parts_list(P: Painter, session, sheet, ann, colour) -> None:
    th = P.th
    P.pen(INK if colour == DIM else colour, 0.08 * th)
    for x0, y0, x1, y1, text, bold in parts_list_cells(session, sheet, ann):
        P.p.drawRect(QRectF(x0, y0, x1 - x0, y1 - y0))
        P.text(text, (x0 + x1) / 2, (y0 + y1) / 2, 0.55 * th, INK, bold=bold)


def _shoulder(start, box, target, th):
    """The end of the level shoulder: leaders leaving the side of the text run level for
    a moment before turning toward what they point at."""
    x0, _y0, x1, _y1 = box
    if start[0] <= x0 + 1e-6 and target[0] < start[0]:
        return (start[0] - 1.2 * th, start[1])
    if start[0] >= x1 - 1e-6 and target[0] > start[0]:
        return (start[0] + 1.2 * th, start[1])
    return start


def _box_anchor(box, toward):
    """Where a leader leaves a text box: the middle of the side facing `toward`."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if toward[0] < x0:
        return (x0 - 0.3, cy)
    if toward[0] > x1:
        return (x1 + 0.3, cy)
    return (cx, y0 - 0.3) if toward[1] < cy else (cx, y1 + 0.3)


def _title_block(P: Painter, session, sheet) -> None:
    d = session.drawing
    t = d.title
    th = P.th
    x, y, w, h = title_block_rect(d, sheet)
    p = P.p
    P.pen(INK, 0.1 * th)
    p.drawRect(QRectF(x, y, w, h))
    small, value = 0.5 * th, 0.75 * th
    left_w = w * 0.42
    # left: tolerances (top) and sign-off rows (bottom)
    p.drawLine(QPointF(x + left_w, y), QPointF(x + left_w, y + h))
    rows_y = y + h * 0.5
    p.drawLine(QPointF(x, rows_y), QPointF(x + left_w, rows_y))
    tol = ["UNLESS OTHERWISE SPECIFIED"] + ([t.tolerances] if t.tolerances else default_tolerances(d))
    for i, line in enumerate(tol):
        P.text(line, x + left_w / 2, y + h - (i + 0.9) * 1.7 * small, small)
    names = (("DRAWN", t.drawn_by, t.drawn_date), ("CHECKED", t.checked_by, ""), ("ENG APPR", t.eng_approval, ""),
             ("MGR APPR", t.mgr_approval, ""))
    rh = (rows_y - y) / 4
    c1, c2 = x + left_w * 0.30, x + left_w * 0.72
    p.drawLine(QPointF(c1, y), QPointF(c1, rows_y))
    p.drawLine(QPointF(c2, y), QPointF(c2, rows_y))
    for i, (head, name, date) in enumerate(names):
        yy = rows_y - (i + 1) * rh
        if i:
            p.drawLine(QPointF(x, yy + rh), QPointF(x + left_w, yy + rh))
        P.text(head, x + 0.6 * th, yy + rh / 2, small, align="left")
        P.text(name, (c1 + c2) / 2, yy + rh / 2, small * 1.2)
        P.text(date, (c2 + x + left_w) / 2, yy + rh / 2, small * 1.2)
    # right: company, title, size / number / rev, scale / weight / sheet
    rx, rw = x + left_w, w - left_w
    bands = [y + h * 0.78, y + h * 0.36, y + h * 0.16]
    for b in bands:
        p.drawLine(QPointF(rx, b), QPointF(x + w, b))
    P.text(t.company or "", rx + rw / 2, (bands[0] + y + h) / 2, value, bold=True)
    P.text("TITLE", rx + 0.5 * th, bands[0] - 0.9 * small, small, align="left")
    P.text(t.title or "", rx + rw / 2, (bands[0] + bands[1]) / 2 - 0.3 * th, 1.4 * th, bold=True)
    s1, s2 = rx + rw * 0.14, rx + rw * 0.80
    p.drawLine(QPointF(s1, bands[2]), QPointF(s1, bands[1]))
    p.drawLine(QPointF(s2, bands[2]), QPointF(s2, bands[1]))
    for label_, val, cx0, cx1 in (("SIZE", sheet.size, rx, s1), ("DWG NO", t.drawing_number, s1, s2),
                                  ("REV", t.revision, s2, x + w)):
        P.text(label_, cx0 + 0.4 * th, bands[1] - 0.9 * small, small, align="left")
        P.text(val, (cx0 + cx1) / 2, (bands[1] + bands[2]) / 2 - 0.3 * th, value, bold=True)
    scales = sorted({v.scale for v in sheet.views}, reverse=True)
    scale = scale_text(scales[0]) if len(scales) == 1 else ("AS NOTED" if scales else "")
    number = d.sheets.index(sheet) + 1 if sheet in d.sheets else 1
    file_name = os.path.basename(d.path) if d.path else ""
    q1, q2 = rx + rw * 0.33, rx + rw * 0.64
    P.text(f"SCALE: {scale}", rx + 0.4 * th, (y + bands[2]) / 2, small * 1.1, align="left")
    P.text(f"WEIGHT: {session.weight_text()}", q1, (y + bands[2]) / 2, small * 1.1, align="left")
    P.text(f"SHEET {number} OF {len(d.sheets)}", q2 + rw * 0.06, (y + bands[2]) / 2, small * 1.1, align="left")
    if file_name:
        P.text(f"FILE NAME: {file_name}", rx + 0.4 * th, y + h + 0.9 * small, small, align="left")
    if t.material or t.finish:
        P.text(f"MATERIAL: {t.material}    FINISH: {t.finish}".strip(), x + 0.4 * th, y + h + 0.9 * small,
               small, align="left")
    _revisions(P, session, sheet)


def _revisions(P: Painter, session, sheet) -> None:
    d = session.drawing
    th = P.th
    W, H = SHEETS[sheet.size]
    m = margin(sheet.size)
    x, _y, w, _h = title_block_rect(d, sheet)
    rows = d.title.revisions
    rh = 1.6 * th
    top = H - m
    n = len(rows) + 2
    p = P.p
    P.pen(INK, 0.08 * th)
    p.drawRect(QRectF(x, top - n * rh, w, n * rh))
    cols = [x, x + w * 0.10, x + w * 0.62, x + w * 0.82, x + w]
    P.text("REVISION HISTORY", x + w / 2, top - rh / 2, 0.55 * th, bold=True)
    p.drawLine(QPointF(x, top - rh), QPointF(x + w, top - rh))
    for i, head in enumerate(("REV", "DESCRIPTION", "DATE", "APPROVED")):
        P.text(head, (cols[i] + cols[i + 1]) / 2, top - 1.5 * rh, 0.5 * th)
    for c in cols[1:-1]:
        p.drawLine(QPointF(c, top - n * rh), QPointF(c, top - rh))
    for r, row in enumerate(rows):
        yy = top - (r + 2) * rh
        p.drawLine(QPointF(x, yy), QPointF(x + w, yy))
        for i in range(4):
            P.text(str(row[i]) if i < len(row) else "", (cols[i] + cols[i + 1]) / 2, yy - rh / 2, 0.55 * th)
