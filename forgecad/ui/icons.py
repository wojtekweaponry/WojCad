# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""ForgeCAD's own command icons, drawn in code (no image files, nothing copied).

Each icon is drawn on a 64 x 64 canvas from a few shapes: an isometric block,
an upright cylinder, sketch strokes, arrows and small badges (plus, minus,
tick). Colours carry meaning across the set: blue-grey solids, orange sketch
geometry, green for adding material, red for removing it, violet for
relationships and references.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

SOLID_TOP = QColor("#c9d6e3")
SOLID_LEFT = QColor("#8fa6bd")
SOLID_RIGHT = QColor("#6f88a3")
OUTLINE = QColor("#2b3a4a")
SKETCH = QColor("#e07b1a")
ADD = QColor("#2e9d4f")
CUT = QColor("#d23c3c")
RELATE = QColor("#7a4fc4")
REF = QColor("#3d7fd6")
DARK = QColor("#33404d")


def _pen(colour, width=3.0, dash=False):
    pen = QPen(colour, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if dash:
        pen.setStyle(Qt.PenStyle.DashLine)
    return pen


def _poly(p, pts, fill, outline=OUTLINE, width=2.0):
    p.setPen(_pen(outline, width) if outline is not None else Qt.PenStyle.NoPen)
    p.setBrush(QBrush(fill) if fill is not None else Qt.BrushStyle.NoBrush)
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))


def block(p, x, y, w, h, d, top=SOLID_TOP, left=SOLID_LEFT, right=SOLID_RIGHT):
    """Isometric block; (x, y) is the front-bottom corner, w goes right-up, d left-up."""
    cw, sw = w * math.cos(math.radians(30)), w * 0.5
    cd, sd = d * math.cos(math.radians(30)), d * 0.5
    a = (x, y)
    b = (x + cw, y - sw)
    c = (x - cd, y - sd)
    _poly(p, [(a[0], a[1] - h), (b[0], b[1] - h), (b[0] - cd, b[1] - sd - h), (c[0], c[1] - h)], top)
    _poly(p, [c, a, (a[0], a[1] - h), (c[0], c[1] - h)], left)
    _poly(p, [a, b, (b[0], b[1] - h), (a[0], a[1] - h)], right)


def cylinder(p, cx, cy, rx, h, fill=SOLID_LEFT, top=SOLID_TOP, hole=False):
    """Upright cylinder; (cx, cy) is the centre of the bottom ellipse."""
    ry = rx * 0.45
    grad = QLinearGradient(cx - rx, 0, cx + rx, 0)
    grad.setColorAt(0, fill.lighter(125))
    grad.setColorAt(1, fill.darker(125))
    path = QPainterPath()
    path.moveTo(cx - rx, cy - h)
    path.lineTo(cx - rx, cy)
    path.arcTo(QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry), 180, 180)
    path.lineTo(cx + rx, cy - h)
    path.closeSubpath()
    p.setPen(_pen(OUTLINE, 2))
    p.setBrush(QBrush(grad))
    p.drawPath(path)
    p.setBrush(QBrush(DARK if hole else top))
    p.drawEllipse(QRectF(cx - rx, cy - h - ry, 2 * rx, 2 * ry))


def arrow(p, x1, y1, x2, y2, colour=DARK, width=3.0, head=7.0):
    p.setPen(_pen(colour, width))
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    ang = math.atan2(y2 - y1, x2 - x1)
    tip = [(x2, y2), (x2 - head * math.cos(ang - 0.45), y2 - head * math.sin(ang - 0.45)),
           (x2 - head * math.cos(ang + 0.45), y2 - head * math.sin(ang + 0.45))]
    _poly(p, tip, colour, colour, 1)


def badge(p, kind, x=48, y=48, r=11):
    colour = {"plus": ADD, "minus": CUT, "tick": ADD, "cross": CUT, "eq": RELATE, "dot": REF}[kind]
    p.setPen(_pen(QColor("white"), 2))
    p.setBrush(QBrush(colour))
    p.drawEllipse(QPointF(x, y), r, r)
    p.setPen(_pen(QColor("white"), 3))
    if kind in ("plus", "minus", "eq"):
        p.drawLine(QPointF(x - 6, y - (2 if kind == "eq" else 0)), QPointF(x + 6, y - (2 if kind == "eq" else 0)))
    if kind == "plus":
        p.drawLine(QPointF(x, y - 6), QPointF(x, y + 6))
    if kind == "eq":
        p.drawLine(QPointF(x - 6, y + 3), QPointF(x + 6, y + 3))
    if kind == "tick":
        p.drawPolyline(QPolygonF([QPointF(x - 6, y), QPointF(x - 1, y + 5), QPointF(x + 6, y - 5)]))
    if kind == "cross":
        p.drawLine(QPointF(x - 5, y - 5), QPointF(x + 5, y + 5))
        p.drawLine(QPointF(x + 5, y - 5), QPointF(x - 5, y + 5))


def sketch_rect(p, x, y, w, h, colour=SKETCH):
    p.setPen(_pen(colour, 3))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(x, y, w, h))
    p.setBrush(QBrush(colour))
    for px, py in ((x, y), (x + w, y), (x, y + h), (x + w, y + h)):
        p.drawEllipse(QPointF(px, py), 2.5, 2.5)


def plane(p, colour=REF, x=8, y=40, w=46, d=26, alpha=70):
    fill = QColor(colour)
    fill.setAlpha(alpha)
    _poly(p, [(x, y), (x + w * 0.62, y - w * 0.36 + 18), (x + w * 0.62 + d * 0.62, y - w * 0.36 + 18 - d * 0.5),
              (x + d * 0.62, y - d * 0.5)], fill, colour, 2.5)


def doc(p, fold=True):
    _poly(p, [(14, 6), (40, 6), (52, 18), (52, 58), (14, 58)], QColor("white"), OUTLINE, 2.5)
    if fold:
        _poly(p, [(40, 6), (40, 18), (52, 18)], QColor("#dfe6ee"), OUTLINE, 2)


def text(p, s, x=32, y=34, size=18, colour=DARK, bold=True):
    f = p.font()
    f.setPixelSize(size)
    f.setBold(bold)
    p.setFont(f)
    p.setPen(colour)
    p.drawText(QRectF(x - 30, y - size, 60, size * 1.6), Qt.AlignmentFlag.AlignCenter, s)


# ---- the icons ---------------------------------------------------------------------------
def _new(p): doc(p); badge(p, "plus", 46, 46, 10)                                           # noqa: E704
def _open(p):                                                                                  # noqa: E302
    _poly(p, [(6, 20), (24, 20), (28, 26), (56, 26), (56, 54), (6, 54)], QColor("#f2c45a"), OUTLINE, 2.5)
    _poly(p, [(10, 32), (60, 32), (54, 54), (6, 54)], QColor("#f7d47c"), OUTLINE, 2.5)
