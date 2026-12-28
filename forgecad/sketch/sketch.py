# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""2D sketch model: points, lines, arcs and circles in sketch-plane coordinates (mm).

Lines and arcs reference points by id, so shared corners are explicit
topology: drawing a line from the end of another reuses that end point, and
moving the point moves both. Arcs are stored as centre, start and end points,
running counter-clockwise from start to end; the end always lies on the
circle through the start.

Constraints (see constraints.py) are solved after every change that could
violate them. A change that the constraints cannot accommodate is rejected
and the sketch is left exactly as it was.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from forgecad.core.errors import ProfileError
from forgecad.sketch import constraints as cs
from forgecad.sketch.constraints import CONSTRAINT_TYPES, ORIGIN, Constraint

MIN_SIZE = 1e-6      # mm; anything smaller is treated as degenerate
REUSE_TOL = 1e-7     # mm; new end points this close to an existing one reuse it
MIN_SWEEP = 1e-6     # rad
MAX_POLYGON_SIDES = 128


@dataclass
class Point:
    id: str
    x: float
    y: float


@dataclass
class Line:
    id: str
    p1: str
    p2: str


@dataclass
class Arc:
    id: str
    center: str
    start: str
    end: str


@dataclass
class Circle:
    id: str
    center: str
    radius: float


def _finite(*values: float) -> None:
    for v in values:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ProfileError("Sketch coordinates and sizes must be finite numbers.")


