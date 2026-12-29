# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""2D drawings (drafts) made from a part: sheets, views, dimensions and callouts.

A drawing is its own file (.fcdrw, JSON) that refers to a part file (.fcad, or
STEP/IGES/STL). It holds sheets; a sheet has a size, a title block, views and
annotations.

- A view is a hidden-line projection of the part in one direction (front, back,
  top, bottom, right, left, iso) at a scale. Its geometry is not stored: it is
  projected again from the part whenever the drawing is opened or refreshed, so
  the drawing follows the part. `origin` is where the part's origin lands on the
  paper, so an edit to the part does not shift what was already there.
- Coordinates: paper in millimetres from the sheet's lower left corner (y up);
  view geometry in the part's millimetres in the view's own x/y.
- Annotations measure view geometry. A dimension remembers the points it was
  snapped to (in view coordinates); on refresh each point snaps again to the
  nearest end, midpoint or centre within a small distance, so a dimension follows
  an edited part. One that has nothing left to hold is kept and shown as
  detached (red) rather than silently dropped.

Values are always measured from the projection (true size in orthographic views);
dimensions are refused in the isometric view, where lengths are foreshortened.
"""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass, field

from forgecad.core.errors import ForgeCadError

FORMAT = "forgecad-drawing"
VERSION = 1
SNAP = 1e-3            # mm: how far a remembered point may be from geometry to re-attach

# landscape sizes in mm
SHEETS = {
    "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8), "D": (863.6, 558.8), "E": (1117.6, 863.6),
    "A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0), "A1": (841.0, 594.0), "A0": (1189.0, 841.0),
}
TEXT_HEIGHT = {"A": 3.0, "A4": 3.0, "B": 3.2, "A3": 3.2, "C": 3.8, "A2": 3.8, "D": 4.5, "A1": 4.5, "E": 5.5, "A0": 5.5}
SCALES = [20, 10, 5, 4, 2, 1, 0.5, 0.25, 0.2, 0.1, 0.05, 0.02, 0.01]     # standard drawing scales
ORTHO = ("front", "back", "top", "bottom", "right", "left")
VIEW_NAMES = {"front": "FRONT", "back": "BACK", "top": "TOP", "bottom": "BOTTOM", "right": "RIGHT",
              "left": "LEFT", "iso": "ISOMETRIC"}

# thread callouts offered for holes (inch and metric, coarse and the common fine ones)
THREADS = ["0-80 UNF", "2-56 UNC", "4-40 UNC", "6-32 UNC", "6-40 UNF", "8-32 UNC", "8-36 UNF", "10-24 UNC",
           "10-32 UNF", "1/4-20 UNC", "1/4-28 UNF", "5/16-18 UNC", "5/16-24 UNF", "3/8-16 UNC", "3/8-24 UNF",
           "1/2-13 UNC", "1/2-20 UNF", "1/2-28 UNEF", "5/8-24 UNEF", "M2x0.4", "M2.5x0.45", "M3x0.5", "M4x0.7",
           "M5x0.8", "M6x1", "M8x1.25", "M10x1.5", "M12x1.75", "M14x1.5", "M16x2"]


# geometric tolerance characteristics (ASME Y14.5 / ISO 1101), drawn as ForgeCAD's own symbols
GDT = {"position": "Position", "flatness": "Flatness", "straightness": "Straightness",
       "circularity": "Circularity", "cylindricity": "Cylindricity", "profile_line": "Profile of a line",
       "profile_surface": "Profile of a surface", "perpendicularity": "Perpendicularity",
       "parallelism": "Parallelism", "angularity": "Angularity", "concentricity": "Concentricity",
       "symmetry": "Symmetry", "runout": "Circular runout", "total_runout": "Total runout"}
GDT_NEEDS_DATUM = {"position", "perpendicularity", "parallelism", "angularity", "concentricity", "symmetry",
                   "runout", "total_runout"}


class DrawingError(ForgeCadError):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:8]


@dataclass
class View:
    id: str
    orient: str
    scale: float
    origin: list                       # paper position of the part's origin (mm)
    hidden: bool = True                # draw hidden lines dashed
    label: str = ""                    # caption under the view; "" = name and scale
    kind: str = "standard"             # standard | section | detail
    ref: dict = field(default_factory=dict)
    # standard: {"breakouts": [{"boundary": [[x, y]...] (view coordinates), "depth" (mm along the line of
    #            sight from the origin, toward the viewer)}]} broken-out sections cut into the view
    # section: {"parent", "p1", "p2" (cutting line in the parent's view coordinates), "flip", "letter"}
    # detail:  {"parent", "center", "radius" (in the parent's view coordinates), "letter"}


@dataclass
class Sheet:
    id: str
    name: str
    size: str = "D"
    views: list = field(default_factory=list)
    annotations: list = field(default_factory=list)   # dicts, see module notes


@dataclass
class Style:
    units: str = "inch"                # "inch" or "mm"
    decimals: int = 3
    leading_zero: bool = False         # .320 (inch practice) or 0.320
    text_height: float = 0.0           # mm on paper; 0 = by sheet size


@dataclass
class TitleBlock:
    title: str = ""
    drawing_number: str = ""
    revision: str = ""
    drawn_by: str = ""
    drawn_date: str = ""
    checked_by: str = ""
    eng_approval: str = ""
    mgr_approval: str = ""
    company: str = ""
    material: str = ""
    finish: str = ""
    tolerances: str = ""               # "" = from the units: ANGLES ±X.X° / 2 PL ±X.XX 3 PL ±X.XXX
    revisions: list = field(default_factory=list)      # [[rev, description, date, approved]]


@dataclass
class Drawing:
    part: str                          # part file, relative to the drawing file
    sheets: list = field(default_factory=list)
    style: Style = field(default_factory=Style)
    title: TitleBlock = field(default_factory=TitleBlock)
    path: str = ""

    def sheet(self, sheet_id: str) -> Sheet:
        for s in self.sheets:
            if s.id == sheet_id:
                return s
        raise DrawingError(f"There is no sheet '{sheet_id}'.")

    def find_view(self, view_id: str) -> tuple[Sheet, View]:
        for s in self.sheets:
            for v in s.views:
                if v.id == view_id:
                    return s, v
        raise DrawingError(f"There is no view '{view_id}'.")

    def add_sheet(self, size: str | None = None) -> Sheet:
        size = size or (self.sheets[-1].size if self.sheets else "D")
        if size not in SHEETS:
            raise DrawingError(f"Unknown sheet size '{size}'. Use one of {', '.join(SHEETS)}.")
        s = Sheet(new_id(), f"Sheet {len(self.sheets) + 1}", size)
        self.sheets.append(s)
        return s

    def part_path(self) -> str:
        if os.path.isabs(self.part) or not self.path:
            return self.part
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), self.part)


# ---- paper layout ---------------------------------------------------------------------------
def margin(size: str) -> float:
    return 10.0 if SHEETS[size][0] < 500 else 15.0


def text_height(drawing: Drawing, sheet: Sheet) -> float:
    return drawing.style.text_height or TEXT_HEIGHT[sheet.size]


def title_block_rect(drawing: Drawing, sheet: Sheet) -> tuple[float, float, float, float]:
    """(x, y, w, h) of the title block, lower right inside the border."""
    W, _H = SHEETS[sheet.size]
    th = text_height(drawing, sheet)
    w, h = 46 * th, 15 * th
    m = margin(sheet.size)
    return (W - m - w, m, w, h)


def drawing_area(drawing: Drawing, sheet: Sheet) -> tuple[float, float, float, float]:
    """Where views go: inside the border, above the title block."""
    W, H = SHEETS[sheet.size]
    m = margin(sheet.size)
    _x, _y, _w, h = title_block_rect(drawing, sheet)
    return (m, m + h, W - 2 * m, H - 2 * m - h)


def choose_scale(extent_w: float, extent_h: float, box_w: float, box_h: float, fill: float = 0.8) -> float:
    for s in SCALES:
        if extent_w * s <= fill * box_w and extent_h * s <= fill * box_h:
            return s
    return SCALES[-1]


def scale_text(s: float) -> str:
    if s >= 1:
        return f"{s:g}:1"
    return f"1:{1 / s:g}"


# ---- units --------------------------------------------------------------------------------
def fmt(drawing: Drawing, mm: float) -> str:
    st = drawing.style
    value = mm / 25.4 if st.units == "inch" else mm
    text = f"{value:.{st.decimals}f}"
    if not st.leading_zero and text.startswith("0.") and st.decimals > 0:
        text = text[1:]
    elif not st.leading_zero and text.startswith("-0."):
        text = "-" + text[2:]
    return text


def default_tolerances(drawing: Drawing) -> list[str]:
    st = drawing.style
    unit = "INCHES" if st.units == "inch" else "MILLIMETRES"
    if st.units == "inch":
        tol = ["ANGLES ±0.5°", "2 PL ±.01   3 PL ±.005"]
    else:
        tol = ["ANGLES ±0.5°", "1 PL ±0.2   2 PL ±0.05"]
    return [f"DIMENSIONS ARE IN {unit}", *tol]


# ---- view geometry -------------------------------------------------------------------------
@dataclass
class ViewGeometry:
    visible: list
    hidden: list
    bounds: tuple                  # xmin, ymin, xmax, ymax in view coordinates
    points: list                   # snap points [(x, y, kind)] kind: end, mid, centre, quad
    circles: list                  # [(cx, cy, r, full)] circles and arcs (full=False for arcs)
    hatch: list = field(default_factory=list)     # section: cut-face outlines to hatch
    clip: tuple | None = None                     # detail: (cx, cy, r) shown of the parent

    def lines(self) -> list:
        return [e for e in self.visible + self.hidden if e[0] == "line"]


def _bounds(entities) -> tuple:
    from forgecad.exchange.drawing import bounds
    return bounds(entities)


def view_geometry(visible: list, hidden: list) -> ViewGeometry:
    points, circles = [], []
    for e in visible + hidden:
        kind = e[0]
        if kind == "line":
            (x1, y1), (x2, y2) = e[1], e[2]
            points += [(x1, y1, "end"), (x2, y2, "end"), ((x1 + x2) / 2, (y1 + y2) / 2, "mid")]
        elif kind == "circle":
            (cx, cy), r = e[1], e[2]
            points += [(cx, cy, "centre")] + [(cx + r * dx, cy + r * dy, "quad")
                                              for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1))]
            circles.append((cx, cy, r, True))
        elif kind == "arc":
            (cx, cy), r, a0, a1 = e[1], e[2], math.radians(e[3]), math.radians(e[4])
            sweep = (a1 - a0) % (2 * math.pi) or 2 * math.pi
            am = a0 + sweep / 2
            points += [(cx, cy, "centre"), (cx + r * math.cos(a0), cy + r * math.sin(a0), "end"),
                       (cx + r * math.cos(a1), cy + r * math.sin(a1), "end"),
                       (cx + r * math.cos(am), cy + r * math.sin(am), "mid")]
            circles.append((cx, cy, r, False))
        elif kind == "poly":
            pts = e[1]
            points += [(pts[0][0], pts[0][1], "end"), (pts[-1][0], pts[-1][1], "end")]
    # arcs that together go all the way round (halves of a hole, one may be hidden) count
    # as a full circle for snapping and callouts
    arcs = []
    for e in visible + hidden:
        if e[0] == "arc":
            arcs.append((e[1][0], e[1][1], e[2], ((e[4] - e[3]) % 360.0) or 360.0))
    used = [False] * len(arcs)
    for i, (cx, cy, r, _sw) in enumerate(arcs):
        if used[i]:
            continue
        group = [j for j in range(len(arcs)) if not used[j] and abs(arcs[j][2] - r) <= 1e-3
                 and math.hypot(arcs[j][0] - cx, arcs[j][1] - cy) <= 1e-3]
        if sum(arcs[j][3] for j in group) >= 359.9:
            for j in group:
                used[j] = True
            if not any(c[3] and abs(c[2] - r) <= 1e-3 and math.hypot(c[0] - cx, c[1] - cy) <= 1e-3 for c in circles):
                circles.append((cx, cy, r, True))
    # one point per place (the first kind found there wins, ends before mids)
    seen, unique = set(), []
    for x, y, k in points:
        key = (round(x, 6), round(y, 6))
        if key not in seen:
            seen.add(key)
            unique.append((x, y, k))
    return ViewGeometry(visible, hidden, _bounds(visible + hidden) if visible else (0, 0, 0, 0), unique, circles)


def nearest_point(geom: ViewGeometry, x: float, y: float, reach: float):
    best, best_d = None, reach
    for px, py, k in geom.points:
        d = math.hypot(px - x, py - y)
        if d <= best_d:
            best, best_d = (px, py, k), d
    return best


def nearest_line(geom: ViewGeometry, x: float, y: float, reach: float):
    """The straight edge passing nearest (x, y): ((x1, y1), (x2, y2)) or None."""
    best, best_d = None, reach
    for e in geom.lines():
        (x1, y1), (x2, y2) = e[1], e[2]
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        if L2 < 1e-18:
            continue
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / L2))
        d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
        if d <= best_d:
            best, best_d = ((x1, y1), (x2, y2)), d
    return best


def angle_parts(ann: dict):
    """(vertex, unit direction 1, unit direction 2, degrees) of an angle dimension: the
    sector between the two lines that holds the dimension's placement."""
    (a1, b1), (a2, b2) = ann["l1"], ann["l2"]
    d1 = (b1[0] - a1[0], b1[1] - a1[1])
    d2 = (b2[0] - a2[0], b2[1] - a2[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    n1, n2 = math.hypot(*d1), math.hypot(*d2)
    if abs(den) < 1e-12 * n1 * n2:
        raise DrawingError("Those lines are parallel: no angle between them.")
    t = ((a2[0] - a1[0]) * d2[1] - (a2[1] - a1[1]) * d2[0]) / den
    v = (a1[0] + t * d1[0], a1[1] + t * d1[1])
    u1, u2 = (d1[0] / n1, d1[1] / n1), (d2[0] / n2, d2[1] / n2)
    at = ann["at"]
    w = (at[0] - v[0], at[1] - v[1])
    if w[0] * u1[0] + w[1] * u1[1] < 0:
        u1 = (-u1[0], -u1[1])
    if w[0] * u2[0] + w[1] * u2[1] < 0:
        u2 = (-u2[0], -u2[1])
    deg = math.degrees(math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))))
    return v, u1, u2, deg


