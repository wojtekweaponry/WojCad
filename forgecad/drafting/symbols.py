# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drawing symbols as plain vector primitives on the paper: geometric tolerance frames,
datum feature symbols, surface finish marks, ordinate dimensions and centre lines.

The screen/PDF renderer and the DXF writer both draw from the same primitives, so
what is exported is what is shown. Primitives (paper millimetres, y up):

    ("line", (x, y), (x, y), style)        style: "thin" or "center"
    ("poly", [(x, y), ...], closed, filled)
    ("circle", (x, y), r, filled)
    ("arc", (x, y), r, start_deg, end_deg)  counter-clockwise
    ("text", text, x, y, h, align, angle)  (x, y) at the text's vertical middle

The tolerance symbols are ForgeCAD's own drawings of the standard characteristics
(ASME Y14.5 / ISO 1101 shapes), not copied artwork.
"""

from __future__ import annotations

import math

from forgecad.drafting.model import label, to_paper


def _approx_width(text: str, h: float) -> float:
    return 0.62 * h * len(text)


def _view(sheet, ann):
    return next((v for v in sheet.views if v.id == ann.get("view")), None)


def _target(sheet, ann):
    view = _view(sheet, ann)
    if ann.get("leader_view_point") is not None and view is not None:
        return to_paper(view, *ann["leader_view_point"])
    if ann.get("leader_paper") is not None:
        return tuple(ann["leader_paper"])
    return None


def _arrow(tip, toward, size):
    dx, dy = tip[0] - toward[0], tip[1] - toward[1]
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    base = (tip[0] - ux * size, tip[1] - uy * size)
    w = 0.33 * size
    return ("poly", [tip, (base[0] - uy * w, base[1] + ux * w), (base[0] + uy * w, base[1] - ux * w)], True, True)


def characteristic(symbol: str, cx: float, cy: float, s: float) -> list:
    """The tolerance characteristic `symbol` drawn in a cell of size s centred at (cx, cy)."""
    r = 0.3 * s
    L = lambda a, b: ("line", (cx + a[0] * s, cy + a[1] * s), (cx + b[0] * s, cy + b[1] * s), "thin")  # noqa: E731
    if symbol == "position":
        return [("circle", (cx, cy), 0.25 * s, False), L((-0.36, 0), (0.36, 0)), L((0, -0.36), (0, 0.36))]
    if symbol == "flatness":
        return [("poly", [(cx - 0.36 * s, cy - 0.14 * s), (cx + 0.2 * s, cy - 0.14 * s),
                          (cx + 0.36 * s, cy + 0.14 * s), (cx - 0.2 * s, cy + 0.14 * s)], True, False)]
    if symbol == "straightness":
        return [L((-0.36, 0), (0.36, 0))]
    if symbol == "circularity":
        return [("circle", (cx, cy), r, False)]
    if symbol == "cylindricity":
        return [("circle", (cx, cy), 0.22 * s, False), L((-0.36, -0.3), (-0.1, 0.3)), L((0.1, -0.3), (0.36, 0.3))]
    if symbol == "profile_line":
        return [("arc", (cx, cy - 0.15 * s), r, 0.0, 180.0)]
    if symbol == "profile_surface":
        return [("arc", (cx, cy - 0.15 * s), r, 0.0, 180.0), L((-0.3, -0.15), (0.3, -0.15))]
    if symbol == "perpendicularity":
        return [L((-0.32, -0.3), (0.32, -0.3)), L((0, -0.3), (0, 0.34))]
    if symbol == "parallelism":
        return [L((-0.3, -0.3), (-0.05, 0.32)), L((0.05, -0.3), (0.3, 0.32))]
    if symbol == "angularity":
        return [L((-0.34, -0.28), (0.34, -0.28)), L((-0.34, -0.28), (0.3, 0.3))]
    if symbol == "concentricity":
        return [("circle", (cx, cy), 0.14 * s, False), ("circle", (cx, cy), 0.32 * s, False)]
    if symbol == "symmetry":
        return [L((-0.36, 0), (0.36, 0)), L((-0.22, 0.2), (0.22, 0.2)), L((-0.22, -0.2), (0.22, -0.2))]
    if symbol in ("runout", "total_runout"):
        tip = (cx + 0.26 * s, cy + 0.34 * s)
        tail = (cx - 0.14 * s, cy - 0.3 * s)
        out = [("line", tail, tip, "thin"), _arrow(tip, tail, 0.3 * s)]
        if symbol == "total_runout":
            tip2 = (tip[0] - 0.3 * s, tip[1])
            tail2 = (tail[0] - 0.3 * s, tail[1])
            out += [("line", tail2, tip2, "thin"), _arrow(tip2, tail2, 0.3 * s), ("line", tail2, tail, "thin")]
        return out
    raise ValueError(symbol)


def fcf_cells(ann: dict, th: float, width=_approx_width) -> list:
    """[(x0, y0, x1, y1, kind, text)] of a feature control frame whose left middle is at
    ann['sheet_at']; kind is 'symbol' or 'text'."""
    h = 0.75 * th
    H = 2.0 * h
    x, y = ann["sheet_at"]
    y0, y1 = y - H / 2, y + H / 2
    cells = [(x, y0, x + H, y1, "symbol", ann["symbol"])]
    x += H
    rows = label(None, ann)
    for k, text in enumerate(rows):
        w = max(H, width(text, h) + 1.2 * h) if k == 0 else H
        cells.append((x, y0, x + w, y1, "text", text))
        x += w
    return cells


def primitives(session, sheet, ann: dict, th: float, width=_approx_width) -> list:
    """The primitives of one symbol annotation, or [] for other annotation types."""
    t = ann["type"]
    h = 0.75 * th
    arrow = 0.9 * th
    out = []
    if t == "fcf":
        cells = fcf_cells(ann, th, width)
        for x0, y0, x1, y1, kind, text in cells:
            out.append(("poly", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True, False))
            if kind == "symbol":
                out += characteristic(text, (x0 + x1) / 2, (y0 + y1) / 2, y1 - y0)
            else:
                out.append(("text", text, (x0 + x1) / 2, (y0 + y1) / 2, h, "center", 0.0))
        target = _target(sheet, ann)
        if target is not None:
            x0, y0, _x1, y1, _k, _t = cells[0]
            xe, ye1 = cells[-1][2], cells[-1][3]
            # leave from whichever end of the frame faces the feature, with a short shoulder
            left = target[0] <= (x0 + xe) / 2
            start = (x0, (y0 + y1) / 2) if left else (xe, (y0 + ye1) / 2)
            bend = (start[0] + (-1.2 if left else 1.2) * th, start[1])
            out += [("line", start, bend, "thin"), ("line", bend, target, "thin"), _arrow(target, bend, arrow)]
        return out
    if t == "datum":
        x, y = ann["sheet_at"]
        s = 1.9 * h
        out.append(("poly", [(x - s / 2, y - s / 2), (x + s / 2, y - s / 2), (x + s / 2, y + s / 2),
                             (x - s / 2, y + s / 2)], True, False))
        out.append(("text", ann["text"], x, y, h, "center", 0.0))
        target = _target(sheet, ann)
        if target is not None:
            vx, vy = target[0] - x, target[1] - y
            n = math.hypot(vx, vy) or 1.0
            ux, uy = vx / n, vy / n
            k = 0.5 * s / max(abs(ux), abs(uy), 1e-9)          # leave the box at its edge
            start = (x + ux * k, y + uy * k)
            tri = 0.9 * th
            base_mid = target
            apex = (base_mid[0] - ux * tri, base_mid[1] - uy * tri)
            w = 0.58 * tri
            out += [("line", start, apex, "thin"),
                    ("poly", [apex, (base_mid[0] - uy * w, base_mid[1] + ux * w),
                              (base_mid[0] + uy * w, base_mid[1] - ux * w)], True, True)]
        return out
    if t == "finish":
        view = _view(sheet, ann)
        if view is None:
            return []
        px, py = to_paper(view, *ann["point"])
        cot60 = 1 / math.tan(math.radians(60))
        short = (px - 1.5 * h * cot60, py + 1.5 * h)              # the short arm, up-left
        long_ = (px + 3.2 * h * cot60, py + 3.2 * h)              # the long arm, up-right
        out += [("line", (px, py), short, "thin"), ("line", (px, py), long_, "thin")]
        if ann.get("removal", True):
            out.append(("line", short, (px + (px - short[0]), short[1]), "thin"))   # bar: material removed
        if ann.get("text"):
            top_y = long_[1]
            out.append(("line", long_, (long_[0] + width(ann["text"], h) + 0.6 * h, top_y), "thin"))
            out.append(("text", ann["text"], long_[0] + 0.3 * h, top_y + 0.9 * h, h, "left", 0.0))
        return out
    if t == "ordinate":
        view = _view(sheet, ann)
        if view is None:
            return []
        x0, y0, x1, y1 = session.view_bounds_paper(view)
        rows = label(session.drawing, ann)
        pts = [ann["origin"], *ann["points"]]
        gap = 0.4 * th
        if ann["axis"] == "x":
            o = to_paper(view, *ann["origin"])
            # the row of values goes where it was put, else on the zero's side (below clears the caption)
            level = ann.get("level", y1 + 1.5 * th if o[1] > (y0 + y1) / 2 else y0 - 3.4 * th)
            up = 1.0 if level >= (y0 + y1) / 2 else -1.0
            for q, text in zip(pts, rows):
                p = to_paper(view, *q)
                out.append(("line", (p[0], p[1] + up * gap), (p[0], level), "thin"))
                out.append(("text", text, p[0], level + up * (0.3 * h + width(text, h) / 2), h, "center", 90.0))
        else:
            o = to_paper(view, *ann["origin"])
            level = ann.get("level", x1 + 1.5 * th if o[0] > (x0 + x1) / 2 else x0 - 1.5 * th)
            right = level >= (x0 + x1) / 2
            for q, text in zip(pts, rows):
                p = to_paper(view, *q)
                out.append(("line", (p[0] + (gap if right else -gap), p[1]), (level, p[1]), "thin"))
                out.append(("text", text, level + (0.3 if right else -0.3) * h, p[1], h,
                            "left" if right else "right", 0.0))
        return out
    if t == "centerline":
        view = _view(sheet, ann)
        if view is None:
            return []
        a1, a2 = (to_paper(view, *q) for q in ann["l1"])
        b1, b2 = (to_paper(view, *q) for q in ann["l2"])
        ux, uy = a2[0] - a1[0], a2[1] - a1[1]
        n = math.hypot(ux, uy) or 1.0
        ux, uy = ux / n, uy / n
        # the line midway between the two, spanning both and running a little past
        if (b2[0] - b1[0]) * ux + (b2[1] - b1[1]) * uy < 0:
            b1, b2 = b2, b1
        m1 = ((a1[0] + b1[0]) / 2, (a1[1] + b1[1]) / 2)
        ts = [((q[0] - m1[0]) * ux + (q[1] - m1[1]) * uy) for q in (a1, a2, b1, b2)]
        lo, hi = min(ts) - 0.8 * th, max(ts) + 0.8 * th
        out.append(("line", (m1[0] + ux * lo, m1[1] + uy * lo), (m1[0] + ux * hi, m1[1] + uy * hi), "center"))
        return out
    return []


SYMBOL_TYPES = ("fcf", "datum", "finish", "ordinate", "centerline")