class Sketch:
    def __init__(self) -> None:
        self.points: dict[str, Point] = {}
        self.lines: dict[str, Line] = {}
        self.arcs: dict[str, Arc] = {}
        self.circles: dict[str, Circle] = {}
        self.constraints: dict[str, Constraint] = {}
        self.construction: set[str] = set()   # reference geometry, not part of profiles
        self._next = 1

    # --- construction -----------------------------------------------------
    def _new_id(self, prefix: str) -> str:
        new = f"{prefix}{self._next}"
        self._next += 1
        return new

    def _endpoint_ids(self) -> set[str]:
        ids = {p for ln in self.lines.values() for p in (ln.p1, ln.p2)}
        return ids | {p for a in self.arcs.values() for p in (a.start, a.end)}

    def find_point(self, x: float, y: float, tol: float = REUSE_TOL) -> str | None:
        """An existing line/arc end point at (x, y), if any."""
        for pid in self._endpoint_ids():
            p = self.points[pid]
            if math.hypot(p.x - x, p.y - y) <= tol:
                return pid
        return None

    def add_point(self, x: float, y: float, reuse: bool = False) -> str:
        _finite(x, y)
        if reuse:
            found = self.find_point(x, y)
            if found:
                return found
        pid = self._new_id("p")
        self.points[pid] = Point(pid, float(x), float(y))
        return pid

    def add_line_between(self, p1: str, p2: str) -> str:
        if p1 not in self.points or p2 not in self.points:
            raise ProfileError("A line must join two existing sketch points.")
        a, b = self.points[p1], self.points[p2]
        if math.hypot(a.x - b.x, a.y - b.y) < MIN_SIZE:
            raise ProfileError("A line must have a length greater than zero.")
        lid = self._new_id("l")
        self.lines[lid] = Line(lid, p1, p2)
        return lid

    def add_line(self, x1: float, y1: float, x2: float, y2: float, auto_constrain: bool = False) -> str:
        """Add a line. With auto_constrain, an exactly horizontal or vertical line
        gets that constraint (as drawing on the grid implies)."""
        _finite(x1, y1, x2, y2)
        if math.hypot(x1 - x2, y1 - y2) < MIN_SIZE:
            raise ProfileError("A line must have a length greater than zero.")
        lid = self.add_line_between(self.add_point(x1, y1, reuse=True), self.add_point(x2, y2, reuse=True))
        if auto_constrain:
            self.infer_constraints(lid)
        return lid

    INFER_DEG = 3.0     # how close to horizontal, vertical, square or parallel counts

    def infer_constraints(self, line_id: str) -> list[str]:
        """What a drawn line evidently means (like Solid Edge's IntelliSketch): within
        INFER_DEG of horizontal or vertical it becomes exactly that; otherwise square or
        parallel to a line it joins; an end landing on another line or circle stays on it.
        Constraints the sketch already implies are not added. Returns their kinds."""
        ln = self.lines[line_id]
        added: list[str] = []

        def angle_of(lid):
            l2 = self.lines[lid]
            a, b = self.points[l2.p1], self.points[l2.p2]
            return math.degrees(math.atan2(b.y - a.y, b.x - a.x))

        def near(deg, target):
            d = (deg - target) % 180.0
            return min(d, 180.0 - d) <= self.INFER_DEG

        def try_add(kind, refs):
            try:
                self.add_constraint(kind, refs)
            except ProfileError:
                return False          # redundant or conflicting: the sketch already says enough
            added.append(kind)
            return True

        deg = angle_of(line_id)
        if near(deg, 0.0):
            try_add("horizontal", (line_id,))
        elif near(deg, 90.0):
            try_add("vertical", (line_id,))
        else:
            for other in [o for o, l2 in self.lines.items() if o != line_id
                          and {l2.p1, l2.p2} & {ln.p1, ln.p2}]:
                rel = angle_of(other) - deg
                if near(rel, 90.0) and try_add("perpendicular", (line_id, other)):
                    break
                if near(rel, 0.0) and try_add("parallel", (line_id, other)):
                    break
        # an end that lies on another line or circle (not at its ends) stays there
        for pid in (ln.p1, ln.p2):
            p = self.points[pid]
            if sum(1 for l2 in self.lines.values() if pid in (l2.p1, l2.p2)) > 1:
                continue
            for other, l2 in self.lines.items():
                if other == line_id or pid in (l2.p1, l2.p2):
                    continue
                a, b = self.points[l2.p1], self.points[l2.p2]
                t = _project_t((a.x, a.y), (b.x, b.y), (p.x, p.y))
                foot = (a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)
                if 1e-6 < t < 1 - 1e-6 and math.dist(foot, (p.x, p.y)) < 1e-6:
                    try_add("point_on_line", (pid, other))
                    break
            else:
                for cid, c in list(self.circles.items()) + list(self.arcs.items()):
                    centre = self.points[c.center]
                    r = c.radius if cid in self.circles else math.dist(
                        (centre.x, centre.y), (self.points[c.start].x, self.points[c.start].y))
                    if pid not in (getattr(c, "start", None), getattr(c, "end", None)) and abs(
                            math.dist((centre.x, centre.y), (p.x, p.y)) - r) < 1e-6:
                        try_add("point_on_circle", (pid, cid))
                        break
        return added

    def mirror(self, entity_ids, axis_id: str) -> list[str]:
        """Mirrored copies of lines, arcs and circles across line `axis_id` (which can be
        construction geometry). Points on the axis are shared, so a half profile
        mirrored becomes one closed outline. Returns the new ids."""
        if axis_id not in self.lines:
            raise ProfileError("Mirror needs a line to mirror across.")
        a, b = self.points[self.lines[axis_id].p1], self.points[self.lines[axis_id].p2]
        dx, dy = b.x - a.x, b.y - a.y
        length2 = dx * dx + dy * dy

        def m(x, y):
            t = ((x - a.x) * dx + (y - a.y) * dy) / length2
            fx, fy = a.x + dx * t, a.y + dy * t
            return 2 * fx - x, 2 * fy - y

        snapshot = self.to_dict()
        out: list[str] = []
        try:
            for eid in entity_ids:
                if eid == axis_id:
                    continue
                if eid in self.lines:
                    ln = self.lines[eid]
                    p, q = self.points[ln.p1], self.points[ln.p2]
                    out.append(self.add_line(*m(p.x, p.y), *m(q.x, q.y)))
                elif eid in self.circles:
                    c = self.circles[eid]
                    centre = self.points[c.center]
                    out.append(self.add_circle(*m(centre.x, centre.y), c.radius))
                elif eid in self.arcs:
                    arc = self.arcs[eid]
                    c, s, e = (self.points[i] for i in (arc.center, arc.start, arc.end))
                    # a mirror turns counter-clockwise into clockwise: swap the ends
                    mc = m(c.x, c.y)
                    out.append(self._arc_exact(mc[0], mc[1], m(e.x, e.y), m(s.x, s.y)))
                else:
                    raise ProfileError(f"'{eid}' is not a line, arc or circle of this sketch.")
            self._check_geometry()
        except ProfileError:
            self._restore(snapshot)
            raise
        return out

    def add_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> list[str]:
        """Axis-aligned rectangle from two opposite corners. Returns the 4 line ids."""
        _finite(x1, y1, x2, y2)
        if abs(x2 - x1) < MIN_SIZE or abs(y2 - y1) < MIN_SIZE:
            raise ProfileError("A rectangle needs a width and a height greater than zero.")
        xa, xb = sorted((float(x1), float(x2)))
        ya, yb = sorted((float(y1), float(y2)))
        ids = self._closed_polyline([(xa, ya), (xb, ya), (xb, yb), (xa, yb)])
        for lid, kind in zip(ids, ("horizontal", "vertical", "horizontal", "vertical")):
            self._add_constraint_raw(kind, (lid,))
        return ids

    def add_polygon(self, cx: float, cy: float, vx: float, vy: float, sides: int) -> list[str]:
        """Regular polygon from its centre and one corner. Returns the line ids."""
        _finite(cx, cy, vx, vy)
        if isinstance(sides, bool) or not isinstance(sides, int) or not 3 <= sides <= MAX_POLYGON_SIDES:
            raise ProfileError(f"A polygon needs between 3 and {MAX_POLYGON_SIDES} sides.")
        r = math.hypot(vx - cx, vy - cy)
        if r < MIN_SIZE:
            raise ProfileError("A polygon needs a size greater than zero.")
        a0 = math.atan2(vy - cy, vx - cx)
        corners = [(float(vx), float(vy))] + [
            (cx + r * math.cos(a0 + 2 * math.pi * i / sides), cy + r * math.sin(a0 + 2 * math.pi * i / sides))
            for i in range(1, sides)]
        return self._closed_polyline(corners)

    def _closed_polyline(self, corners: list[tuple[float, float]]) -> list[str]:
        ids = [self.add_point(x, y, reuse=True) for x, y in corners]
        return [self.add_line_between(ids[i], ids[(i + 1) % len(ids)]) for i in range(len(ids))]

    def add_arc(self, cx: float, cy: float, sx: float, sy: float, ex: float, ey: float) -> str:
        """Arc about (cx, cy), counter-clockwise from (sx, sy) towards (ex, ey).

        The radius comes from the start point; the end point is placed on that
        circle in the direction of (ex, ey).
        """
        _finite(cx, cy, sx, sy, ex, ey)
        r = math.hypot(sx - cx, sy - cy)
        if r < MIN_SIZE:
            raise ProfileError("An arc needs a radius greater than zero.")
        if math.hypot(ex - cx, ey - cy) < MIN_SIZE:
            raise ProfileError("The arc end direction is undefined (end point on the centre).")
        a0 = math.atan2(sy - cy, sx - cx)
        a1 = math.atan2(ey - cy, ex - cx)
        sweep = (a1 - a0) % (2 * math.pi)
        if sweep < MIN_SWEEP or 2 * math.pi - sweep < MIN_SWEEP:
            raise ProfileError("An arc cannot start and end at the same point; use a circle.")
        end = (cx + r * math.cos(a1), cy + r * math.sin(a1))
        start_id = self.add_point(sx, sy, reuse=True)
        end_id = self.add_point(*end, reuse=True)
        aid = self._new_id("a")
        self.arcs[aid] = Arc(aid, self.add_point(cx, cy), start_id, end_id)
        return aid

    def add_arc_3pt(self, x1: float, y1: float, x2: float, y2: float, x3: float, y3: float) -> str:
        """Arc from (x1, y1) through (x2, y2) to (x3, y3)."""
        _finite(x1, y1, x2, y2, x3, y3)
        centre = _circumcentre((x1, y1), (x2, y2), (x3, y3))
        if centre is None:
            raise ProfileError("The three points are in a line; an arc needs them on a curve.")
        cx, cy = centre
        # counter-clockwise from the first point, does the arc pass the middle point
        # before the last? Then it runs first -> last, otherwise last -> first
        a1, a2, a3 = (math.atan2(y - cy, x - cx) for x, y in ((x1, y1), (x2, y2), (x3, y3)))
        through = (a2 - a1) % (2 * math.pi) < (a3 - a1) % (2 * math.pi)
        if through:
            return self._arc_exact(cx, cy, (x1, y1), (x3, y3))
        return self._arc_exact(cx, cy, (x3, y3), (x1, y1))

    def add_tangent_arc(self, from_id: str, x: float, y: float, end: str = "") -> str:
        """Arc that leaves the free end of line or arc `from_id` tangentially and ends at
        (x, y). `end` ("start"/"end" point id or "") picks which end when both are free.
        A tangent constraint keeps the two smooth."""
        _finite(x, y)
        point_id, direction = self._free_end_direction(from_id, end)
        p = self.points[point_id]
        nx, ny = -direction[1], direction[0]              # left of the direction of travel
        dx, dy = x - p.x, y - p.y
        along = nx * dx + ny * dy
        if abs(along) < MIN_SIZE * 1e-3 or math.hypot(dx, dy) < MIN_SIZE:
            raise ProfileError("The arc end lies straight ahead; use a line there.")
        s = (dx * dx + dy * dy) / (2 * along)
        cx, cy = p.x + nx * s, p.y + ny * s
        snapshot = self.to_dict()
        try:
            end_id = self.add_point(x, y, reuse=True)
            aid = self._new_id("a")
            centre = self.add_point(cx, cy)
            # s > 0: the centre is on the left, the arc turns left (counter-clockwise)
            self.arcs[aid] = Arc(aid, centre, point_id, end_id) if s > 0 else Arc(aid, centre, end_id, point_id)
            self._check_geometry()
            try:
                self.add_constraint("tangent", (from_id, aid))
            except ProfileError:
                pass        # already held by other constraints (or redundant): the arc is tangent as drawn
        except ProfileError:
            self._restore(snapshot)
            raise
        return aid

    def _free_end_direction(self, entity_id: str, end: str) -> tuple[str, tuple[float, float]]:
        """(end point id, unit direction of travel leaving the entity there)."""
        if entity_id in self.lines:
            ln = self.lines[entity_id]
            ends = [(ln.p2, ln.p1), (ln.p1, ln.p2)]
        elif entity_id in self.arcs:
            arc = self.arcs[entity_id]
            ends = [(arc.end, None), (arc.start, None)]
        else:
            raise ProfileError("A tangent arc continues from a line or an arc.")
        uses = {pid: 0 for pid in self.points}
        for ln in self.lines.values():
            uses[ln.p1] += 1
            uses[ln.p2] += 1
        for a in self.arcs.values():
            uses[a.start] += 1
            uses[a.end] += 1
        choices = [e for e in ends if (end and e[0] == end) or (not end and uses[e[0]] == 1)]
        if not choices:
            choices = [e for e in ends if not end or e[0] == end]
        if not choices:
            raise ProfileError("That point is not an end of the line or arc.")
        pid, other = choices[0]
        p = self.points[pid]
        if entity_id in self.lines:
            q = self.points[other]
            d = math.hypot(p.x - q.x, p.y - q.y)
            return pid, ((p.x - q.x) / d, (p.y - q.y) / d)
        arc = self.arcs[entity_id]
        c = self.points[arc.center]
        rx, ry = p.x - c.x, p.y - c.y
        r = math.hypot(rx, ry)
        # arcs run counter-clockwise from start to end: leaving the end goes on CCW,
        # leaving the start goes clockwise
        if pid == arc.end:
            return pid, (-ry / r, rx / r)
        return pid, (ry / r, -rx / r)

    def _arc_exact(self, cx, cy, start, end) -> str:
        """Arc with exactly these points (all on one circle), counter-clockwise start -> end."""
        r = math.hypot(start[0] - cx, start[1] - cy)
        if r < MIN_SIZE:
            raise ProfileError("An arc needs a radius greater than zero.")
        aid = self._new_id("a")
        self.arcs[aid] = Arc(aid, self.add_point(cx, cy), self.add_point(*start, reuse=True),
                             self.add_point(*end, reuse=True))
        return aid

    def add_entities(self, entities, construction: bool = False) -> list[str]:
        """Add 2D curves ("line", a, b) | ("circle", c, r) | ("arc", c, r, start deg, end deg,
        counter-clockwise) | ("poly", [points]); shared end points are joined."""
        snapshot = self.to_dict()
        ids: list[str] = []
        try:
            for ent in entities:
                kind = ent[0]
                if kind == "line":
                    if math.dist(ent[1], ent[2]) >= MIN_SIZE:
                        ids.append(self.add_line(*ent[1], *ent[2]))
                elif kind == "circle":
                    ids.append(self.add_circle(ent[1][0], ent[1][1], ent[2]))
                elif kind == "arc":
                    (cx, cy), r, a0, a1 = ent[1], ent[2], math.radians(ent[3]), math.radians(ent[4])
                    ids.append(self._arc_exact(cx, cy, (cx + r * math.cos(a0), cy + r * math.sin(a0)),
                                               (cx + r * math.cos(a1), cy + r * math.sin(a1))))
                elif kind == "poly":
                    pts = ent[1]
                    for a, b in zip(pts, pts[1:]):
                        if math.dist(a, b) >= MIN_SIZE:
                            ids.append(self.add_line(*a, *b))
                else:
                    raise ProfileError(f"Unknown curve '{kind}'.")
            if construction:
                self.construction |= set(ids)
            self._check_geometry()
        except ProfileError:
            self._restore(snapshot)
            raise
        return ids

    # --- trim and extend ----------------------------------------------------
    def trim(self, entity_id: str, x: float, y: float) -> list[str]:
        """Cut away the piece of a line, arc or circle around (x, y) that lies between
        its crossings with other sketch geometry (or its own end). Returns the ids of
        what is left of it (0, 1 or 2 pieces)."""
        _finite(x, y)
        snapshot = self.to_dict()
        try:
            return self._trim(entity_id, x, y)
        except ProfileError:
            self._restore(snapshot)
            raise

    def _trim(self, entity_id: str, x: float, y: float) -> list[str]:
        cuts = self._crossings(entity_id)
        if entity_id in self.lines:
            ln = self.lines[entity_id]
            a, b = self.points[ln.p1], self.points[ln.p2]
            t = _project_t((a.x, a.y), (b.x, b.y), (x, y))
            inner = sorted(c for c in cuts if 1e-9 < c < 1 - 1e-9)
            lo = max([0.0] + [c for c in inner if c < t])
            hi = min([1.0] + [c for c in inner if c > t])
            keep = []
            at = lambda u: (a.x + (b.x - a.x) * u, a.y + (b.y - a.y) * u)  # noqa: E731
            if lo == 0.0 and hi == 1.0:
                self.remove([entity_id])
                return []
            if lo > 0.0:
                pid = self.add_point(*at(lo))
                old_p2, ln.p2 = ln.p2, pid
                keep.append(entity_id)
                if hi < 1.0:
                    keep.append(self.add_line_between(self.add_point(*at(hi)), old_p2))
            else:
                ln.p1 = self.add_point(*at(hi))
                keep.append(entity_id)
            self.remove([])
            self._check_geometry()
            return keep
        if entity_id in self.arcs or entity_id in self.circles:
            if entity_id in self.circles:
                circle = self.circles[entity_id]
                c = self.points[circle.center]
                cx, cy, r, a0, sweep = c.x, c.y, circle.radius, 0.0, 2 * math.pi
            else:
                arc = self.arcs[entity_id]
                c, s, e = self.points[arc.center], self.points[arc.start], self.points[arc.end]
                cx, cy = c.x, c.y
                r = math.hypot(s.x - cx, s.y - cy)
                a0 = math.atan2(s.y - cy, s.x - cx)
                sweep = (math.atan2(e.y - cy, e.x - cx) - a0) % (2 * math.pi)
            u = ((math.atan2(y - cy, x - cx) - a0) % (2 * math.pi))
            inner = sorted(cu for cu in cuts if 1e-9 < cu < sweep - 1e-9)
            full = entity_id in self.circles
            if full:
                inner = sorted({round(cu % (2 * math.pi), 12) for cu in cuts})
                if len(inner) < 2:
                    raise ProfileError("Trimming a circle needs at least two crossings with other geometry.")
                ring = inner + [inner[0] + 2 * math.pi]
                uu = u if u >= inner[0] else u + 2 * math.pi
                lo = max(cu for cu in ring if cu <= uu)
                hi = min(cu for cu in ring if cu > uu)
                # the rest of the circle becomes an arc from hi round to lo
                pt = lambda ang: (cx + r * math.cos(a0 + ang), cy + r * math.sin(a0 + ang))  # noqa: E731
                del self.circles[entity_id]
                aid = self._arc_exact(cx, cy, pt(hi), pt(lo))
                self.remove([])
                self._check_geometry()
                return [aid]
            lo = max([0.0] + [cu for cu in inner if cu < u])
            hi = min([sweep] + [cu for cu in inner if cu > u])
            pt = lambda ang: (cx + r * math.cos(a0 + ang), cy + r * math.sin(a0 + ang))  # noqa: E731
            if lo == 0.0 and hi == sweep:
                self.remove([entity_id])
                return []
            keep = []
            arc = self.arcs[entity_id]
            if lo > 0.0:
                old_end, arc.end = arc.end, self.add_point(*pt(lo))
                keep.append(entity_id)
                if hi < sweep:
                    nid = self._new_id("a")
                    self.arcs[nid] = Arc(nid, arc.center, self.add_point(*pt(hi)), old_end)
                    keep.append(nid)
            else:
                arc.start = self.add_point(*pt(hi))
                keep.append(entity_id)
            self.remove([])
            self._check_geometry()
            return keep
        raise ProfileError("Trim works on lines, arcs and circles.")

    def extend(self, line_id: str, end: str = "") -> str:
        """Lengthen a line from one end (its free end, or the point id `end`) to the
        nearest line, arc or circle ahead. Returns the moved end point id."""
        if line_id not in self.lines:
            raise ProfileError("Extend works on lines.")
        snapshot = self.to_dict()
        try:
            pid, direction = self._free_end_direction(line_id, end)
            p = self.points[pid]
            best = None
            for other in list(self.lines) + list(self.arcs) + list(self.circles):
                if other == line_id:
                    continue
                for qx, qy in _hits(self, other, (p.x, p.y), direction):
                    d = (qx - p.x) * direction[0] + (qy - p.y) * direction[1]
                    if d > MIN_SIZE and (best is None or d < best[0]):
                        best = (d, qx, qy)
            if best is None:
                raise ProfileError("Nothing lies ahead of that line end to extend it to.")
            p.x, p.y = best[1], best[2]
            self._check_geometry()
            if self.constraints and not cs.solve_sketch(self):
                raise ProfileError("The constraints do not allow extending that line.")
        except ProfileError:
            self._restore(snapshot)
            raise
        return pid

    def _crossings(self, entity_id: str) -> list[float]:
        """Parameters along the entity where other lines, arcs and circles cross it:
        t in [0, 1] for a line, the angle from the start for an arc or circle."""
        out = []
        for other in list(self.lines) + list(self.arcs) + list(self.circles):
            if other == entity_id or other in self.construction and entity_id not in self.construction:
                continue
            for q in _intersections(self, entity_id, other):
                out.append(_param(self, entity_id, q))
        return out

    def add_circle(self, cx: float, cy: float, radius: float) -> str:
        _finite(cx, cy, radius)
        if radius < MIN_SIZE:
            raise ProfileError("A circle needs a radius greater than zero.")
        cid = self._new_id("c")
        self.circles[cid] = Circle(cid, self.add_point(cx, cy), float(radius))
        return cid

    def add_slot(self, x1: float, y1: float, x2: float, y2: float, width: float) -> list[str]:
        """Straight slot between two centre points. Returns [line, arc, line, arc]."""
        _finite(x1, y1, x2, y2, width)
        length = math.hypot(x2 - x1, y2 - y1)
        if length < MIN_SIZE or width < MIN_SIZE:
            raise ProfileError("A slot needs a length and a width greater than zero.")
        r = width / 2
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        nx, ny = -uy, ux                        # left normal
        a1 = (x1 - nx * r, y1 - ny * r)         # right side, start
        a2 = (x2 - nx * r, y2 - ny * r)
        b2 = (x2 + nx * r, y2 + ny * r)         # left side, end
        b1 = (x1 + nx * r, y1 + ny * r)
        l1 = self.add_line(*a1, *a2)
        arc2 = self.add_arc(x2, y2, *a2, *b2)   # counter-clockwise round the far end
        l2 = self.add_line(*b2, *b1)
        arc1 = self.add_arc(x1, y1, *b1, *a1)
        return [l1, arc2, l2, arc1]

    def fillet_corner(self, point_id: str, radius: float) -> str:
        """Round the corner where exactly two lines meet. Returns the new arc id."""
        _finite(radius)
        if radius < MIN_SIZE:
            raise ProfileError("A corner fillet needs a radius greater than zero.")
        lines = [ln for ln in self.lines.values() if point_id in (ln.p1, ln.p2)]
        others = [a for a in self.arcs.values() if point_id in (a.start, a.end)]
        if len(lines) != 2 or others:
            raise ProfileError("Select a corner where exactly two lines meet.")
        p = self.points[point_id]
        dirs, lengths = [], []
        for ln in lines:
            far = self.points[ln.p2 if ln.p1 == point_id else ln.p1]
            d = math.hypot(far.x - p.x, far.y - p.y)
            dirs.append(((far.x - p.x) / d, (far.y - p.y) / d))
            lengths.append(d)
        cos_t = max(-1.0, min(1.0, dirs[0][0] * dirs[1][0] + dirs[0][1] * dirs[1][1]))
        theta = math.acos(cos_t)
        if theta < 1e-6 or math.pi - theta < 1e-6:
            raise ProfileError("The two lines are in line with each other; there is no corner to round.")
        t = radius / math.tan(theta / 2)
        if t >= min(lengths) - MIN_SIZE:
            raise ProfileError(f"A {radius:g} mm fillet does not fit: the lines are too short.")
        snapshot = self.to_dict()
        try:
            t1 = (p.x + dirs[0][0] * t, p.y + dirs[0][1] * t)
            t2 = (p.x + dirs[1][0] * t, p.y + dirs[1][1] * t)
            bis = (dirs[0][0] + dirs[1][0], dirs[0][1] + dirs[1][1])
            bl = math.hypot(*bis)
            h = radius / math.sin(theta / 2)
            c = (p.x + bis[0] / bl * h, p.y + bis[1] / bl * h)
            ids = []
            for ln, tp in zip(lines, (t1, t2)):
                pid = self.add_point(*tp)
                if ln.p1 == point_id:
                    ln.p1 = pid
                else:
                    ln.p2 = pid
                ids.append(pid)
            cross = (t1[0] - c[0]) * (t2[1] - c[1]) - (t1[1] - c[1]) * (t2[0] - c[0])
            start, end = (ids[0], ids[1]) if cross > 0 else (ids[1], ids[0])
            aid = self._new_id("a")
            self.arcs[aid] = Arc(aid, self.add_point(*c), start, end)
            self.remove([])                       # drops the corner point and its constraints
            self._check_geometry()
            if self.constraints and not cs.solve_sketch(self):
                raise ProfileError("The constraints do not allow that fillet.")
        except ProfileError:
            self._restore(snapshot)
            raise
        return aid

    # --- editing ----------------------------------------------------------
    def set_circle_radius(self, circle_id: str, radius: float) -> None:
        _finite(radius)
        if circle_id not in self.circles:
            raise ProfileError(f"There is no circle '{circle_id}' in this sketch.")
        if radius < MIN_SIZE:
            raise ProfileError("A circle needs a radius greater than zero.")
        dims = [c for c in self.constraints.values()
                if c.type in ("radius", "diameter") and c.refs == (circle_id,)]
        if dims:   # a dimensioned circle is resized by changing its dimension
            value = radius if dims[0].type == "radius" else 2 * radius
            self.set_constraint_value(dims[0].id, value)
            return
        old = self.circles[circle_id].radius
        self.circles[circle_id].radius = float(radius)
        if self.constraints and not cs.solve_sketch(self):
            self.circles[circle_id].radius = old
            raise ProfileError("The constraints do not allow that size.")

    def set_construction(self, entity_ids, construction: bool = True) -> None:
        ids = list(entity_ids)
        unknown = [e for e in ids if e not in self.lines and e not in self.arcs and e not in self.circles]
        if unknown or not ids:
            raise ProfileError("Select lines, arcs or circles to change. Not found: " + ", ".join(unknown)
                               if unknown else "Select lines, arcs or circles to change.")
        if construction:
            self.construction |= set(ids)
        else:
            self.construction -= set(ids)

    # --- constraints ------------------------------------------------------
    def constraints_list(self) -> list[Constraint]:
        return list(self.constraints.values())

    def _kind_ok(self, kind: str, ref: str) -> bool:
        if kind == "P":
            return ref in self.points or ref == ORIGIN
        if kind == "L":
            return ref in self.lines
        if kind == "C":
            return ref in self.circles or ref in self.arcs
        return ref in self.lines or ref in self.circles or ref in self.arcs

    def _add_constraint_raw(self, ctype: str, refs: tuple[str, ...], value: float | None = None,
                            data: tuple[float, ...] = ()) -> str:
        cid = self._new_id("k")
        self.constraints[cid] = Constraint(cid, ctype, tuple(refs), value, data)
        return cid

    def add_constraint(self, ctype: str, refs, value: float | None = None) -> str:
        """Add a constraint or dimension and solve. All-or-nothing.

        A dimension added without a value keeps the current size. Redundant
        constraints (already implied by others) and conflicting ones are rejected.
        """
        if ctype not in CONSTRAINT_TYPES:
            raise ProfileError(f"Unknown constraint type '{ctype}'.")
        kinds, takes_value, label = CONSTRAINT_TYPES[ctype]
        refs = tuple(str(r) for r in refs)
        if len(refs) != len(kinds) or not all(self._kind_ok(k, r) for k, r in zip(kinds, refs)):
            raise ProfileError(f"{label} needs: " + ", ".join(
                {"P": "a point", "L": "a line", "C": "a circle or arc",
                 "A": "a line, circle or arc"}[k] for k in kinds) + ".")
        if len(set(refs)) != len(refs):
            raise ProfileError(f"{label} needs two different items.")
        if ctype == "tangent" and refs[0] in self.lines and refs[1] in self.lines:
            raise ProfileError("Tangent needs at least one circle or arc.")
        data: tuple[float, ...] = ()
        if ctype == "fix":
            if refs[0] == ORIGIN:
                raise ProfileError("The origin is already fixed.")
            p = self.points[refs[0]]
            data = (p.x, p.y)
        elif ctype == "tangent":
            data = cs.tangent_branch(self, refs)
        if takes_value:
            measured = cs.measure(self, ctype, refs)
            value = measured if value is None else value
            _finite(value)
            value = self._normalise_value(ctype, float(value), measured)
        elif value is not None:
            raise ProfileError(f"{label} does not take a value.")

        snapshot = self.to_dict()
        cid = self._add_constraint_raw(ctype, refs, value, data)
        try:
            if not cs.solve_sketch(self):
                raise ProfileError(f"{label} conflicts with the existing constraints.")
            try:
                self._check_geometry()
            except ProfileError as exc:
                raise ProfileError(f"{label} would collapse the geometry "
                                   f"({str(exc).replace('That move would ', '')})") from None
            if cid in cs.analyze(self).redundant:
                raise ProfileError(f"{label} is already determined by other constraints.")
        except ProfileError:
            self._restore(snapshot)
            raise
        return cid

    @staticmethod
    def _normalise_value(ctype: str, value: float, measured: float) -> float:
        if ctype in ("distance", "length", "radius", "diameter"):
            if value < MIN_SIZE:
                raise ProfileError("A dimension must be greater than zero.")
            return value
        if ctype in ("horizontal_distance", "vertical_distance"):
            # The sign records the direction; keep the current direction.
            return math.copysign(abs(value), measured) if measured != 0 else value
        return value   # angle in degrees, signed

    def set_constraint_value(self, constraint_id: str, value: float) -> None:
        c = self.constraints.get(constraint_id)
        if c is None:
            raise ProfileError(f"There is no constraint '{constraint_id}' in this sketch.")
        if not c.is_dimension:
            raise ProfileError(f"{c.label()} has no value to change.")
        _finite(value)
        snapshot = self.to_dict()
        c.value = self._normalise_value(c.type, float(value), c.value or 0.0)
        try:
            if not cs.solve_sketch(self):
                raise ProfileError(f"The sketch cannot be solved with {c.label()}.")
            try:
                self._check_geometry()
            except ProfileError as exc:
                raise ProfileError(f"{c.label()} would collapse the geometry "
                                   f"({str(exc).replace('That move would ', '')})") from None
        except ProfileError:
            self._restore(snapshot)
            raise

    def _restore(self, data: dict[str, Any]) -> None:
        other = Sketch.from_dict(data)
        self.points, self.lines, self.arcs = other.points, other.lines, other.arcs
        self.circles, self.constraints, self._next = other.circles, other.constraints, other._next
        self.construction = other.construction

    def analysis(self) -> cs.Analysis:
        return cs.analyze(self)

    def move_point(self, point_id: str, x: float, y: float) -> None:
        """Move a point, keeping arcs consistent. All-or-nothing."""
        _finite(x, y)
        if point_id not in self.points:
            raise ProfileError(f"There is no point '{point_id}' in this sketch.")
        saved = {pid: (p.x, p.y) for pid, p in self.points.items()}
        p = self.points[point_id]
        p.x, p.y = float(x), float(y)
        saved_r = {cid: c.radius for cid, c in self.circles.items()}
        try:
            if self.constraints or any(point_id in (a.center, a.start, a.end) for a in self.arcs.values()):
                # Keep the dragged point where it was put if the constraints (and arcs
                # staying round) allow it; otherwise let the solver find the nearest
                # valid position. Other geometry moves as little as possible.
                if not cs.solve_sketch(self, fixed_points={point_id}) and not cs.solve_sketch(self):
                    raise ProfileError("The constraints do not allow that move.")
            self._check_geometry()
        except ProfileError:
            for pid, (px, py) in saved.items():
                self.points[pid].x, self.points[pid].y = px, py
            for cid, r in saved_r.items():
                self.circles[cid].radius = r
            raise

    def _check_geometry(self) -> None:
        for ln in self.lines.values():
            a, b = self.points[ln.p1], self.points[ln.p2]
            if math.hypot(a.x - b.x, a.y - b.y) < MIN_SIZE:
                raise ProfileError(f"That move would give line {ln.id} zero length.")
        for arc in self.arcs.values():
            c, s, e = self.points[arc.center], self.points[arc.start], self.points[arc.end]
            r = math.hypot(s.x - c.x, s.y - c.y)
            if r < MIN_SIZE or abs(math.hypot(e.x - c.x, e.y - c.y) - r) > 1e-9 * max(1.0, r):
                raise ProfileError(f"That move would break arc {arc.id} (its ends would no longer "
                                   "lie on one circle).")
            if math.hypot(s.x - e.x, s.y - e.y) < MIN_SIZE:
                raise ProfileError(f"That move would close arc {arc.id} onto itself.")

    def remove(self, entity_ids: Iterable[str]) -> int:
        """Remove lines/arcs/circles/constraints by id, drop points nothing uses and
        constraints that refer to removed items. Returns count removed."""
        removed = 0
        for eid in entity_ids:
            groups = (self.lines, self.arcs, self.circles, self.constraints)
            if any(group.pop(eid, None) is not None for group in groups):
                removed += 1
        used = self._endpoint_ids() | {c.center for c in self.circles.values()}
        used |= {a.center for a in self.arcs.values()}
        for pid in [p for p in self.points if p not in used]:
            del self.points[pid]
        self.construction &= set(self.lines) | set(self.arcs) | set(self.circles)
        alive = set(self.points) | set(self.lines) | set(self.arcs) | set(self.circles) | {ORIGIN}
        for cid in [c.id for c in self.constraints.values() if not set(c.refs) <= alive]:
            del self.constraints[cid]
        return removed

    # --- queries ----------------------------------------------------------
    def is_empty(self) -> bool:
        return not self.lines and not self.circles and not self.arcs

    def has_profile_geometry(self) -> bool:
        return bool((set(self.lines) | set(self.arcs) | set(self.circles)) - self.construction)

    def entity_ids(self) -> set[str]:
        return set(self.lines) | set(self.arcs) | set(self.circles) | set(self.constraints)

    def segments(self) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        out = []
        for ln in self.lines.values():
            a, b = self.points[ln.p1], self.points[ln.p2]
            out.append(((a.x, a.y), (b.x, b.y)))
        return out

    def arc_tuples(self) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
        """(centre, start, end) of every arc, counter-clockwise from start to end."""
        out = []
        for a in self.arcs.values():
            c, s, e = self.points[a.center], self.points[a.start], self.points[a.end]
            out.append(((c.x, c.y), (s.x, s.y), (e.x, e.y)))
        return out

    def circle_tuples(self) -> list[tuple[float, float, float]]:
        return [(self.points[c.center].x, self.points[c.center].y, c.radius)
                for c in self.circles.values()]

    def degrees_of_freedom(self) -> int:
        """Remaining degrees of freedom after constraints (-1 if over-constrained)."""
        return cs.analyze(self).dof

    def constraint_status(self) -> str:
        if self.is_empty():
            return "Empty sketch"
        return cs.analyze(self).describe()

    # --- persistence ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "next_id": self._next,
            "points": [[p.id, p.x, p.y] for p in self.points.values()],
            "lines": [[ln.id, ln.p1, ln.p2] for ln in self.lines.values()],
            "arcs": [[a.id, a.center, a.start, a.end] for a in self.arcs.values()],
            "circles": [[c.id, c.center, c.radius] for c in self.circles.values()],
            "constraints": [c.to_list() for c in self.constraints.values()],
            "construction": sorted(self.construction),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Sketch":
        sk = cls()
        try:
            for pid, x, y in data.get("points", []):
                _finite(x, y)
                sk.points[str(pid)] = Point(str(pid), float(x), float(y))
            for lid, p1, p2 in data.get("lines", []):
                if p1 not in sk.points or p2 not in sk.points:
                    raise ProfileError(f"Sketch line {lid} refers to a missing point.")
                sk.lines[str(lid)] = Line(str(lid), str(p1), str(p2))
            for aid, center, start, end in data.get("arcs", []):
                if not all(p in sk.points for p in (center, start, end)):
                    raise ProfileError(f"Sketch arc {aid} refers to a missing point.")
                sk.arcs[str(aid)] = Arc(str(aid), str(center), str(start), str(end))
            for cid, center, radius in data.get("circles", []):
                _finite(radius)
                if center not in sk.points or radius < MIN_SIZE:
                    raise ProfileError(f"Sketch circle {cid} is invalid.")
                sk.circles[str(cid)] = Circle(str(cid), str(center), float(radius))
            alive = set(sk.points) | set(sk.lines) | set(sk.arcs) | set(sk.circles) | {ORIGIN}
            for item in data.get("constraints", []):
                c = Constraint.from_list(item)
                if not set(c.refs) <= alive:
                    raise ProfileError(f"Constraint {c.id} refers to missing geometry.")
                sk.constraints[c.id] = c
            geometry = set(sk.lines) | set(sk.arcs) | set(sk.circles)
            sk.construction = {str(e) for e in data.get("construction", []) if str(e) in geometry}
            sk._next = int(data.get("next_id", 1))
        except (TypeError, ValueError, IndexError) as exc:
            raise ProfileError(f"Sketch data is malformed: {exc}") from exc
        sk._check_geometry()
        used = [int(i[1:]) for i in (*sk.points, *sk.lines, *sk.arcs, *sk.circles, *sk.constraints)
                if i[1:].isdigit()]
        sk._next = max([sk._next, *(u + 1 for u in used)])
        return sk