def nearest_circle(geom: ViewGeometry, x: float, y: float, reach: float):
    """The circle or arc whose curve passes nearest (x, y)."""
    best, best_d = None, reach
    for cx, cy, r, full in geom.circles:
        d = abs(math.hypot(x - cx, y - cy) - r)
        if d <= best_d:
            best, best_d = (cx, cy, r, full), d
    return best


def to_paper(view: View, x: float, y: float) -> tuple[float, float]:
    return view.origin[0] + x * view.scale, view.origin[1] + y * view.scale


def to_view(view: View, px: float, py: float) -> tuple[float, float]:
    return (px - view.origin[0]) / view.scale, (py - view.origin[1]) / view.scale


# ---- annotations ---------------------------------------------------------------------------
DIMENSION_KINDS = ("horizontal", "vertical", "aligned")


def measure(ann: dict) -> float:
    """The value (mm) an annotation shows, from its points."""
    t = ann["type"]
    if t == "linear":
        (x1, y1), (x2, y2) = ann["p1"], ann["p2"]
        if ann["orient"] == "horizontal":
            return abs(x2 - x1)
        if ann["orient"] == "vertical":
            return abs(y2 - y1)
        return math.hypot(x2 - x1, y2 - y1)
    if t == "radius":
        return ann["r"]
    if t in ("diameter", "hole"):
        return 2 * ann["r"]
    if t == "angle":
        return angle_parts(ann)[3]
    return 0.0


