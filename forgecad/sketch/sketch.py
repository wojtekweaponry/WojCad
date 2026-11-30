"""2D sketch model: points, lines, arcs and circles in sketch-plane coordinates (mm).

Lines and arcs reference points by id, so shared corners are explicit
topology: drawing a line from the end of another reuses that end point, and
moving the point moves both. Arcs are stored as centre, start and end points,
running counter-clockwise from start to end; the end always lies on the
circle through the start.

The constraint list is reserved in the file format; the solver arrives in
Milestone 3, and until then every sketch reports itself honestly as
unconstrained.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from forgecad.core.errors import ProfileError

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

    def add_line(self, x1: float, y1: float, x2: float, y2: float) -> str:
        _finite(x1, y1, x2, y2)
        if math.hypot(x1 - x2, y1 - y2) < MIN_SIZE:
            raise ProfileError("A line must have a length greater than zero.")
        return self.add_line_between(self.add_point(x1, y1, reuse=True), self.add_point(x2, y2, reuse=True))

    def add_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> list[str]:
        """Axis-aligned rectangle from two opposite corners. Returns the 4 line ids."""
        _finite(x1, y1, x2, y2)
        if abs(x2 - x1) < MIN_SIZE or abs(y2 - y1) < MIN_SIZE:
            raise ProfileError("A rectangle needs a width and a height greater than zero.")
        xa, xb = sorted((float(x1), float(x2)))
        ya, yb = sorted((float(y1), float(y2)))
        return self._closed_polyline([(xa, ya), (xb, ya), (xb, yb), (xa, yb)])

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

    def add_circle(self, cx: float, cy: float, radius: float) -> str:
        _finite(cx, cy, radius)
        if radius < MIN_SIZE:
            raise ProfileError("A circle needs a radius greater than zero.")
        cid = self._new_id("c")
        self.circles[cid] = Circle(cid, self.add_point(cx, cy), float(radius))
        return cid

    # --- editing ----------------------------------------------------------
    def set_circle_radius(self, circle_id: str, radius: float) -> None:
        _finite(radius)
        if circle_id not in self.circles:
            raise ProfileError(f"There is no circle '{circle_id}' in this sketch.")
        if radius < MIN_SIZE:
            raise ProfileError("A circle needs a radius greater than zero.")
        self.circles[circle_id].radius = float(radius)

    def move_point(self, point_id: str, x: float, y: float) -> None:
        """Move a point, keeping arcs consistent. All-or-nothing."""
        _finite(x, y)
        if point_id not in self.points:
            raise ProfileError(f"There is no point '{point_id}' in this sketch.")
        saved = {pid: (p.x, p.y) for pid, p in self.points.items()}
        p = self.points[point_id]
        p.x, p.y = float(x), float(y)
        try:
            for arc in self.arcs.values():
                if point_id in (arc.center, arc.start, arc.end):
                    self._project_arc_end(arc)
            self._check_geometry()
        except ProfileError:
            for pid, (px, py) in saved.items():
                self.points[pid].x, self.points[pid].y = px, py
            raise

    def _project_arc_end(self, arc: Arc) -> None:
        c, s, e = self.points[arc.center], self.points[arc.start], self.points[arc.end]
        r = math.hypot(s.x - c.x, s.y - c.y)
        d = math.hypot(e.x - c.x, e.y - c.y)
        if r < MIN_SIZE or d < MIN_SIZE:
            raise ProfileError("That move would collapse an arc to zero size.")
        e.x, e.y = c.x + (e.x - c.x) * r / d, c.y + (e.y - c.y) * r / d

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
        """Remove lines/arcs/circles by id and drop points nothing uses. Returns count removed."""
        removed = 0
        for eid in entity_ids:
            if any(group.pop(eid, None) is not None for group in (self.lines, self.arcs, self.circles)):
                removed += 1
        used = self._endpoint_ids() | {c.center for c in self.circles.values()}
        used |= {a.center for a in self.arcs.values()}
        for pid in [p for p in self.points if p not in used]:
            del self.points[pid]
        return removed

    # --- queries ----------------------------------------------------------
    def is_empty(self) -> bool:
        return not self.lines and not self.circles and not self.arcs

    def entity_ids(self) -> set[str]:
        return set(self.lines) | set(self.arcs) | set(self.circles)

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
        """Free parameters: two per point, one radius per circle, minus one per arc
        (an arc's end point can only slide along its circle)."""
        return 2 * len(self.points) + len(self.circles) - len(self.arcs)

    def constraint_status(self) -> str:
        """Never claims more than is true: there is no solver yet."""
        if self.is_empty():
            return "Empty sketch"
        return (f"Unconstrained - {self.degrees_of_freedom()} free degrees of freedom "
                f"(constraints are not implemented yet)")

    # --- persistence ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "next_id": self._next,
            "points": [[p.id, p.x, p.y] for p in self.points.values()],
            "lines": [[ln.id, ln.p1, ln.p2] for ln in self.lines.values()],
            "arcs": [[a.id, a.center, a.start, a.end] for a in self.arcs.values()],
            "circles": [[c.id, c.center, c.radius] for c in self.circles.values()],
            "constraints": [],  # reserved for Milestone 3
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
            sk._next = int(data.get("next_id", 1))
        except (TypeError, ValueError) as exc:
            raise ProfileError(f"Sketch data is malformed: {exc}") from exc
        sk._check_geometry()
        used = [int(i[1:]) for i in (*sk.points, *sk.lines, *sk.arcs, *sk.circles) if i[1:].isdigit()]
        sk._next = max([sk._next, *(u + 1 for u in used)])
        return sk