# --- geometry helpers for arcs, trim and extend ----------------------------------------------
def _circumcentre(a, b, c):
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    scale = max(1.0, *(abs(v) for v in (*a, *b, *c))) ** 2
    if abs(d) < 1e-12 * scale:
        return None
    ux = ((a[0] ** 2 + a[1] ** 2) * (b[1] - c[1]) + (b[0] ** 2 + b[1] ** 2) * (c[1] - a[1])
          + (c[0] ** 2 + c[1] ** 2) * (a[1] - b[1])) / d
    uy = ((a[0] ** 2 + a[1] ** 2) * (c[0] - b[0]) + (b[0] ** 2 + b[1] ** 2) * (a[0] - c[0])
          + (c[0] ** 2 + c[1] ** 2) * (b[0] - a[0])) / d
    return ux, uy


def _project_t(a, b, p) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    return ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)


def _shape(sk: "Sketch", eid: str):
    """("line", a, b) | ("round", centre, r, start angle, sweep)."""
    if eid in sk.lines:
        ln = sk.lines[eid]
        a, b = sk.points[ln.p1], sk.points[ln.p2]
        return ("line", (a.x, a.y), (b.x, b.y))
    if eid in sk.circles:
        c = sk.circles[eid]
        p = sk.points[c.center]
        return ("round", (p.x, p.y), c.radius, 0.0, 2 * math.pi)
    arc = sk.arcs[eid]
    c, s, e = sk.points[arc.center], sk.points[arc.start], sk.points[arc.end]
    a0 = math.atan2(s.y - c.y, s.x - c.x)
    sweep = (math.atan2(e.y - c.y, e.x - c.x) - a0) % (2 * math.pi)
    return ("round", (c.x, c.y), math.hypot(s.x - c.x, s.y - c.y), a0, sweep)