def label(drawing: Drawing, ann: dict) -> list[str]:
    """The text lines an annotation shows."""
    t = ann["type"]
    if ann.get("override"):
        return list(ann["override"])
    if t == "linear":
        return [fmt(drawing, measure(ann))]
    if t == "radius":
        return [f"R {fmt(drawing, ann['r'])}"]
    if t == "diameter":
        return [f"Ø {fmt(drawing, 2 * ann['r'])}"]
    if t == "hole":
        lines = []
        count = int(ann.get("count", 1))
        prefix = f"{count}X " if count > 1 else ""
        dia = ann.get("diameter") or 2 * ann["r"]
        if ann.get("thread"):
            lines.append(prefix + ann["thread"] + (" THRU" if ann.get("through") else ""))
            if ann.get("depth") and not ann.get("through"):
                lines[-1] += f" ↧ {fmt(drawing, ann['depth'])}"
            lines.append(f"(Ø {fmt(drawing, dia)} DRILL)")
        else:
            text = prefix + f"Ø {fmt(drawing, dia)}"
            if ann.get("through"):
                text += " THRU"
            elif ann.get("depth"):
                text += f" ↧ {fmt(drawing, ann['depth'])}"
            lines.append(text)
        for stage in ann.get("stages", []):
            lines.append(stage)
        lines += [s for s in ann.get("notes", []) if s]
        return lines
    if t == "angle":
        return [f"{angle_parts(ann)[3]:.1f}°"]
    if t == "ordinate":
        axis = 0 if ann["axis"] == "x" else 1
        o = ann["origin"][axis]
        return ["0"] + [fmt(drawing, p[axis] - o) for p in ann["points"]]
    if t == "fcf":
        tol = ("Ø" if ann.get("dia") else "") + str(ann.get("tol", "")) + \
            ({"M": " (M)", "L": " (L)"}.get(ann.get("mod", ""), ""))
        return [tol, *ann.get("datums", [])]
    if t in ("datum", "finish"):
        return [str(ann.get("text", ""))]
    if t in ("note", "balloon"):
        return [s for s in str(ann.get("text", "")).splitlines()] or [""]
    return []