def _save(p):                                                                                  # noqa: E302
    _poly(p, [(8, 8), (48, 8), (56, 16), (56, 56), (8, 56)], QColor("#4d6f93"), OUTLINE, 2.5)
    _poly(p, [(18, 8), (44, 8), (44, 24), (18, 24)], QColor("#dfe6ee"), OUTLINE, 2)
    _poly(p, [(16, 36), (48, 36), (48, 56), (16, 56)], QColor("white"), OUTLINE, 2)
def _undo(p):                                                                                  # noqa: E302
    p.setPen(_pen(DARK, 4)); p.setBrush(Qt.BrushStyle.NoBrush)                                 # noqa: E702
    p.drawArc(QRectF(14, 16, 38, 34), 90 * 16, -230 * 16); arrow(p, 34, 16, 18, 22, DARK, 4, 9)  # noqa: E702
def _redo(p):                                                                                  # noqa: E302
    p.translate(64, 0); p.scale(-1, 1); _undo(p)                                               # noqa: E702
def _sketch(p):                                                                                # noqa: E302
    plane(p, REF, 4, 46, 50, 30, 40); sketch_rect(p, 18, 24, 22, 16)
    p.setPen(_pen(SKETCH, 3)); p.drawLine(QPointF(44, 10), QPointF(56, 22))                     # noqa: E702
def _sketch_face(p): block(p, 30, 58, 22, 22, 22); sketch_rect(p, 20, 20, 16, 9)             # noqa: E704
def _finish(p): sketch_rect(p, 10, 14, 30, 22); badge(p, "tick", 46, 46)                      # noqa: E704
def _extrude(p): block(p, 30, 58, 22, 20, 22); arrow(p, 30, 30, 30, 6, ADD, 3.5)              # noqa: E704
def _cut(p):                                                                                   # noqa: E302
    block(p, 30, 58, 24, 26, 24)
    _poly(p, [(22, 30), (36, 22), (46, 28), (32, 36)], DARK, OUTLINE, 1.5); arrow(p, 34, 8, 34, 24, CUT, 3.5)  # noqa: E702
def _revolve(p):                                                                               # noqa: E302
    cylinder(p, 32, 52, 20, 30)
    p.setPen(_pen(DARK, 2, True)); p.drawLine(QPointF(32, 4), QPointF(32, 60))                  # noqa: E702
    p.setPen(_pen(ADD, 3)); p.setBrush(Qt.BrushStyle.NoBrush)                                  # noqa: E702
    p.drawArc(QRectF(8, 2, 48, 16), 200 * 16, 140 * 16)
def _revolve_cut(p): _revolve(p); badge(p, "minus")                                          # noqa: E704
def _hole(p): block(p, 30, 58, 24, 18, 24); cylinder(p, 30, 38, 8, 2, DARK, hole=True)       # noqa: E704
def _fillet(p):                                                                                # noqa: E302
    path = QPainterPath(QPointF(8, 56)); path.lineTo(8, 8); path.lineTo(28, 8)                 # noqa: E702
    path.quadTo(56, 8, 56, 36); path.lineTo(56, 56); path.closeSubpath()                       # noqa: E702
    p.setPen(_pen(OUTLINE, 2.5)); p.setBrush(QBrush(SOLID_LEFT)); p.drawPath(path)             # noqa: E702
    p.setPen(_pen(SKETCH, 4)); p.setBrush(Qt.BrushStyle.NoBrush)                               # noqa: E702
    p2 = QPainterPath(QPointF(28, 8)); p2.quadTo(56, 8, 56, 36); p.drawPath(p2)                 # noqa: E702
def _chamfer(p):                                                                               # noqa: E302
    _poly(p, [(8, 56), (8, 8), (34, 8), (56, 30), (56, 56)], SOLID_LEFT, OUTLINE, 2.5)
    p.setPen(_pen(SKETCH, 4)); p.drawLine(QPointF(34, 8), QPointF(56, 30))                      # noqa: E702
def _shell(p):                                                                                 # noqa: E302
    block(p, 30, 58, 24, 24, 24)
    _poly(p, [(30, 30), (44, 22), (30, 15), (16, 22)], QColor("#e9eef3"), OUTLINE, 1.5)
def _measure(p):                                                                               # noqa: E302
    _poly(p, [(6, 40), (50, 10), (58, 22), (14, 52)], QColor("#f2c45a"), OUTLINE, 2.5)
    p.setPen(_pen(OUTLINE, 2))
    for i in range(6):
        x, y = 14 + i * 7, 36 - i * 4.7
        p.drawLine(QPointF(x, y), QPointF(x + 3, y + 4.5))
def _fit(p):                                                                                   # noqa: E302
    block(p, 32, 46, 14, 14, 14)
    p.setPen(_pen(DARK, 3))
    for (x, y, dx, dy) in ((6, 6, 1, 1), (58, 6, -1, 1), (6, 58, 1, -1), (58, 58, -1, -1)):
        p.drawLine(QPointF(x, y), QPointF(x + 10 * dx, y)); p.drawLine(QPointF(x, y), QPointF(x, y + 10 * dy))  # noqa: E702
def _line(p):                                                                                  # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.drawLine(QPointF(10, 52), QPointF(54, 12))                     # noqa: E702
    p.setBrush(QBrush(SKETCH)); p.drawEllipse(QPointF(10, 52), 4, 4); p.drawEllipse(QPointF(54, 12), 4, 4)  # noqa: E702
def _rect(p): sketch_rect(p, 10, 16, 44, 32)                                                  # noqa: E704
def _circle(p):                                                                                # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(QPointF(32, 32), 22, 22)  # noqa: E702
    p.setBrush(QBrush(SKETCH)); p.drawEllipse(QPointF(32, 32), 3, 3)                           # noqa: E702
def _arc(p):                                                                                   # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.setBrush(Qt.BrushStyle.NoBrush)                               # noqa: E702
    p.drawArc(QRectF(10, 14, 44, 44), 20 * 16, 140 * 16)
    p.setBrush(QBrush(SKETCH)); p.drawEllipse(QPointF(32, 36), 3, 3)                           # noqa: E702
def _arc3(p): _arc(p); text(p, "3", 32, 50, 16, SKETCH)                                        # noqa: E704
def _tangent_arc(p):                                                                           # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.setBrush(Qt.BrushStyle.NoBrush)                               # noqa: E702
    p.drawLine(QPointF(6, 50), QPointF(30, 50)); p.drawArc(QRectF(18, 14, 36, 36), 270 * 16, 180 * 16)  # noqa: E702