def _on(shape, q, tol=1e-9) -> bool:
    if shape[0] == "line":
        a, b = shape[1], shape[2]
        t = _project_t(a, b, q)
        return -tol <= t <= 1 + tol
    _k, c, r, a0, sweep = shape
    if sweep >= 2 * math.pi - 1e-12:
        return True
    u = (math.atan2(q[1] - c[1], q[0] - c[0]) - a0) % (2 * math.pi)
    return u <= sweep + tol or u >= 2 * math.pi - tol


def _line_round(a, b, c, r, infinite=False):
    dx, dy = b[0] - a[0], b[1] - a[1]
    fx, fy = a[0] - c[0], a[1] - c[1]
    A = dx * dx + dy * dy
    B = 2 * (fx * dx + fy * dy)
    C = fx * fx + fy * fy - r * r
    disc = B * B - 4 * A * C
    if disc < -1e-12 * max(1.0, A * r * r):
        return []
    root = math.sqrt(max(disc, 0.0))
    ts = {(-B - root) / (2 * A), (-B + root) / (2 * A)}
    return [(a[0] + dx * t, a[1] + dy * t) for t in ts if infinite or -1e-9 <= t <= 1 + 1e-9]


def _intersections(sk: "Sketch", e1: str, e2: str) -> list:
    s1, s2 = _shape(sk, e1), _shape(sk, e2)
    pts = []
    if s1[0] == "line" and s2[0] == "line":
        (a, b), (c, d) = s1[1:], s2[1:]
        den = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
        if abs(den) < 1e-15:
            return []
        t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / den
        u = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / den
        if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
            pts.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        return pts
    if s1[0] == "line" or s2[0] == "line":
        line, rnd = (s1, s2) if s1[0] == "line" else (s2, s1)
        return [q for q in _line_round(line[1], line[2], rnd[1], rnd[2]) if _on(rnd, q)]
    (c1, r1), (c2, r2) = (s1[1], s1[2]), (s2[1], s2[2])
    d = math.dist(c1, c2)
    if d < 1e-12 or d > r1 + r2 + 1e-9 or d < abs(r1 - r2) - 1e-9:
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
    h = math.sqrt(max(r1 * r1 - a * a, 0.0))
    mx, my = c1[0] + a * (c2[0] - c1[0]) / d, c1[1] + a * (c2[1] - c1[1]) / d
    for sign in (1, -1) if h > 1e-12 else (1,):
        q = (mx + sign * h * (c2[1] - c1[1]) / d, my - sign * h * (c2[0] - c1[0]) / d)
        if _on(s1, q) and _on(s2, q):
            pts.append(q)
    return pts