def edges_at(geom: ViewGeometry, x: float, y: float) -> list:
    """The straight edges meeting at a point: [dx, dy, far x, far y] each (unit direction
    away from the point, and the edge's other end)."""
    out = []
    for e in geom.visible + geom.hidden:
        if e[0] != "line":
            continue
        (x1, y1), (x2, y2) = e[1], e[2]
        for (ax, ay), (bx, by) in (((x1, y1), (x2, y2)), ((x2, y2), (x1, y1))):
            if math.hypot(ax - x, ay - y) <= SNAP:
                L = math.hypot(bx - ax, by - ay)
                if L > SNAP:
                    out.append([(bx - ax) / L, (by - ay) / L, bx, by])
    return out


def _follow(geom: ViewGeometry, context: list):
    """Where a point went when the part changed: along one of its old edges whose far end
    did not move, to that edge's new near end. None when no edge tells."""
    found = []
    for dx, dy, fx, fy in context:
        for e in geom.visible + geom.hidden:
            if e[0] != "line":
                continue
            (x1, y1), (x2, y2) = e[1], e[2]
            for (ax, ay), (bx, by) in (((x1, y1), (x2, y2)), ((x2, y2), (x1, y1))):
                if math.hypot(bx - fx, by - fy) > SNAP:
                    continue
                L = math.hypot(bx - ax, by - ay)
                if L > SNAP and abs((bx - ax) / L - dx) < 1e-6 and abs((by - ay) / L - dy) < 1e-6:
                    found.append((ax, ay))
    if not found:
        return None
    first = found[0]
    if any(math.hypot(p[0] - first[0], p[1] - first[1]) > SNAP for p in found):
        return None                                 # the edges disagree: do not guess
    return first


