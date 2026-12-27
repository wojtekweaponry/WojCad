# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Sketch constraints and the numerical solver.

Unknowns are the coordinates of every sketch point and the radius of every
circle (an arc's radius is the distance from its centre to its start point).
Each constraint contributes one or two residual equations, written so that
they are zero when the constraint holds and measured in millimetres (angles
are scaled to a comparable size). Every arc also contributes a built-in
equation keeping its end point on its circle.

Solving uses Gauss-Newton with minimum-norm steps (numpy.linalg.lstsq):
geometry that the constraints do not pin down moves as little as possible,
which is what makes dragging feel natural. The Jacobian is computed by finite
differences, which is accurate enough here and keeps every constraint a few
lines of code.

Analysis at the solution uses the singular values of the Jacobian:
- degrees of freedom = unknowns - rank;
- a point or circle is fully defined when no null-space direction moves it;
- a constraint is redundant when removing its equations leaves the rank
  unchanged; when the equations cannot all be satisfied the sketch is
  over-constrained and the constraints whose removal resolves it are named.

The virtual point "origin" is the fixed sketch origin (0, 0); constraints may
refer to it like any other point.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from forgecad.core.errors import ProfileError

if TYPE_CHECKING:  # pragma: no cover
    from forgecad.sketch.sketch import Sketch

ORIGIN = "origin"
TOL = 1e-9          # residual norm (mm) regarded as solved
MAX_ITER = 60
ANGLE_SCALE = 10.0  # residual mm per radian, keeps angle equations comparable

# type -> (reference kinds, takes a value, description)
#   kinds: P point, L line, C circle or arc (round), A any of L/C
CONSTRAINT_TYPES: dict[str, tuple[tuple[str, ...], bool, str]] = {
    "coincident": (("P", "P"), False, "Coincident"),
    "horizontal": (("L",), False, "Horizontal"),
    "vertical": (("L",), False, "Vertical"),
    "parallel": (("L", "L"), False, "Parallel"),
    "perpendicular": (("L", "L"), False, "Perpendicular"),
    "equal_length": (("L", "L"), False, "Equal length"),
    "equal_radius": (("C", "C"), False, "Equal radius"),
    "tangent": (("A", "C"), False, "Tangent"),
    "point_on_line": (("P", "L"), False, "Point on line"),
    "point_on_circle": (("P", "C"), False, "Point on circle"),
    "concentric": (("C", "C"), False, "Concentric"),
    "fix": (("P",), False, "Fixed"),
    "midpoint": (("P", "L"), False, "Midpoint"),
    "symmetric": (("P", "P", "L"), False, "Symmetric"),
    "distance": (("P", "P"), True, "Distance"),
    "length": (("L",), True, "Length"),
    "horizontal_distance": (("P", "P"), True, "Horizontal distance"),
    "vertical_distance": (("P", "P"), True, "Vertical distance"),
    "radius": (("C",), True, "Radius"),
    "diameter": (("C",), True, "Diameter"),
    "angle": (("L", "L"), True, "Angle"),
}
DIMENSION_TYPES = {t for t, (_k, v, _d) in CONSTRAINT_TYPES.items() if v}


@dataclass
class Constraint:
    id: str
    type: str
    refs: tuple[str, ...]
    value: float | None = None
    # Extra data fixed when the constraint is created (e.g. fix position,
    # internal/external tangency) so later solves pick the same branch.
    data: tuple[float, ...] = ()

    @property
    def is_dimension(self) -> bool:
        return self.type in DIMENSION_TYPES

    def label(self) -> str:
        name = CONSTRAINT_TYPES[self.type][2]
        if self.value is None:
            return name
        if self.type == "angle":
            return f"{name} {self.value:g}°"
        return f"{name} {abs(self.value):g} mm"

    def to_list(self) -> list:
        return [self.id, self.type, list(self.refs), self.value, list(self.data)]

    @classmethod
    def from_list(cls, item: list) -> "Constraint":
        cid, ctype, refs, value = item[0], item[1], item[2], item[3]
        data = item[4] if len(item) > 4 else []
        if ctype not in CONSTRAINT_TYPES:
            raise ProfileError(f"Unknown constraint type '{ctype}'.")
        return cls(str(cid), str(ctype), tuple(str(r) for r in refs),
                   None if value is None else float(value), tuple(float(d) for d in data))


@dataclass
class Analysis:
    solved: bool
    dof: int
    free_points: set[str] = field(default_factory=set)
    free_circles: set[str] = field(default_factory=set)
    redundant: list[str] = field(default_factory=list)
    conflicting: list[str] = field(default_factory=list)
    residual: float = 0.0

    @property
    def state(self) -> str:
        if not self.solved:
            return "over"
        if self.dof == 0:
            return "full"
        return "under"

    def describe(self) -> str:
        if not self.solved:
            names = ", ".join(self.conflicting) or "unknown"
            return f"Over-constrained - conflicting constraints: {names}"
        text = "Fully constrained" if self.dof == 0 else f"Under-constrained - {self.dof} degree(s) of freedom left"
        if self.redundant:
            text += f" (redundant: {', '.join(self.redundant)})"
        return text


# --- model of unknowns ------------------------------------------------------
class _Model:
    def __init__(self, sketch: "Sketch", fixed_points: set[str] = frozenset()):
        self.sketch = sketch
        self.index: dict[tuple[str, str], int] = {}
        x0: list[float] = []
        for pid, p in sketch.points.items():
            if pid in fixed_points:
                continue
            self.index[(pid, "x")] = len(x0)
            x0.append(p.x)
            self.index[(pid, "y")] = len(x0)
            x0.append(p.y)
        for cid, c in sketch.circles.items():
            self.index[(cid, "r")] = len(x0)
            x0.append(c.radius)
        self.x0 = np.array(x0, dtype=float)
        self.fixed = {pid: (sketch.points[pid].x, sketch.points[pid].y) for pid in fixed_points}

    def point(self, x: np.ndarray, pid: str) -> tuple[float, float]:
        if pid == ORIGIN:
            return (0.0, 0.0)
        if pid in self.fixed:
            return self.fixed[pid]
        return (x[self.index[(pid, "x")]], x[self.index[(pid, "y")]])

    def line(self, x, lid):
        ln = self.sketch.lines[lid]
        return self.point(x, ln.p1), self.point(x, ln.p2)

    def round(self, x, rid):
        """(centre, radius) of a circle or arc."""
        if rid in self.sketch.circles:
            c = self.sketch.circles[rid]
            return self.point(x, c.center), x[self.index[(rid, "r")]]
        arc = self.sketch.arcs[rid]
        c, s = self.point(x, arc.center), self.point(x, arc.start)
        return c, math.hypot(s[0] - c[0], s[1] - c[1])

    def write_back(self, x: np.ndarray) -> None:
        for (eid, coord), i in self.index.items():
            if coord == "r":
                self.sketch.circles[eid].radius = float(x[i])
            else:
                setattr(self.sketch.points[eid], coord, float(x[i]))


def _unit(d):
    n = math.hypot(d[0], d[1])
    return (d[0] / n, d[1] / n) if n > 1e-12 else (0.0, 0.0)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _residuals(m: _Model, x: np.ndarray, c: Constraint) -> list[float]:
    t, r = c.type, c.refs
    if t == "coincident":
        a, b = m.point(x, r[0]), m.point(x, r[1])
        return [a[0] - b[0], a[1] - b[1]]
    if t == "fix":
        a = m.point(x, r[0])
        return [a[0] - c.data[0], a[1] - c.data[1]]
    if t in ("horizontal", "vertical"):
        a, b = m.line(x, r[0])
        return [b[1] - a[1]] if t == "horizontal" else [b[0] - a[0]]
    if t in ("parallel", "perpendicular", "angle"):
        a1, b1 = m.line(x, r[0])
        a2, b2 = m.line(x, r[1])
        d1, d2 = _sub(b1, a1), _sub(b2, a2)
        if t == "parallel":
            return [_cross(_unit(d1), d2)]
        if t == "perpendicular":
            return [_dot(_unit(d1), d2)]
        ang = math.atan2(_cross(d1, d2), _dot(d1, d2))
        diff = (ang - math.radians(c.value) + math.pi) % (2 * math.pi) - math.pi
        return [ANGLE_SCALE * diff]
    if t == "equal_length":
        a1, b1 = m.line(x, r[0])
        a2, b2 = m.line(x, r[1])
        return [math.dist(a1, b1) - math.dist(a2, b2)]
    if t == "equal_radius":
        return [m.round(x, r[0])[1] - m.round(x, r[1])[1]]
    if t == "concentric":
        c1, c2 = m.round(x, r[0])[0], m.round(x, r[1])[0]
        return [c1[0] - c2[0], c1[1] - c2[1]]
    if t == "point_on_line":
        p = m.point(x, r[0])
        a, b = m.line(x, r[1])
        return [_cross(_unit(_sub(b, a)), _sub(p, a))]
    if t == "midpoint":
        p = m.point(x, r[0])
        a, b = m.line(x, r[1])
        return [p[0] - (a[0] + b[0]) / 2, p[1] - (a[1] + b[1]) / 2]
    if t == "symmetric":
        p1, p2 = m.point(x, r[0]), m.point(x, r[1])
        a, b = m.line(x, r[2])
        dn = _unit(_sub(b, a))
        mid = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
        return [_cross(dn, _sub(mid, a)), _dot(dn, _sub(p2, p1))]
    if t == "point_on_circle":
        p = m.point(x, r[0])
        centre, rad = m.round(x, r[1])
        return [math.dist(p, centre) - rad]
    if t == "tangent":
        centre, rad = m.round(x, r[1])
        if r[0] in m.sketch.lines:
            a, b = m.line(x, r[0])
            return [abs(_cross(_unit(_sub(b, a)), _sub(centre, a))) - rad]
        c1, r1 = m.round(x, r[0])
        d = math.dist(c1, centre)
        internal = bool(c.data and c.data[0] > 0.5)
        return [d - abs(r1 - rad)] if internal else [d - (r1 + rad)]
    if t in ("distance", "length"):
        a, b = (m.point(x, r[0]), m.point(x, r[1])) if t == "distance" else m.line(x, r[0])
        return [math.dist(a, b) - c.value]
    if t == "horizontal_distance":
        return [m.point(x, r[1])[0] - m.point(x, r[0])[0] - c.value]
    if t == "vertical_distance":
        return [m.point(x, r[1])[1] - m.point(x, r[0])[1] - c.value]
    if t == "radius":
        return [m.round(x, r[0])[1] - c.value]
    if t == "diameter":
        return [2 * m.round(x, r[0])[1] - c.value]
    raise ProfileError(f"Unknown constraint type '{t}'.")  # pragma: no cover


def _builtin_residuals(m: _Model, x: np.ndarray) -> list[float]:
    out = []
    for arc in m.sketch.arcs.values():
        c, s, e = m.point(x, arc.center), m.point(x, arc.start), m.point(x, arc.end)
        out.append(math.dist(c, e) - math.dist(c, s))
    return out


class _System:
    def __init__(self, sketch: "Sketch", constraints: list[Constraint], fixed_points=frozenset()):
        self.m = _Model(sketch, set(fixed_points))
        self.constraints = constraints

    def rows(self, x) -> tuple[np.ndarray, list[int]]:
        """Residual vector and, per row, the index of its constraint (-1 = built-in)."""
        res, owner = [], []
        for i, c in enumerate(self.constraints):
            r = _residuals(self.m, x, c)
            res += r
            owner += [i] * len(r)
        b = _builtin_residuals(self.m, x)
        res += b
        owner += [-1] * len(b)
        return np.array(res, dtype=float), owner

    def jacobian(self, x, f0) -> np.ndarray:
        n = len(x)
        jac = np.zeros((len(f0), n))
        for j in range(n):
            h = 1e-7 * max(1.0, abs(x[j]))
            xp = x.copy()
            xp[j] += h
            jac[:, j] = (self.rows(xp)[0] - f0) / h
        return jac

    def solve(self) -> tuple[np.ndarray, bool, float]:
        x = self.m.x0.copy()
        if len(x) == 0:
            f, _ = self.rows(x)
            norm = float(np.linalg.norm(f)) if len(f) else 0.0
            return x, norm < TOL, norm
        f, _ = self.rows(x)
        norm = float(np.linalg.norm(f)) if len(f) else 0.0
        for _ in range(MAX_ITER):
            if norm < TOL:
                return x, True, norm
            jac = self.jacobian(x, f)
            step = np.linalg.lstsq(jac, -f, rcond=None)[0]
            # Backtracking: accept the first step length that reduces the residual.
            alpha = 1.0
            while alpha > 1e-4:
                trial = x + alpha * step
                ft, _ = self.rows(trial)
                nt = float(np.linalg.norm(ft))
                if nt < norm:
                    x, f, norm = trial, ft, nt
                    break
                alpha *= 0.5
            else:
                break
        return x, norm < TOL, norm


def _rank(jac: np.ndarray) -> int:
    if jac.size == 0:
        return 0
    s = np.linalg.svd(jac, compute_uv=False)
    return int(np.sum(s > max(1e-8 * s[0], 1e-10))) if len(s) else 0


def solve_sketch(sketch: "Sketch", fixed_points=frozenset()) -> bool:
    """Move the sketch geometry to satisfy its constraints. True when solved.
    The sketch is only modified when the solve succeeds."""
    system = _System(sketch, sketch.constraints_list(), fixed_points)
    x, ok, _norm = system.solve()
    if ok:
        system.m.write_back(x)
        return True
    # Second opinion from SolveSpace (optional py-slvs), accepted only if our own
    # equations confirm it; see sketch/slvs_backend.py.
    from forgecad.sketch import slvs_backend
    return slvs_backend.solve(sketch, fixed_points)


def analyze(sketch: "Sketch") -> Analysis:
    """Degrees of freedom, free geometry, redundant and conflicting constraints."""
    constraints = sketch.constraints_list()
    system = _System(sketch, constraints)
    x = system.m.x0
    f, owner = system.rows(x)
    norm = float(np.linalg.norm(f)) if len(f) else 0.0
    n = len(x)
    if norm > 1e-6:
        return Analysis(False, -1, conflicting=_find_conflicts(sketch, constraints), residual=norm)
    if n == 0:
        return Analysis(True, 0)
    jac = system.jacobian(x, f) if len(f) else np.zeros((0, n))
    rank = _rank(jac)
    result = Analysis(True, n - rank, residual=norm)
    if n - rank > 0:
        _u, s, vt = np.linalg.svd(jac if len(f) else np.zeros((1, n)), full_matrices=True)
        null = vt[rank:].T                                 # columns span the free motions
        for (eid, coord), i in system.m.index.items():
            if np.linalg.norm(null[i]) > 1e-6:
                (result.free_circles if coord == "r" else result.free_points).add(eid)
    owner_arr = np.array(owner)
    for i, c in enumerate(constraints):
        keep = owner_arr != i
        if _rank(jac[keep]) == rank:
            result.redundant.append(c.id)
    return result


def _find_conflicts(sketch: "Sketch", constraints: list[Constraint]) -> list[str]:
    """Constraints whose removal alone makes the sketch solvable (most recent first)."""
    culprits = []
    for c in reversed(constraints):
        others = [k for k in constraints if k.id != c.id]
        trial = _System(sketch, others)
        _x, ok, _n = trial.solve()
        if ok:
            culprits.append(c.id)
    return culprits


def measure(sketch: "Sketch", ctype: str, refs: tuple[str, ...]) -> float:
    """Current value of a dimension, used when a dimension is added without a value."""
    m = _Model(sketch)
    x = m.x0
    if ctype == "distance":
        return math.dist(m.point(x, refs[0]), m.point(x, refs[1]))
    if ctype == "length":
        a, b = m.line(x, refs[0])
        return math.dist(a, b)
    if ctype == "horizontal_distance":
        return m.point(x, refs[1])[0] - m.point(x, refs[0])[0]
    if ctype == "vertical_distance":
        return m.point(x, refs[1])[1] - m.point(x, refs[0])[1]
    if ctype == "radius":
        return m.round(x, refs[0])[1]
    if ctype == "diameter":
        return 2 * m.round(x, refs[0])[1]
    if ctype == "angle":
        a1, b1 = m.line(x, refs[0])
        a2, b2 = m.line(x, refs[1])
        d1, d2 = _sub(b1, a1), _sub(b2, a2)
        return math.degrees(math.atan2(_cross(d1, d2), _dot(d1, d2)))
    raise ProfileError(f"'{ctype}' is not a dimension.")


def tangent_branch(sketch: "Sketch", refs: tuple[str, ...]) -> tuple[float, ...]:
    """For circle-circle tangency, remember whether it is internal (1) or external (0)."""
    if refs[0] in sketch.lines:
        return ()
    m = _Model(sketch)
    c1, r1 = m.round(m.x0, refs[0])
    c2, r2 = m.round(m.x0, refs[1])
    d = math.dist(c1, c2)
    return (1.0,) if abs(d - abs(r1 - r2)) < abs(d - (r1 + r2)) else (0.0,)