def _polygon(p):                                                                               # noqa: E302
    pts = [(32 + 24 * math.cos(math.radians(90 + 60 * i)), 32 - 24 * math.sin(math.radians(90 + 60 * i))) for i in range(6)]
    p.setPen(_pen(SKETCH, 4)); p.setBrush(Qt.BrushStyle.NoBrush)                               # noqa: E702
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
def _slot(p):                                                                                  # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRoundedRect(QRectF(6, 20, 52, 24), 12, 12)  # noqa: E702
def _trim(p):                                                                                  # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.drawLine(QPointF(8, 32), QPointF(30, 32)); p.drawLine(QPointF(32, 8), QPointF(32, 56))  # noqa: E702
    p.setPen(_pen(SKETCH, 3, True)); p.drawLine(QPointF(34, 32), QPointF(58, 32)); badge(p, "cross", 46, 46, 9)  # noqa: E702
def _extend(p):                                                                                # noqa: E302
    p.setPen(_pen(SKETCH, 4)); p.drawLine(QPointF(8, 32), QPointF(26, 32)); p.drawLine(QPointF(50, 8), QPointF(50, 56))  # noqa: E702
    arrow(p, 28, 32, 46, 32, ADD, 3)
def _offset(p):                                                                                # noqa: E302
    sketch_rect(p, 18, 22, 28, 20); p.setPen(_pen(SKETCH, 2.5, True)); p.setBrush(Qt.BrushStyle.NoBrush)  # noqa: E702
    p.drawRoundedRect(QRectF(8, 12, 48, 40), 8, 8)
def _mirror(p):                                                                                # noqa: E302
    p.setPen(_pen(DARK, 2, True)); p.drawLine(QPointF(32, 4), QPointF(32, 60))                  # noqa: E702
    _poly(p, [(26, 14), (8, 46), (26, 46)], SKETCH, SKETCH, 2); _poly(p, [(38, 14), (56, 46), (38, 46)], None, SKETCH, 3)  # noqa: E702
def _construction(p):                                                                          # noqa: E302
    p.setPen(_pen(REF, 4, True)); p.drawLine(QPointF(8, 52), QPointF(56, 12))                   # noqa: E702
def _project(p):                                                                               # noqa: E302
    block(p, 30, 34, 18, 12, 18); plane(p, REF, 6, 60, 46, 24, 40)
    arrow(p, 30, 36, 30, 50, SKETCH, 3)
def _import_dxf(p): doc(p); text(p, "DXF", 33, 42, 13, SKETCH)                                  # noqa: E704
def _dim(p):                                                                                   # noqa: E302
    p.setPen(_pen(DARK, 2)); p.drawLine(QPointF(10, 44), QPointF(10, 56)); p.drawLine(QPointF(54, 44), QPointF(54, 56))  # noqa: E702
    arrow(p, 30, 50, 12, 50, DARK, 2, 6); arrow(p, 34, 50, 52, 50, DARK, 2, 6); text(p, "25", 32, 34, 18, RELATE)  # noqa: E702
def _hdim(p): _dim(p); text(p, "H", 50, 16, 12, DARK)                                           # noqa: E704
def _vdim(p): p.translate(64, 0); p.rotate(90); _dim(p)                                        # noqa: E704
def _c_letter(letter):                                                                          # noqa: E302
    def draw(p):
        p.setPen(_pen(RELATE, 2.5)); p.setBrush(QBrush(QColor("#efe8fb")))                      # noqa: E702
        p.drawRoundedRect(QRectF(6, 6, 52, 52), 10, 10); text(p, letter, 32, 38, 24, RELATE)    # noqa: E702
    return draw
def _loft(p):                                                                                  # noqa: E302
    _poly(p, [(10, 54), (30, 58), (54, 48), (44, 16), (26, 12), (18, 18)], SOLID_LEFT, OUTLINE, 2)
    sketch_rect(p, 10, 44, 20, 10); p.setPen(_pen(SKETCH, 3)); p.setBrush(Qt.BrushStyle.NoBrush)  # noqa: E702
    p.drawEllipse(QRectF(24, 10, 22, 10))
def _sweep(p):                                                                                 # noqa: E302
    p.setPen(_pen(SOLID_RIGHT, 12)); p.setBrush(Qt.BrushStyle.NoBrush)                         # noqa: E702
    path = QPainterPath(QPointF(8, 54)); path.cubicTo(8, 20, 56, 44, 56, 10); p.drawPath(path)  # noqa: E702
    p.setPen(_pen(SKETCH, 2.5, True)); p.drawPath(path)                                        # noqa: E702
def _helix(p):                                                                                 # noqa: E302
    p.setPen(_pen(SOLID_RIGHT, 5)); p.setBrush(Qt.BrushStyle.NoBrush)                          # noqa: E702
    for i in range(4):
        p.drawArc(QRectF(12, 8 + i * 12, 40, 12), 0, 180 * 16 if i % 2 == 0 else -180 * 16)
    p.setPen(_pen(SOLID_RIGHT.darker(130), 5))
    for i in range(4):
        p.drawArc(QRectF(12, 14 + i * 12, 40, 12), 180 * 16, 180 * 16)
def _thin(p):                                                                                  # noqa: E302
    _poly(p, [(8, 50), (8, 18), (14, 18), (14, 44), (48, 44), (48, 18), (54, 18), (54, 50)], SOLID_LEFT, OUTLINE, 2)
    p.setPen(_pen(SKETCH, 2, True)); p.drawPolyline(QPolygonF([QPointF(11, 14), QPointF(11, 47), QPointF(51, 47), QPointF(51, 14)]))  # noqa: E702
def _rib(p):                                                                                   # noqa: E302
    _poly(p, [(8, 56), (8, 8), (16, 8), (16, 48), (56, 48), (56, 56)], SOLID_LEFT, OUTLINE, 2)
    _poly(p, [(16, 20), (16, 48), (44, 48)], ADD, OUTLINE, 2)
def _plane_cut(p): block(p, 30, 58, 24, 24, 24); plane(p, CUT, 4, 44, 52, 30, 90)              # noqa: E704
def _pattern_linear(p):                                                                        # noqa: E302
    for i in range(3):
        cylinder(p, 14 + i * 18, 44, 7, 16)
    arrow(p, 10, 56, 54, 56, ADD, 2.5, 6)
