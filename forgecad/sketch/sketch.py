"""2D sketch model: points, lines and circles in sketch-plane coordinates (mm).

Lines reference points by id, so shared corners are explicit topology. The
constraint list is reserved in the file format; the solver arrives in
Milestone 3, and until then every sketch reports itself honestly as
unconstrained.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from forgecad.core.errors import ProfileError

MIN_SIZE = 1e-6  # mm; anything smaller is treated as degenerate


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
        self.circles: dict[str, Circle] = {}
        self._next = 1

    # --- construction -----------------------------------------------------
    def _new_id(self, prefix: str) -> str:
        new = f"{prefix}{self._next}"
        self._next += 1
        return new

    def add_point(self, x: float, y: float) -> str:
        _finite(x, y)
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
        return self.add_line_between(self.add_point(x1, y1), self.add_point(x2, y2))

    def add_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> list[str]:
        """Axis-aligned rectangle from two opposite corners. Returns the 4 line ids."""
        _finite(x1, y1, x2, y2)
        if abs(x2 - x1) < MIN_SIZE or abs(y2 - y1) < MIN_SIZE:
            raise ProfileError("A rectangle needs a width and a height greater than zero.")
        xa, xb = sorted((float(x1), float(x2)))
        ya, yb = sorted((float(y1), float(y2)))
        corners = [self.add_point(xa, ya), self.add_point(xb, ya),
                   self.add_point(xb, yb), self.add_point(xa, yb)]
        return [self.add_line_between(corners[i], corners[(i + 1) % 4]) for i in range(4)]

    def add_circle(self, cx: float, cy: float, radius: float) -> str:
        _finite(cx, cy, radius)
        if radius < MIN_SIZE:
            raise ProfileError("A circle needs a radius greater than zero.")
        cid = self._new_id("c")
        self.circles[cid] = Circle(cid, self.add_point(cx, cy), float(radius))
        return cid

    def remove(self, entity_ids: Iterable[str]) -> int:
        """Remove lines/circles by id and drop points nothing uses. Returns count removed."""
        removed = 0
        for eid in entity_ids:
            if self.lines.pop(eid, None) is not None or self.circles.pop(eid, None) is not None:
                removed += 1
        used = {p for ln in self.lines.values() for p in (ln.p1, ln.p2)}
        used |= {c.center for c in self.circles.values()}
        for pid in [p for p in self.points if p not in used]:
            del self.points[pid]
        return removed

    # --- queries ----------------------------------------------------------
    def is_empty(self) -> bool:
        return not self.lines and not self.circles

    def segments(self) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        out = []
        for ln in self.lines.values():
            a, b = self.points[ln.p1], self.points[ln.p2]
            out.append(((a.x, a.y), (b.x, b.y)))
        return out

    def circle_tuples(self) -> list[tuple[float, float, float]]:
        return [(self.points[c.center].x, self.points[c.center].y, c.radius)
                for c in self.circles.values()]

    def degrees_of_freedom(self) -> int:
        """Free parameters: two per point, plus one radius per circle."""
        return 2 * len(self.points) + len(self.circles)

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
            for cid, center, radius in data.get("circles", []):
                _finite(radius)
                if center not in sk.points or radius < MIN_SIZE:
                    raise ProfileError(f"Sketch circle {cid} is invalid.")
                sk.circles[str(cid)] = Circle(str(cid), str(center), float(radius))
            sk._next = int(data.get("next_id", 1))
        except (TypeError, ValueError) as exc:
            raise ProfileError(f"Sketch data is malformed: {exc}") from exc
        used = [int(i[1:]) for i in (*sk.points, *sk.lines, *sk.circles) if i[1:].isdigit()]
        sk._next = max([sk._next, *(u + 1 for u in used)])
        return sk