def resnap(drawing: Drawing, geoms: dict) -> int:
    """Re-attach every annotation to the refreshed view geometry. Returns how many are
    detached (nothing left within SNAP of what they held)."""
    detached = 0
    for sheet in drawing.sheets:
        for ann in sheet.annotations:
            g = geoms.get(ann.get("view"))
            if g is None:
                ann["detached"] = bool(ann.get("view"))
                detached += int(ann["detached"])
                continue
            ok = True
            if ann["type"] == "linear":
                for key in ("p1", "p2"):
                    hit = nearest_point(g, *ann[key], SNAP)
                    if hit is None:
                        moved = _follow(g, ann.get(key + "_edges", []))
                        hit = None if moved is None else nearest_point(g, *moved, SNAP)
                    if hit is None:
                        ok = False
                    else:
                        ann[key] = [hit[0], hit[1]]
                        ann[key + "_edges"] = edges_at(g, hit[0], hit[1])
            elif ann["type"] in ("radius", "diameter", "hole"):
                best = None
                for cx, cy, r, _full in g.circles:      # same centre; the radius may have changed
                    if math.hypot(cx - ann["center"][0], cy - ann["center"][1]) <= SNAP:
                        if best is None or abs(r - ann["r"]) < abs(best[2] - ann["r"]):
                            best = (cx, cy, r)
                if best is None:
                    ok = False
                else:
                    ann["center"], ann["r"] = [best[0], best[1]], best[2]
            elif ann["type"] == "ordinate":
                pts = []
                for q in [ann["origin"], *ann["points"]]:
                    hit = nearest_point(g, *q, SNAP)
                    if hit is None:
                        ok = False
                        break
                    pts.append([hit[0], hit[1]])
                if ok:
                    ann["origin"], ann["points"] = pts[0], pts[1:]
            elif ann["type"] == "finish":
                ok = nearest_line(g, *ann["point"], SNAP) is not None or nearest_point(g, *ann["point"], SNAP) is not None
            elif ann["type"] in ("angle", "centerline"):
                for key in ("l1", "l2"):
                    ends = []
                    for q in ann[key]:
                        hit = nearest_point(g, *q, SNAP)
                        if hit is None:
                            break
                        ends.append([hit[0], hit[1]])
                    if len(ends) == 2:
                        ann[key] = ends
                    else:
                        ok = False
            elif ann.get("leader_view_point") is not None:
                hit = nearest_point(g, *ann["leader_view_point"], SNAP)
                ok = hit is not None or ann.get("leader_free", False)
            ann["detached"] = not ok
            detached += int(not ok)
    return detached


