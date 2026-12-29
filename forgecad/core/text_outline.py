# SPDX-License-Identifier: AGPL-3.0-or-later
"""Text as outlines, for engraving and embossing: the glyphs of a system font turned into
flat regions (outer boundaries with their holes, as in "O" or "A"), in millimetres.

Fonts come through Qt (installed system fonts), so this module needs Qt's GUI library;
it never touches geometry itself — the kernel extrudes the regions it returns.
"""

from __future__ import annotations

import math

from forgecad.core.errors import ForgeCadError


def _inside(poly, x, y) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def _area(poly) -> float:
    return 0.5 * sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]))


def outlines(text: str, height: float, font: str = "", bold: bool = False, align: str = "center",
             angle: float = 0.0, x: float = 0.0, y: float = 0.0, tolerance: float = 0.02) -> list:
    """[(outer polygon, [hole polygons])] of `text` with capital letters `height` mm tall,
    placed with its middle (align center) or left / right end at (x, y), turned `angle`
    degrees; polygons counter-clockwise, flattened to within about `tolerance` mm."""
    from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QTransform
    from forgecad.drafting.render import ensure_gui
    if not text.strip():
        raise ForgeCadError("Type the text to engrave or emboss.")
    if not height > 0:
        raise ForgeCadError("The text height must be more than zero.")
    ensure_gui()
    qfont = QFont(font) if font else QFont()
    qfont.setPointSizeF(100.0)                       # work large, then scale: smooth curves
    qfont.setBold(bool(bold))
    cap = QFontMetricsF(qfont).capHeight() or QFontMetricsF(qfont).ascent() * 0.7
    # with no usable font Qt draws every letter as the same empty box: refuse rather than
    # engrave boxes (seen with Qt's headless mode on Windows, which has no font database)
    probes = []
    for ch in ("I", "O"):
        pp = QPainterPath()
        pp.addText(0.0, 0.0, qfont, ch)
        r = pp.boundingRect()
        probes.append((round(r.width(), 3), round(r.height(), 3), pp.elementCount()))
    if probes[0] == probes[1]:
        raise ForgeCadError("No usable font was found for the text (letters all come out the same). "
                            "Install a font or choose another one by name.")
    k = height / cap
    path = QPainterPath()
    path.addText(0.0, 0.0, qfont, text)
    box = path.boundingRect()
    if box.isEmpty():
        raise ForgeCadError("The font has no shapes for that text.")
    width = box.right() - box.left()
    dx = {"center": -box.left() - width / 2, "left": -box.left(), "right": -box.right()}.get(align)
    if dx is None:
        raise ForgeCadError("Align the text left, center or right.")
    a = math.radians(angle)
    m = QTransform(k * math.cos(a), k * math.sin(a), k * math.sin(a), -k * math.cos(a), 0, 0)  # y up, turned
    polys = []
    flat = path.toSubpathPolygons(QTransform().translate(dx, cap / 2) * m)
    for poly in flat:
        pts = [(p.x() + x, p.y() + y) for p in poly]
        if len(pts) > 2 and pts[0] == pts[-1]:
            pts = pts[:-1]
        # drop points closer than the tolerance (fonts flatten finely at this size)
        clean = []
        for p in pts:
            if not clean or math.dist(p, clean[-1]) > tolerance / 4:
                clean.append(p)
        if len(clean) >= 3 and abs(_area(clean)) > 1e-6:
            polys.append(clean)
    # nest: a polygon inside an even number of others is an outside, odd a hole
    depth = []
    for i, p in enumerate(polys):
        probe = p[0]
        depth.append(sum(1 for j, q in enumerate(polys) if j != i and _inside(q, *probe)))
    regions = []
    for i, p in enumerate(polys):
        if depth[i] % 2:
            continue
        outer = p if _area(p) > 0 else p[::-1]
        holes = []
        for j, q in enumerate(polys):
            if depth[j] == depth[i] + 1 and _inside(p, *q[0]):
                holes.append(q if _area(q) > 0 else q[::-1])
        regions.append((outer, holes))
    if not regions:
        raise ForgeCadError("The font has no shapes for that text.")
    return regions


def area(regions) -> float:
    return sum(_area(o) - sum(_area(h) for h in hs) for o, hs in regions)
