# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Kernel-neutral geometry value types.

Nothing in this module imports OCCT. The sketch system, the feature engine
and the tests all speak in these types; only a GeometryKernel implementation
turns them into real B-rep shapes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

Vec3 = tuple[float, float, float]
Pt2 = tuple[float, float]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


@dataclass(frozen=True)
class Plane:
    """A sketch plane: origin, in-plane X direction and normal (unit vectors)."""

    origin: Vec3
    x_dir: Vec3
    normal: Vec3

    @property
    def y_dir(self) -> Vec3:
        return _cross(self.normal, self.x_dir)

    def to_3d(self, u: float, v: float) -> Vec3:
        x, y, o = self.x_dir, self.y_dir, self.origin
        return (o[0] + x[0] * u + y[0] * v, o[1] + x[1] * u + y[1] * v, o[2] + x[2] * u + y[2] * v)

    def offset(self, distance: float) -> "Plane":
        n, o = self.normal, self.origin
        moved = (o[0] + n[0] * distance, o[1] + n[1] * distance, o[2] + n[2] * distance)
        return Plane(moved, self.x_dir, self.normal)


# Standard planes for a Z-up world. Each has a right-handed (x, y, normal) frame.
STANDARD_PLANES: dict[str, Plane] = {
    "XY": Plane((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),   # top:   y = +Y
    "XZ": Plane((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, -1.0, 0.0)),  # front: y = +Z
    "YZ": Plane((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),   # right: y = +Z
}


@dataclass(frozen=True)
class PolyLoop:
    """Closed polygon, counter-clockwise, last point joins the first."""

    points: tuple[Pt2, ...]

    @property
    def area(self) -> float:
        pts = self.points
        s = 0.0
        for i, (x1, y1) in enumerate(pts):
            x2, y2 = pts[(i + 1) % len(pts)]
            s += x1 * y2 - x2 * y1
        return abs(s) / 2.0


@dataclass(frozen=True)
class CircleLoop:
    cx: float
    cy: float
    r: float

    @property
    def area(self) -> float:
        return math.pi * self.r * self.r


TWO_PI = 2.0 * math.pi


@dataclass(frozen=True)
class Seg:
    """One boundary piece: a straight line, or a circular arc about `center`.

    Arcs run from start to end counter-clockwise when `ccw` is true,
    clockwise otherwise. A segment never describes a full circle.
    """

    start: Pt2
    end: Pt2
    center: Pt2 | None = None
    ccw: bool = True

    @property
    def is_arc(self) -> bool:
        return self.center is not None

    @property
    def radius(self) -> float:
        assert self.center is not None
        return math.dist(self.center, self.start)

    @property
    def sweep(self) -> float:
        """Signed swept angle in radians (positive = counter-clockwise). 0 for lines."""
        if self.center is None:
            return 0.0
        c = self.center
        a0 = math.atan2(self.start[1] - c[1], self.start[0] - c[0])
        a1 = math.atan2(self.end[1] - c[1], self.end[0] - c[0])
        if self.ccw:
            return (a1 - a0) % TWO_PI
        return -((a0 - a1) % TWO_PI)

    def point_at(self, t: float) -> Pt2:
        """Point at parameter t in [0, 1] along the segment."""
        if self.center is None:
            return (self.start[0] + (self.end[0] - self.start[0]) * t,
                    self.start[1] + (self.end[1] - self.start[1]) * t)
        c, r = self.center, self.radius
        a = math.atan2(self.start[1] - c[1], self.start[0] - c[0]) + self.sweep * t
        return (c[0] + r * math.cos(a), c[1] + r * math.sin(a))

    def reversed(self) -> "Seg":
        return Seg(self.end, self.start, self.center, not self.ccw)

    def polyline(self, sagitta: float = 1e-5, max_pieces: int = 512) -> list[Pt2]:
        """Points from start up to (not including) end, chordal error <= sagitta."""
        if self.center is None:
            return [self.start]
        r, sweep = self.radius, abs(self.sweep)
        step = 2.0 * math.acos(max(-1.0, 1.0 - sagitta / r)) if sagitta < r else math.pi / 2
        n = max(2, min(max_pieces, math.ceil(sweep / max(step, 1e-9))))
        return [self.start] + [self.point_at(i / n) for i in range(1, n)]


@dataclass(frozen=True)
class PathLoop:
    """Closed boundary of lines and arcs, counter-clockwise when used as outer loop."""

    segments: tuple[Seg, ...]

    @property
    def signed_area(self) -> float:
        s = 0.0
        for seg in self.segments:
            (x1, y1), (x2, y2) = seg.start, seg.end
            s += (x1 * y2 - x2 * y1) / 2.0
            if seg.is_arc:          # add the circular segment between chord and arc
                theta = seg.sweep
                s += seg.radius ** 2 / 2.0 * (theta - math.sin(theta))
        return s

    @property
    def area(self) -> float:
        return abs(self.signed_area)

    def reversed(self) -> "PathLoop":
        return PathLoop(tuple(seg.reversed() for seg in reversed(self.segments)))

    def polyline(self) -> list[Pt2]:
        pts: list[Pt2] = []
        for seg in self.segments:
            pts += seg.polyline()
        return pts


Loop = PolyLoop | CircleLoop | PathLoop


def loop_centroid(loop: "Loop") -> Pt2:
    """Area centroid of a loop (exact for circles and polygons, arcs via a fine polyline)."""
    if isinstance(loop, CircleLoop):
        return (loop.cx, loop.cy)
    pts = list(loop.points) if isinstance(loop, PolyLoop) else loop.polyline()
    a = cx = cy = 0.0
    for i, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(i + 1) % len(pts)]
        cross = x1 * y2 - x2 * y1
        a += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    a /= 2.0
    return (cx / (6.0 * a), cy / (6.0 * a))


@dataclass(frozen=True)
class Region:
    """One planar face: an outer boundary and zero or more holes."""

    outer: Loop
    holes: tuple[Loop, ...] = ()

    @property
    def area(self) -> float:
        return self.outer.area - sum(h.area for h in self.holes)

    @property
    def centroid(self) -> Pt2:
        ao = self.outer.area
        co = loop_centroid(self.outer)
        mx, my = co[0] * ao, co[1] * ao
        for h in self.holes:
            ah, ch = h.area, loop_centroid(h)
            mx, my = mx - ch[0] * ah, my - ch[1] * ah
        return (mx / self.area, my / self.area)

    def boundary_points(self) -> list[Pt2]:
        out: list[Pt2] = []
        for loop in (self.outer, *self.holes):
            if isinstance(loop, CircleLoop):
                out += [(loop.cx + loop.r * math.cos(t * math.pi / 32), loop.cy + loop.r * math.sin(t * math.pi / 32))
                        for t in range(64)]
            elif isinstance(loop, PolyLoop):
                out += list(loop.points)
            else:
                out += loop.polyline()
        return out


@dataclass(frozen=True)
class ShapeSignature:
    """Measured facts about a shape, used to verify recomputes and exchanges."""

    volume: float
    area: float
    bbox: tuple[float, float, float, float, float, float]  # xmin ymin zmin xmax ymax zmax
    solids: int
    faces: int
    edges: int
    vertices: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "volume": self.volume, "area": self.area, "bbox": list(self.bbox),
            "solids": self.solids, "faces": self.faces, "edges": self.edges,
            "vertices": self.vertices,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ShapeSignature":
        return cls(float(d["volume"]), float(d["area"]), tuple(float(v) for v in d["bbox"]),
                   int(d["solids"]), int(d["faces"]), int(d["edges"]), int(d["vertices"]))


def compare_signatures(expected: ShapeSignature, actual: ShapeSignature, *,
                       rel_tol: float = 1e-6, len_tol: float = 1e-4,
                       strict_topology: bool = False) -> tuple[list[str], list[str]]:
    """Compare two signatures. Returns (problems, warnings).

    Volume and area are compared relatively, the bounding box absolutely (mm).
    The solid count must always match. Face/edge/vertex counts are problems when
    strict_topology is set (same kernel, same inputs) and warnings otherwise,
    because a neutral-file round trip may legitimately split or merge edges.
    """
    problems: list[str] = []
    warnings: list[str] = []

    def rel_diff(a: float, b: float) -> float:
        scale = max(abs(a), abs(b), 1e-12)
        return abs(a - b) / scale

    if rel_diff(expected.volume, actual.volume) > rel_tol and abs(expected.volume - actual.volume) > 1e-9:
        problems.append(f"Volume differs: expected {expected.volume:.6f} mm^3, got {actual.volume:.6f} mm^3.")
    if rel_diff(expected.area, actual.area) > rel_tol and abs(expected.area - actual.area) > 1e-9:
        problems.append(f"Surface area differs: expected {expected.area:.6f} mm^2, got {actual.area:.6f} mm^2.")
    worst = max(abs(a - b) for a, b in zip(expected.bbox, actual.bbox))
    if worst > len_tol:
        problems.append(f"Bounding box differs by up to {worst:.6f} mm.")
    if expected.solids != actual.solids:
        problems.append(f"Solid count differs: expected {expected.solids}, got {actual.solids}.")
    for label in ("faces", "edges", "vertices"):
        a, b = getattr(expected, label), getattr(actual, label)
        if a != b:
            msg = f"Number of {label} differs: expected {a}, got {b}."
            (problems if strict_topology else warnings).append(msg)
    return problems, warnings


@dataclass(frozen=True)
class ShapeDiagnosis:
    """Structural health of a shape, used to judge and report imported geometry."""

    valid: bool
    solids: int
    shells: int            # shells not belonging to a solid
    open_shells: int       # of those, how many have gaps
    free_faces: int        # faces not belonging to any shell
    faces: int
    max_tolerance: float   # largest vertex/edge/face tolerance, mm

    @property
    def is_clean_solid(self) -> bool:
        return self.valid and self.solids > 0 and self.shells == 0 and self.free_faces == 0

    def describe(self) -> str:
        parts = [("valid" if self.valid else "INVALID"), f"{self.solids} solid(s)"]
        if self.shells:
            parts.append(f"{self.shells} loose shell(s), {self.open_shells} with gaps")
        if self.free_faces:
            parts.append(f"{self.free_faces} loose face(s)")
        parts.append(f"{self.faces} face(s)")
        parts.append(f"max tolerance {self.max_tolerance:.2g} mm")
        return ", ".join(parts)


class Shape:
    """Opaque handle to a kernel shape. Only kernel code may touch `native`."""

    __slots__ = ("native",)

    def __init__(self, native: Any):
        self.native = native