def next_datum(drawing: Drawing) -> str:
    used = {a.get("text") for s in drawing.sheets for a in s.annotations if a["type"] == "datum"}
    return next((c for c in "ABCDEFGHJKLMNPRSTUVWXYZ" if c not in used), "A")


def next_letter(drawing: Drawing) -> str:
    """The next free view letter (A, B, ... skipping I, O and Q, as drafting practice does)."""
    used = {v.ref.get("letter") for s in drawing.sheets for v in s.views if v.kind != "standard"}
    for c in "ABCDEFGHJKLMNPRSTUVWXYZ":
        if c not in used:
            return c
    n = 2
    while True:
        for c in "ABCDEFGHJKLMNPRSTUVWXYZ":
            if c * n not in used:
                return c * n
        n += 1


# ---- generation ----------------------------------------------------------------------------
def new_drawing(part_path: str, drawing_path: str = "", units: str = "inch") -> Drawing:
    rel = part_path
    if drawing_path:
        try:
            rel = os.path.relpath(part_path, os.path.dirname(os.path.abspath(drawing_path)))
        except ValueError:
            rel = os.path.abspath(part_path)
    d = Drawing(rel, path=drawing_path)
    d.style = Style(units, 3 if units == "inch" else 2, units != "inch")
    d.title.title = os.path.splitext(os.path.basename(part_path))[0]
    d.title.drawn_date = time.strftime("%m/%d/%y" if units == "inch" else "%Y-%m-%d")
    return d