def _param(sk: "Sketch", eid: str, q) -> float:
    shape = _shape(sk, eid)
    if shape[0] == "line":
        return _project_t(shape[1], shape[2], q)
    _k, c, _r, a0, _s = shape
    return (math.atan2(q[1] - c[1], q[0] - c[0]) - a0) % (2 * math.pi)


def _hits(sk: "Sketch", eid: str, origin, direction) -> list:
    """Where the ray from `origin` along `direction` meets entity `eid`."""
    far = (origin[0] + direction[0], origin[1] + direction[1])
    shape = _shape(sk, eid)
    if shape[0] == "line":
        a, b = shape[1], shape[2]
        den = direction[0] * (b[1] - a[1]) - direction[1] * (b[0] - a[0])
        if abs(den) < 1e-15:
            return []
        t = ((a[0] - origin[0]) * (b[1] - a[1]) - (a[1] - origin[1]) * (b[0] - a[0])) / den
        u = ((a[0] - origin[0]) * direction[1] - (a[1] - origin[1]) * direction[0]) / den
        return [(origin[0] + t * direction[0], origin[1] + t * direction[1])] if -1e-9 <= u <= 1 + 1e-9 else []
    return [q for q in _line_round(origin, far, shape[1], shape[2], infinite=True) if _on(shape, q)]