def _pattern_circular(p):                                                                      # noqa: E302
    for i in range(6):
        a = math.radians(60 * i)
        p.setPen(_pen(OUTLINE, 2)); p.setBrush(QBrush(SOLID_LEFT))                             # noqa: E702
        p.drawEllipse(QPointF(32 + 20 * math.cos(a), 32 + 20 * math.sin(a)), 6, 6)
    p.setPen(_pen(ADD, 2.5, True)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(QPointF(32, 32), 20, 20)  # noqa: E702
def _pattern_mirror(p):                                                                        # noqa: E302
    p.setPen(_pen(REF, 2.5, True)); p.drawLine(QPointF(32, 4), QPointF(32, 60))                 # noqa: E702
    block(p, 20, 50, 10, 16, 10); block(p, 48, 50, 10, 16, 10)
def _pattern_path(p):                                                                          # noqa: E302
    p.setPen(_pen(SKETCH, 2.5, True)); p.setBrush(Qt.BrushStyle.NoBrush)                      # noqa: E702
    path = QPainterPath(QPointF(6, 50)); path.cubicTo(20, 10, 44, 60, 58, 14); p.drawPath(path)  # noqa: E702
    for t in (0.1, 0.5, 0.9):
        pt = path.pointAtPercent(t)
        p.setPen(_pen(OUTLINE, 2)); p.setBrush(QBrush(SOLID_LEFT)); p.drawEllipse(pt, 6, 6)    # noqa: E702
def _pattern_fill(p):                                                                          # noqa: E302
    _poly(p, [(4, 10), (60, 10), (60, 54), (4, 54)], SOLID_TOP, OUTLINE, 2)
    p.setPen(_pen(SKETCH, 2, True)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRect(QRectF(9, 15, 46, 34))  # noqa: E702
    p.setPen(_pen(OUTLINE, 1.5)); p.setBrush(QBrush(QColor("white")))                          # noqa: E702
    for j, y in enumerate((22, 32, 42)):
        for x in ((16, 28, 40, 52) if j % 2 == 0 else (22, 34, 46)):
            p.drawEllipse(QPointF(x, y), 3.5, 3.5)
def _ref_plane(kind):                                                                          # noqa: E302
    def draw(p):
        plane(p, REF, 4, 50, 52, 30, 70)
        if kind == "offset":
            plane(p, REF, 10, 30, 46, 26, 30); arrow(p, 30, 44, 30, 26, DARK, 2.5)             # noqa: E702
        elif kind == "angle":
            p.setPen(_pen(DARK, 3)); p.drawLine(QPointF(8, 44), QPointF(56, 14)); text(p, "∠", 46, 44, 16)  # noqa: E702
        elif kind == "tangent":
            cylinder(p, 32, 44, 12, 22)
        elif kind == "mid":
            plane(p, REF, 10, 26, 46, 26, 30); plane(p, RELATE, 7, 38, 49, 28, 50)              # noqa: E702
        elif kind == "points":
            p.setBrush(QBrush(DARK))
            for x, y in ((16, 44), (40, 42), (30, 30)):
                p.drawEllipse(QPointF(x, y), 4, 4)
        elif kind == "sketch":
            sketch_rect(p, 22, 30, 16, 10)
    return draw
def _boolean(p):                                                                               # noqa: E302
    cylinder(p, 24, 48, 12, 24); block(p, 38, 56, 14, 22, 14); badge(p, "plus", 50, 14, 9)
def _move(p):                                                                                  # noqa: E302
    block(p, 30, 50, 14, 14, 14)
    for x1, y1, x2, y2 in ((32, 32, 58, 32), (32, 32, 6, 32), (32, 32, 32, 4), (32, 32, 32, 60)):
        arrow(p, x1, y1, x2, y2, REF, 2.5, 6)
def _scale(p): block(p, 22, 58, 12, 12, 12); block(p, 40, 40, 18, 18, 18); arrow(p, 14, 30, 4, 8, REF, 2.5, 6)  # noqa: E704
def _colour(p):                                                                                # noqa: E302
    for i, c in enumerate(("#d23c3c", "#2e9d4f", "#3d7fd6", "#f2c45a")):
        p.setPen(_pen(OUTLINE, 2)); p.setBrush(QBrush(QColor(c)))                              # noqa: E702
        p.drawEllipse(QPointF(20 + (i % 2) * 24, 20 + (i // 2) * 24), 11, 11)
def _material(p): block(p, 30, 58, 22, 22, 22, QColor("#d7dbe0"), QColor("#a9b0b8"), QColor("#8d959e")); text(p, "Al", 30, 46, 14, QColor("white"))  # noqa: E704
def _pushpull(p): block(p, 30, 58, 24, 20, 24); arrow(p, 30, 34, 30, 8, REF, 3.5); arrow(p, 30, 8, 30, 30, REF, 0.1, 0)  # noqa: E704
def _pushpull_upto(p): _pushpull(p); plane(p, RELATE, 4, 16, 50, 24, 60)                       # noqa: E704
def _symmetric(p): block(p, 30, 58, 24, 20, 24); arrow(p, 46, 30, 60, 22, REF, 3); arrow(p, 14, 30, 2, 22, REF, 3)  # noqa: E704
def _stretch(p):                                                                               # noqa: E302
    block(p, 22, 58, 30, 18, 16); arrow(p, 40, 30, 60, 18, REF, 3.5)
def _remove_faces(p): block(p, 30, 58, 24, 22, 24); cylinder(p, 30, 38, 8, 2, DARK, hole=True); badge(p, "cross", 48, 14, 10)  # noqa: E704
def _pick(kind):                                                                               # noqa: E302
    def draw(p):
        if kind in ("faces", "both"):
            _poly(p, [(10, 40), (34, 28), (54, 38), (30, 52)], QColor("#ffd27a"), OUTLINE, 2)
        if kind in ("edges", "both"):
            p.setPen(_pen(SKETCH, 5)); p.drawLine(QPointF(10, 20), QPointF(54, 10))              # noqa: E702
        _poly(p, [(30, 26), (30, 50), (36, 44), (42, 56), (46, 54), (40, 42), (48, 42)], QColor("white"), OUTLINE, 2)
    return draw
def _related(p):                                                                               # noqa: E302
    _poly(p, [(6, 46), (26, 36), (40, 42), (20, 54)], QColor("#ffd27a"), OUTLINE, 2)
    _poly(p, [(26, 26), (46, 16), (60, 22), (40, 32)], QColor("#ffd27a"), OUTLINE, 2); badge(p, "eq", 48, 48, 9)  # noqa: E702
def _rule(kind):                                                                               # noqa: E302
    def draw(p):
        p.setPen(_pen(RELATE, 2.5)); p.setBrush(QBrush(QColor("#efe8fb")))                      # noqa: E702
        p.drawRoundedRect(QRectF(4, 4, 56, 56), 10, 10)
        p.setPen(_pen(RELATE, 3)); p.setBrush(Qt.BrushStyle.NoBrush)                           # noqa: E702
        if kind == "coplanar":
            p.drawLine(QPointF(10, 34), QPointF(28, 34)); p.drawLine(QPointF(36, 34), QPointF(54, 34))  # noqa: E702
            p.setPen(_pen(RELATE, 1.5, True)); p.drawLine(QPointF(6, 34), QPointF(58, 34))     # noqa: E702
        elif kind == "equal":
            p.drawEllipse(QPointF(20, 32), 9, 9); p.drawEllipse(QPointF(44, 32), 9, 9); text(p, "=", 32, 38, 16, RELATE)  # noqa: E702
        elif kind == "concentric":
            p.drawEllipse(QPointF(32, 32), 18, 18); p.drawEllipse(QPointF(32, 32), 9, 9)       # noqa: E702
        elif kind == "symmetric":
            p.setPen(_pen(RELATE, 1.5, True)); p.drawLine(QPointF(32, 8), QPointF(32, 56))     # noqa: E702
            p.setPen(_pen(RELATE, 3)); p.drawLine(QPointF(12, 20), QPointF(12, 44)); p.drawLine(QPointF(52, 20), QPointF(52, 44))  # noqa: E702
        elif kind == "offset":
            p.drawLine(QPointF(10, 20), QPointF(54, 20)); p.drawLine(QPointF(10, 44), QPointF(54, 44))  # noqa: E702
            arrow(p, 32, 22, 32, 42, RELATE, 2, 6)
        elif kind == "coaxial":
            p.drawEllipse(QPointF(32, 32), 18, 18); p.setPen(_pen(RELATE, 1.5, True))           # noqa: E702
            p.drawLine(QPointF(32, 6), QPointF(32, 58)); p.drawLine(QPointF(6, 32), QPointF(58, 32))  # noqa: E702
        elif kind == "dimension":
            text(p, "↔", 32, 38, 24, RELATE)
    return draw
def _info(p):                                                                                  # noqa: E302
    p.setPen(_pen(REF, 3)); p.setBrush(QBrush(QColor("#e3eefb"))); p.drawEllipse(QPointF(32, 32), 24, 24)  # noqa: E702
    text(p, "i", 32, 40, 28, REF)
def _thread(p):                                                                                # noqa: E302
    cylinder(p, 32, 54, 12, 44)
    p.setPen(_pen(DARK, 2))
    for i in range(7):
        p.drawLine(QPointF(20, 46 - i * 6), QPointF(44, 42 - i * 6))
def _pocket_edit(p): _cut(p); badge(p, "dot", 50, 50, 8)                                       # noqa: E704
def _round_resize(p): _fillet(p); arrow(p, 24, 40, 40, 24, REF, 2.5, 6)                        # noqa: E704
def _remove_feature(p): _hole(p); badge(p, "cross", 48, 14, 10)                                # noqa: E704
def _cleanup(p):                                                                               # noqa: E302
    _poly(p, [(8, 40), (30, 28), (56, 40), (34, 54)], SOLID_TOP, OUTLINE, 2)
    p.setPen(_pen(DARK, 1.5, True)); p.drawLine(QPointF(19, 34), QPointF(45, 47))              # noqa: E702
    badge(p, "tick", 46, 16, 10)
def _mesh(p):                                                                                  # noqa: E302
    p.setPen(_pen(OUTLINE, 1.5)); p.setBrush(QBrush(SOLID_TOP))                                 # noqa: E702
    for i in range(6):
        a1, a2 = math.radians(60 * i), math.radians(60 * (i + 1))
        p.drawPolygon(QPolygonF([QPointF(24, 32), QPointF(24 + 18 * math.cos(a1), 32 + 18 * math.sin(a1)),
                                 QPointF(24 + 18 * math.cos(a2), 32 + 18 * math.sin(a2))]))
    arrow(p, 40, 32, 50, 32, ADD, 2.5, 5); p.setBrush(QBrush(SOLID_LEFT)); p.drawEllipse(QPointF(56, 32), 6, 12)  # noqa: E702
def _export(fmt, colour=REF):                                                                   # noqa: E302
    def draw(p):
        doc(p); text(p, fmt, 33, 44, 13 if len(fmt) > 3 else 15, colour)
        arrow(p, 4, 18, 22, 18, colour, 3, 6)
    return draw
def _export_set(p):                                                                            # noqa: E302
    p.save(); p.translate(-6, -4); p.scale(0.85, 0.85); doc(p); p.restore()                     # noqa: E702
    p.save(); p.translate(8, 6); p.scale(0.85, 0.85); doc(p); text(p, "ALL", 33, 42, 13, ADD); p.restore()  # noqa: E702
def _export_again(p): _export_set(p); badge(p, "tick", 50, 50, 9)                               # noqa: E704
def _import(p): doc(p); arrow(p, 60, 34, 34, 34, ADD, 3.5)                                     # noqa: E704
def _gcode(p): doc(p); text(p, "G", 33, 42, 20, CUT)                                            # noqa: E704
def _flat(p):                                                                                  # noqa: E302
    _poly(p, [(6, 36), (22, 36), (22, 20), (42, 20), (42, 36), (58, 36), (58, 46), (6, 46)], SOLID_TOP, OUTLINE, 2)
    p.setPen(_pen(SKETCH, 1.5, True)); p.drawLine(QPointF(22, 36), QPointF(22, 46)); p.drawLine(QPointF(42, 36), QPointF(42, 46))  # noqa: E702
def _drawing(p):                                                                               # noqa: E302
    _poly(p, [(6, 10), (58, 10), (58, 54), (6, 54)], QColor("white"), OUTLINE, 2.5)
    p.setPen(_pen(DARK, 2)); p.drawRect(QRectF(12, 18, 16, 14)); p.drawRect(QRectF(34, 18, 16, 14)); p.drawRect(QRectF(12, 36, 16, 12))  # noqa: E702
def _batch(p): _export_set(p); text(p, "×n", 50, 18, 12, DARK)                                 # noqa: E704
def _view(name):                                                                               # noqa: E302
    def draw(p):
        if name == "iso":
            block(p, 32, 54, 22, 22, 22)
            return
        _poly(p, [(14, 14), (50, 14), (50, 50), (14, 50)], SOLID_TOP, OUTLINE, 2.5)
        text(p, {"front": "F", "back": "Bk", "right": "R", "left": "L", "top": "T", "bottom": "Bt"}[name], 32, 40, 20)
    return draw
def _persp(p):                                                                                 # noqa: E302
    _poly(p, [(10, 52), (54, 52), (44, 14), (20, 14)], SOLID_TOP, OUTLINE, 2.5)
def _grid(p):                                                                                  # noqa: E302
    p.setPen(_pen(QColor("#8a97a5"), 1.5))
    for i in range(5):
        p.drawLine(QPointF(8 + i * 12, 8), QPointF(8 + i * 12, 56)); p.drawLine(QPointF(8, 8 + i * 12), QPointF(56, 8 + i * 12))  # noqa: E702
def _clear(p): _pick("faces")(p); badge(p, "cross", 48, 14, 10)                                 # noqa: E704
def _asm_new(p): block(p, 22, 58, 14, 14, 14); cylinder(p, 44, 40, 8, 22); badge(p, "plus", 50, 50, 9)  # noqa: E704
def _asm_open(p): _open(p); cylinder(p, 40, 46, 6, 14)                                          # noqa: E704
def _asm_add(p): block(p, 28, 58, 22, 16, 22); cylinder(p, 48, 26, 7, 18); badge(p, "plus", 14, 14, 9)  # noqa: E704
def _mate(kind):                                                                               # noqa: E302
    def draw(p):
        if kind in ("mate", "align"):
            _poly(p, [(6, 54), (58, 54), (58, 40), (6, 40)], SOLID_LEFT, OUTLINE, 2)
            y = 38 if kind == "mate" else 40
            _poly(p, [(14, y), (50, y), (50, y - 16), (14, y - 16)] if kind == "mate" else [(30, 40), (58, 40), (58, 24), (30, 24)],
                  SOLID_TOP, OUTLINE, 2)
            if kind == "align":
                p.setPen(_pen(RELATE, 2, True)); p.drawLine(QPointF(4, 24), QPointF(60, 24))     # noqa: E702
            arrow(p, 32, 6, 32, 18, RELATE, 2.5, 6)
        elif kind == "axial":
            block(p, 30, 60, 22, 12, 22); cylinder(p, 30, 46, 7, 2, DARK, hole=True)
            cylinder(p, 30, 30, 6, 22); p.setPen(_pen(RELATE, 1.5, True)); p.drawLine(QPointF(30, 2), QPointF(30, 60))  # noqa: E702
        elif kind == "insert":
            block(p, 30, 60, 22, 12, 22); cylinder(p, 30, 46, 7, 2, DARK, hole=True)
            cylinder(p, 30, 22, 6, 14); cylinder(p, 30, 10, 11, 4); arrow(p, 50, 6, 50, 26, RELATE, 2.5, 6)  # noqa: E702
        elif kind == "connect":
            _poly(p, [(6, 54), (58, 54), (58, 40), (6, 40)], SOLID_LEFT, OUTLINE, 2)
            p.setPen(_pen(RELATE, 2)); p.setBrush(QBrush(RELATE))                              # noqa: E702
            p.drawEllipse(QPointF(32, 40), 4, 4); p.drawEllipse(QPointF(32, 14), 4, 4)         # noqa: E702
            arrow(p, 32, 18, 32, 34, RELATE, 2.5, 6)
        elif kind == "parallel":
            p.setPen(_pen(RELATE, 5)); p.drawLine(QPointF(8, 44), QPointF(44, 8)); p.drawLine(QPointF(20, 56), QPointF(56, 20))  # noqa: E702
        elif kind == "angle":
            p.setPen(_pen(RELATE, 5)); p.drawLine(QPointF(8, 54), QPointF(58, 54)); p.drawLine(QPointF(8, 54), QPointF(44, 12))  # noqa: E702
            p.setPen(_pen(RELATE, 2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawArc(QRectF(-16, 30, 48, 48), 0, 50 * 16)  # noqa: E702
        elif kind == "tangent":
            _poly(p, [(6, 54), (58, 54), (58, 46), (6, 46)], SOLID_LEFT, OUTLINE, 2)
            p.setPen(_pen(OUTLINE, 2)); p.setBrush(QBrush(SOLID_TOP)); p.drawEllipse(QPointF(32, 30), 16, 16)  # noqa: E702
            p.setBrush(QBrush(RELATE)); p.drawEllipse(QPointF(32, 46), 3, 3)                   # noqa: E702
        elif kind == "center":
            _poly(p, [(4, 56), (14, 56), (14, 16), (4, 16)], SOLID_LEFT, OUTLINE, 2)
            _poly(p, [(50, 56), (60, 56), (60, 16), (50, 16)], SOLID_LEFT, OUTLINE, 2)
            _poly(p, [(24, 46), (40, 46), (40, 26), (24, 26)], SOLID_TOP, OUTLINE, 2)
            p.setPen(_pen(RELATE, 1.5, True)); p.drawLine(QPointF(32, 6), QPointF(32, 60))     # noqa: E702
        elif kind == "rigid":
            block(p, 22, 58, 14, 14, 14); block(p, 46, 46, 12, 12, 12)
            p.setPen(_pen(RELATE, 3)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRoundedRect(QRectF(22, 10, 20, 16), 4, 4)  # noqa: E702
            p.setBrush(QBrush(RELATE)); p.drawRect(QRectF(18, 20, 28, 18))                     # noqa: E702
        elif kind == "ground":
            block(p, 30, 42, 18, 16, 18)
            p.setPen(_pen(DARK, 3))
            for i in range(4):
                p.drawLine(QPointF(10 + i * 14, 56), QPointF(16 + i * 14, 48))
            p.drawLine(QPointF(6, 48), QPointF(58, 48))
        elif kind == "undo":
            _mate("mate")(p); badge(p, "cross", 50, 14, 9)
    return draw
def _interference(p): block(p, 22, 58, 18, 18, 18); block(p, 40, 46, 18, 18, 18); badge(p, "cross", 50, 50, 9)  # noqa: E704
def _asm_step(p): _export("STEP")(p); cylinder(p, 50, 56, 5, 10)                               # noqa: E704


DRAW = {
    "new": _new, "open": _open, "save": _save, "undo": _undo, "redo": _redo,
    "sketch": _sketch, "sketch_face": _sketch_face, "finish": _finish,
    "extrude": _extrude, "cut": _cut, "revolve": _revolve, "revolve_cut": _revolve_cut, "hole": _hole,
    "fillet": _fillet, "chamfer": _chamfer, "shell": _shell, "measure": _measure, "fit": _fit,
    "line": _line, "rect": _rect, "circle": _circle, "arc": _arc, "arc3": _arc3, "tangent_arc": _tangent_arc,
    "polygon": _polygon, "slot": _slot, "trim": _trim, "extend": _extend, "offset": _offset, "mirror": _mirror,
    "construction": _construction, "project": _project, "import_dxf": _import_dxf,
    "dim": _dim, "hdim": _hdim, "vdim": _vdim,
    "c_horizontal": _c_letter("H"), "c_vertical": _c_letter("V"), "c_parallel": _c_letter("∥"),
    "c_perpendicular": _c_letter("⊥"), "c_equal": _c_letter("="), "c_tangent": _c_letter("T"),
    "c_coincident": _c_letter("•"), "c_concentric": _c_letter("◎"), "c_midpoint": _c_letter("M"),
    "c_symmetric": _c_letter("⇹"), "c_fix": _c_letter("⚓"), "c_origin": _c_letter("O"),
    "loft": _loft, "sweep": _sweep, "helix": _helix, "thin": _thin, "rib": _rib, "plane_cut": _plane_cut,
    "pattern_linear": _pattern_linear, "pattern_circular": _pattern_circular, "pattern_mirror": _pattern_mirror,
    "pattern_path": _pattern_path, "pattern_fill": _pattern_fill,
    "plane_offset": _ref_plane("offset"), "plane_angle": _ref_plane("angle"), "plane_tangent": _ref_plane("tangent"),
    "plane_mid": _ref_plane("mid"), "plane_points": _ref_plane("points"), "plane_sketch": _ref_plane("sketch"),
    "boolean": _boolean, "move": _move, "scale": _scale, "colour": _colour, "material": _material,
    "pushpull": _pushpull, "pushpull_upto": _pushpull_upto, "symmetric": _symmetric, "stretch": _stretch,
    "remove_faces": _remove_faces, "pick_faces": _pick("faces"), "pick_edges": _pick("edges"),
    "pick_both": _pick("both"), "related": _related, "select_related": _related,
    "rule_coplanar": _rule("coplanar"), "rule_equal": _rule("equal"), "rule_concentric": _rule("concentric"),
    "rule_symmetric": _rule("symmetric"), "rel_coplanar": _rule("coplanar"), "rel_coaxial": _rule("coaxial"),
    "rel_offset": _rule("offset"), "drive_dim": _rule("dimension"),
    "info": _info, "edit_hole": _hole, "thread": _thread, "edit_pocket": _pocket_edit,
    "resize_round": _round_resize, "remove_feature": _remove_feature, "cleanup": _cleanup, "mesh": _mesh,
    "export_step": _export("STEP"), "export_iges": _export("IGES"), "export_stl": _export("STL", ADD),
    "export_3mf": _export("3MF", ADD), "export_3dm": _export("3DM"), "export_set": _export_set,
    "export_again": _export_again, "import": _import, "export_dxf": _export("DXF", SKETCH), "gcode": _gcode,
    "flat": _flat, "drawing": _drawing, "batch": _batch,
    "view_front": _view("front"), "view_back": _view("back"), "view_right": _view("right"),
    "view_left": _view("left"), "view_top": _view("top"), "view_bottom": _view("bottom"), "view_iso": _view("iso"),
    "persp": _persp, "grid": _grid, "clear": _clear,
    "asm_new": _asm_new, "asm_open": _asm_open, "asm_add": _asm_add,
    "mate": _mate("mate"), "align": _mate("align"), "axial": _mate("axial"), "insert": _mate("insert"),
    "connect": _mate("connect"), "parallel": _mate("parallel"), "angle": _mate("angle"),
    "tangent": _mate("tangent"), "center": _mate("center"), "rigid": _mate("rigid"), "ground": _mate("ground"),
    "mate_undo": _mate("undo"), "interference": _interference, "asm_step": _asm_step,
}


# ---- drafting ----------------------------------------------------------------------------
def _sheet(p):
    _poly(p, [(6, 12), (58, 12), (58, 52), (6, 52)], QColor("white"), OUTLINE, 2.5)
    p.setPen(_pen(DARK, 1.5)); p.drawRect(QRectF(38, 40, 18, 10))                              # noqa: E702
def _drawing_new(p): _sheet(p); block(p, 22, 44, 10, 10, 10); badge(p, "plus", 50, 14, 9)       # noqa: E704
def _drawing_open(p): _open(p); _poly(p, [(30, 34), (52, 34), (52, 50), (30, 50)], QColor("white"), OUTLINE, 1.5)  # noqa: E704
def _views_all(p):                                                                              # noqa: E302
    for i, (x, y) in enumerate(((4, 4), (20, 14), (36, 24))):
        _poly(p, [(x, y), (x + 24, y), (x + 24, y + 30), (x, y + 30)], QColor("white"), OUTLINE, 2)
    block(p, 48, 48, 7, 7, 7)
def _view_add(p): _sheet(p); _poly(p, [(14, 22), (30, 22), (30, 40), (14, 40)], SOLID_TOP, OUTLINE, 2); badge(p, "plus", 50, 14, 9)  # noqa: E704
def _sheet_add(p): _sheet(p); badge(p, "plus", 50, 14, 9)                                       # noqa: E704
def _sheet_size(p): _sheet(p); text(p, "D", 22, 38, 16)                                         # noqa: E704
def _dim_radius(p):                                                                             # noqa: E302
    p.setPen(_pen(DARK, 3)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawArc(QRectF(4, 20, 48, 48), 0, 90 * 16)  # noqa: E702
    arrow(p, 50, 6, 40, 30, RELATE, 2, 6); text(p, "R", 54, 14, 14, RELATE)                    # noqa: E702
def _dim_diameter(p):                                                                           # noqa: E302
    p.setPen(_pen(DARK, 3)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(QPointF(28, 36), 18, 18)  # noqa: E702
    arrow(p, 54, 8, 40, 23, RELATE, 2, 6); text(p, "Ø", 52, 12, 14, RELATE)                    # noqa: E702
def _hole_callout(p):                                                                           # noqa: E302
    _poly(p, [(4, 30), (36, 30), (36, 60), (4, 60)], SOLID_TOP, OUTLINE, 2)
    p.setPen(_pen(DARK, 2)); p.setBrush(QBrush(QColor("white"))); p.drawEllipse(QPointF(20, 45), 8, 8)  # noqa: E702
    p.setPen(_pen(RELATE, 2)); p.drawLine(QPointF(26, 39), QPointF(40, 18)); p.drawLine(QPointF(40, 18), QPointF(48, 18))  # noqa: E702
    text(p, "Ø", 54, 16, 12, RELATE)
def _note(p):                                                                                   # noqa: E302
    p.setPen(_pen(RELATE, 3))
    for i in range(3):
        p.drawLine(QPointF(10, 18 + i * 12), QPointF(54 - i * 8, 18 + i * 12))
def _leader(p):                                                                                 # noqa: E302
    _note(p); arrow(p, 34, 44, 10, 58, RELATE, 2, 6)
def _balloon(p):                                                                                # noqa: E302
    p.setPen(_pen(RELATE, 3)); p.setBrush(QBrush(QColor("#efe8fb"))); p.drawEllipse(QPointF(40, 22), 15, 15)  # noqa: E702
    text(p, "1", 40, 28, 16, RELATE); p.setPen(_pen(RELATE, 2)); p.drawLine(QPointF(29, 33), QPointF(10, 54))  # noqa: E702
    p.setBrush(QBrush(RELATE)); p.drawEllipse(QPointF(10, 54), 3, 3)                           # noqa: E702
def _title_block(p):                                                                            # noqa: E302
    _poly(p, [(4, 22), (60, 22), (60, 56), (4, 56)], QColor("white"), OUTLINE, 2.5)
    p.setPen(_pen(DARK, 1.5)); p.drawLine(QPointF(26, 22), QPointF(26, 56)); p.drawLine(QPointF(26, 38), QPointF(60, 38))  # noqa: E702
    text(p, "T", 43, 34, 12)
def _pdf(p): doc(p); text(p, "PDF", 33, 42, 14, CUT)                                             # noqa: E704
def _refresh(p):                                                                                # noqa: E302
    p.setPen(_pen(ADD, 4)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawArc(QRectF(12, 12, 40, 40), 30 * 16, 280 * 16)  # noqa: E702
    arrow(p, 44, 12, 50, 22, ADD, 3, 8)
def _arrow_select(p): _pick("both")(p)                                                         # noqa: E704
def _hidden_lines(p):                                                                           # noqa: E302
    _poly(p, [(8, 12), (56, 12), (56, 52), (8, 52)], SOLID_TOP, OUTLINE, 2.5)
    p.setPen(_pen(DARK, 2.5, True)); p.drawLine(QPointF(24, 12), QPointF(24, 52)); p.drawLine(QPointF(40, 12), QPointF(40, 52))  # noqa: E702
def _view_scale(p): _sheet(p); text(p, "2:1", 24, 36, 14, REF)                                   # noqa: E704
def _close_drawing(p): _sheet(p); badge(p, "cross", 50, 14, 9)                                   # noqa: E704
def _style(p): text(p, ".xxx", 32, 38, 18, RELATE)                                              # noqa: E704
def _section_view(p):                                                                           # noqa: E302
    _poly(p, [(8, 16), (56, 16), (56, 50), (8, 50)], QColor("white"), OUTLINE, 2.5)
    p.save(); p.setClipRect(QRectF(8, 16, 48, 34)); p.setPen(_pen(DARK, 1.5))                   # noqa: E702
    for i in range(-40, 60, 7):
        p.drawLine(QPointF(8 + i, 50), QPointF(42 + i, 16))
    p.restore(); _poly(p, [(26, 16), (38, 16), (38, 50), (26, 50)], QColor("white"), OUTLINE, 2)  # noqa: E702
    text(p, "A", 32, 12, 11, CUT)
def _breakout_view(p):                                                                          # noqa: E302
    _poly(p, [(6, 14), (58, 14), (58, 52), (6, 52)], QColor("white"), OUTLINE, 2.5)
    blob = [(18, 22), (34, 19), (46, 26), (44, 40), (30, 46), (17, 38)]
    _poly(p, blob, QColor("white"), CUT, 1.5)
    path = QPainterPath(); path.addPolygon(QPolygonF([QPointF(*q) for q in blob])); path.closeSubpath()  # noqa: E702
    p.save(); p.setClipPath(path); p.setPen(_pen(DARK, 1.5))                                   # noqa: E702
    for k in range(-40, 60, 6):
        p.drawLine(QPointF(10 + k, 50), QPointF(44 + k, 16))
    p.restore()
def _detail_view(p):                                                                            # noqa: E302
    _poly(p, [(4, 30), (30, 30), (30, 56), (4, 56)], SOLID_TOP, OUTLINE, 2)
    p.setPen(_pen(CUT, 2, True)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(QPointF(26, 34), 8, 8)  # noqa: E702
    p.setPen(_pen(OUTLINE, 2.5)); p.drawEllipse(QPointF(46, 20), 15, 15); text(p, "B", 46, 26, 14, CUT)  # noqa: E702
def _dim_angle(p):                                                                              # noqa: E302
    p.setPen(_pen(DARK, 3)); p.drawLine(QPointF(8, 54), QPointF(58, 54)); p.drawLine(QPointF(8, 54), QPointF(42, 14))  # noqa: E702
    p.setPen(_pen(RELATE, 2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawArc(QRectF(-22, 24, 60, 60), 0, 50 * 16)  # noqa: E702
    text(p, "°", 50, 38, 16, RELATE)

def _gdt(p):                                                                                    # noqa: E302
    p.setPen(_pen(RELATE, 2.5)); p.setBrush(QBrush(QColor("white")))                           # noqa: E702
    p.drawRect(QRectF(4, 22, 56, 20)); p.drawLine(QPointF(24, 22), QPointF(24, 42)); p.drawLine(QPointF(46, 22), QPointF(46, 42))  # noqa: E702
    p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(QPointF(14, 32), 5, 5)                    # noqa: E702
    p.drawLine(QPointF(7, 32), QPointF(21, 32)); p.drawLine(QPointF(14, 25), QPointF(14, 39))  # noqa: E702
    text(p, "A", 53, 37, 12, RELATE)
def _datum(p):                                                                                  # noqa: E302
    p.setPen(_pen(RELATE, 2.5)); p.setBrush(QBrush(QColor("white"))); p.drawRect(QRectF(20, 6, 24, 22))  # noqa: E702
    text(p, "A", 32, 23, 15, RELATE); p.drawLine(QPointF(32, 28), QPointF(32, 44))             # noqa: E702
    _poly(p, [(22, 56), (42, 56), (32, 44)], RELATE, RELATE, 1); p.setPen(_pen(DARK, 3)); p.drawLine(QPointF(4, 57), QPointF(60, 57))  # noqa: E702
def _finish(p):                                                                                 # noqa: E302
    p.setPen(_pen(DARK, 3)); p.drawLine(QPointF(4, 56), QPointF(60, 56))                       # noqa: E702
    p.setPen(_pen(RELATE, 2.5)); p.drawLine(QPointF(22, 56), QPointF(14, 42)); p.drawLine(QPointF(22, 56), QPointF(38, 18))  # noqa: E702
    p.drawLine(QPointF(14, 42), QPointF(30, 42)); p.drawLine(QPointF(38, 18), QPointF(60, 18))  # noqa: E702
    text(p, "Ra", 48, 14, 11, RELATE)
def _ordinate(p):                                                                               # noqa: E302
    _poly(p, [(14, 6), (58, 6), (58, 34), (14, 34)], SOLID_TOP, OUTLINE, 2)
    p.setPen(_pen(RELATE, 1.5))
    for x, t in ((14, "0"), (34, "20"), (58, "45")):
        p.drawLine(QPointF(x, 34), QPointF(x, 46)); text(p, t, x, 58, 10, RELATE)              # noqa: E702
def _centerline(p):                                                                             # noqa: E302
    p.setPen(_pen(DARK, 3)); p.drawLine(QPointF(6, 18), QPointF(58, 18)); p.drawLine(QPointF(6, 46), QPointF(58, 46))  # noqa: E702
    pen = _pen(RELATE, 2); pen.setDashPattern([6, 2, 1.5, 2]); p.setPen(pen); p.drawLine(QPointF(2, 32), QPointF(62, 32))  # noqa: E702


DRAW.update({
    "gdt": _gdt, "datum": _datum, "finish": _finish, "ordinate": _ordinate, "centerline": _centerline,
    "drawing_new": _drawing_new, "drawing_open": _drawing_open, "views_all": _views_all, "view_add": _view_add,
    "sheet_add": _sheet_add, "sheet_size": _sheet_size, "dim_radius": _dim_radius, "dim_diameter": _dim_diameter,
    "hole_callout": _hole_callout, "note": _note, "leader": _leader, "balloon": _balloon,
    "title_block": _title_block, "pdf": _pdf, "refresh": _refresh, "select": _arrow_select,
    "hidden_lines": _hidden_lines, "view_scale": _view_scale, "close_drawing": _close_drawing, "style": _style,
    "sheet": _sheet, "section_view": _section_view, "detail_view": _detail_view, "breakout_view": _breakout_view, "dim_angle": _dim_angle,
})


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """The named icon at 16-64 px (drawn once at 64 px and scaled by Qt)."""
    draw = DRAW.get(name)
    if draw is None:
        return QIcon()
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    try:
        draw(p)
    finally:
        p.end()
    return QIcon(pix)