def place_views(drawing: Drawing, sheet: Sheet, projections: dict, orients: list, scale: float | None = None) -> list:
    """Put views on a sheet: one view centred, or several in third-angle layout
    (front lower left, top above it, right to its right, iso upper right)."""
    ax, ay, aw, ah = drawing_area(drawing, sheet)
    boxes = {o: _bounds(projections[o][0] + projections[o][1]) for o in orients}
    if len(orients) == 1:
        o = orients[0]
        b = boxes[o]
        s = scale or choose_scale(b[2] - b[0], b[3] - b[1], aw, ah)
        origin = [ax + aw / 2 - (b[0] + b[2]) / 2 * s, ay + ah / 2 - (b[1] + b[3]) / 2 * s]
        v = View(new_id(), o, s, origin, hidden=o != "iso")
        sheet.views.append(v)
        return [v]
    # several: a 2 x 2 grid, front lower left
    cell = {"front": (0, 0), "top": (0, 1), "right": (1, 0), "iso": (1, 1),
            "back": (1, 0), "left": (1, 0), "bottom": (0, 1)}
    if scale is None:
        widths = [boxes[o][2] - boxes[o][0] for o in orients]
        heights = [boxes[o][3] - boxes[o][1] for o in orients]
        scale = choose_scale(max(widths) * 2, max(heights) * 2, aw, ah, 0.75)
    placed = []
    used = set()
    for o in orients:
        c = cell.get(o, (len(used) % 2, len(used) // 2))
        while c in used:
            c = ((c[0] + 1) % 2, c[1] + (c[0] + 1) // 2)
        used.add(c)
        b = boxes[o]
        cx, cy = ax + aw * (0.25 + 0.5 * c[0]), ay + ah * (0.25 + 0.5 * c[1])
        v = View(new_id(), o, scale, [cx - (b[0] + b[2]) / 2 * scale, cy - (b[1] + b[3]) / 2 * scale],
                 hidden=o != "iso")
        sheet.views.append(v)
        placed.append(v)
    return placed


# ---- files ---------------------------------------------------------------------------------
def save_drawing(drawing: Drawing, path: str) -> None:
    data = {"format": FORMAT, "version": VERSION, "part": drawing.part,
            "style": asdict(drawing.style), "title": asdict(drawing.title),
            "sheets": [{"id": s.id, "name": s.name, "size": s.size,
                        "views": [asdict(v) for v in s.views],
                        "annotations": [{k: v for k, v in a.items() if k != "detached"} for a in s.annotations]}
                       for s in drawing.sheets]}
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        os.replace(tmp, path)
    except OSError as exc:
        raise DrawingError(f"Could not save '{path}': {exc.strerror or exc}.") from exc
    drawing.path = path


def load_drawing(path: str) -> Drawing:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise DrawingError(f"'{os.path.basename(path)}' could not be read as a drawing ({exc}).") from None
    if data.get("format") != FORMAT:
        raise DrawingError(f"'{os.path.basename(path)}' is not a ForgeCAD drawing.")
    d = Drawing(data["part"], path=path)
    d.style = Style(**{k: v for k, v in data.get("style", {}).items() if k in Style.__dataclass_fields__})
    d.title = TitleBlock(**{k: v for k, v in data.get("title", {}).items() if k in TitleBlock.__dataclass_fields__})
    for s in data.get("sheets", []):
        if s.get("size") not in SHEETS:
            raise DrawingError(f"Sheet '{s.get('name')}' has an unknown size.")
        sheet = Sheet(s["id"], s["name"], s["size"])
        for v in s.get("views", []):
            if v.get("orient") not in VIEW_NAMES or not float(v.get("scale", 0)) > 0:
                raise DrawingError(f"A view on '{sheet.name}' is not valid.")
            sheet.views.append(View(**{k: v[k] for k in View.__dataclass_fields__ if k in v}))
        sheet.annotations = [dict(a) for a in s.get("annotations", [])]
        d.sheets.append(sheet)
    return d
