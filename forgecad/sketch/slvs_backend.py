# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
#
# The tangency constructions (helper touch point held on both curves, with a
# spoke square to the line or a line through both centres) and the symmetric
# construction (midpoint on the line, pair square to it) follow Pliable's
# core/src/pliable/sketch/solver.py, AGPL-3.0-or-later, commit 0b5429c.
# Uses py-slvs (SolveSpace's solver, GPL-3.0) when it is installed.
"""Second sketch solver: SolveSpace's, through the optional py-slvs package.

ForgeCAD's own solver (sketch/constraints.py) always runs first. Only when it
fails to converge is the sketch handed to SolveSpace, and SolveSpace's answer
is accepted only if ForgeCAD's own residual check then confirms that every
constraint holds. A wrong answer from either solver can therefore never reach
the model; at worst the sketch is reported as unsolvable, as before.
"""
from __future__ import annotations

import math
import os

GROUP_FIXED, GROUP_SOLVE = 1, 2
ACCEPT = 1e-7          # residual norm (mm) ForgeCAD requires before taking SolveSpace's answer


def available() -> bool:
    if os.environ.get("FORGECAD_SOLVER", "auto").lower() == "builtin":
        return False
    try:
        import py_slvs  # noqa: F401
    except ImportError:
        return False
    return True


class Unsupported(Exception):
    """The sketch uses something this bridge does not translate."""


class _Bridge:
    def __init__(self, sketch, fixed_points=frozenset()):
        from py_slvs import slvs
        from forgecad.sketch.constraints import ORIGIN
        self.sk = sketch
        s = self.s = slvs.System()
        base = s.addPoint3dV(0.0, 0.0, 0.0, GROUP_FIXED)
        self.wp = s.addWorkplane(base, s.addNormal3dV(1.0, 0.0, 0.0, 0.0, GROUP_FIXED), GROUP_FIXED)
        self.pts = {ORIGIN: s.addPoint2dV(self.wp, 0.0, 0.0, GROUP_FIXED)}
        for pid, p in sketch.points.items():
            group = GROUP_FIXED if pid in fixed_points else GROUP_SOLVE
            self.pts[pid] = s.addPoint2dV(self.wp, p.x, p.y, group)
        self.lines = {lid: s.addLineSegment(self.pts[ln.p1], self.pts[ln.p2], GROUP_SOLVE)
                      for lid, ln in sketch.lines.items()}
        self.radius_params = {}
        self.rounds = {}
        for cid, c in sketch.circles.items():
            param = s.addParamV(c.radius, GROUP_SOLVE)
            self.radius_params[cid] = param
            normal = s.addNormal2d(self.wp, GROUP_SOLVE)
            self.rounds[cid] = s.addCircle(self.pts[c.center], normal, s.addDistance(param, GROUP_SOLVE), GROUP_SOLVE)
        for aid, a in sketch.arcs.items():
            # SolveSpace arcs run counter-clockwise from start to end, as ForgeCAD's do.
            self.rounds[aid] = s.addArcOfCircle(self.wp, self.pts[a.center], self.pts[a.start], self.pts[a.end],
                                                GROUP_SOLVE)

    # -- helpers ---------------------------------------------------------------
    def _xy(self, pid):
        if pid not in self.sk.points:
            return (0.0, 0.0)
        p = self.sk.points[pid]
        return (p.x, p.y)

    def _centre_radius(self, rid):
        if rid in self.sk.circles:
            c = self.sk.circles[rid]
            return self._xy(c.center), c.radius, c.center
        a = self.sk.arcs[rid]
        (cx, cy), (sx, sy) = self._xy(a.center), self._xy(a.start)
        return (cx, cy), math.hypot(sx - cx, sy - cy), a.center

    def _touch(self, x, y):
        return self.s.addPoint2dV(self.wp, x, y, GROUP_SOLVE)

    # -- constraints -------------------------------------------------------------
    def add(self, c) -> None:
        s, wp, g, t, r = self.s, self.wp, GROUP_SOLVE, c.type, c.refs
        P, L, R = self.pts, self.lines, self.rounds
        if t == "coincident":
            s.addPointsCoincident(P[r[0]], P[r[1]], wp, g)
        elif t == "fix":
            fixed = s.addPoint2dV(wp, c.data[0], c.data[1], GROUP_FIXED)
            s.addPointsCoincident(P[r[0]], fixed, wp, g)
        elif t == "horizontal":
            s.addLineHorizontal(L[r[0]], wp, g)
        elif t == "vertical":
            s.addLineVertical(L[r[0]], wp, g)
        elif t == "parallel":
            s.addParallel(L[r[0]], L[r[1]], wp, g)
        elif t == "perpendicular":
            s.addPerpendicular(L[r[0]], L[r[1]], wp, g)
        elif t == "equal_length":
            s.addEqualLength(L[r[0]], L[r[1]], wp, g)
        elif t == "equal_radius":
            s.addEqualRadius(R[r[0]], R[r[1]], g)
        elif t == "concentric":
            s.addPointsCoincident(P[self._centre_radius(r[0])[2]], P[self._centre_radius(r[1])[2]], wp, g)
        elif t == "point_on_line":
            s.addPointOnLine(P[r[0]], L[r[1]], wp, g)
        elif t == "point_on_circle":
            s.addPointOnCircle(P[r[0]], R[r[1]], g)
        elif t == "midpoint":
            s.addMidPoint(P[r[0]], L[r[1]], wp, g)
        elif t == "symmetric":
            # SolveSpace's own symmetric-about-line mirrors about the wrong line in a 2D
            # workplane, so build it as Pliable does: the midpoint of the pair lies on the
            # line and the pair's segment is square to it.
            (x1, y1), (x2, y2) = self._xy(r[0]), self._xy(r[1])
            mid = self._touch((x1 + x2) / 2, (y1 + y2) / 2)
            pair = s.addLineSegment(P[r[0]], P[r[1]], g)
            s.addMidPoint(mid, pair, wp, g)
            s.addPointOnLine(mid, L[r[2]], wp, g)
            s.addPerpendicular(pair, L[r[2]], wp, g)
        elif t == "distance":
            s.addPointsDistance(c.value, P[r[0]], P[r[1]], wp, g)
        elif t == "length":
            ln = self.sk.lines[r[0]]
            s.addPointsDistance(c.value, P[ln.p1], P[ln.p2], wp, g)
        elif t in ("horizontal_distance", "vertical_distance"):
            # Signed distance from p1 to p2 measured along the X or Y axis.
            from forgecad.sketch.constraints import ORIGIN
            axis_end = s.addPoint2dV(wp, 1.0 if t == "horizontal_distance" else 0.0,
                                     0.0 if t == "horizontal_distance" else 1.0, GROUP_FIXED)
            axis = s.addLineSegment(P[ORIGIN], axis_end, GROUP_FIXED)
            s.addPointsProjectDistance(-c.value, P[r[0]], P[r[1]], axis, g)   # SolveSpace measures p1 - p2
        elif t == "radius":
            s.addDiameter(2 * c.value, R[r[0]], g)
        elif t == "diameter":
            s.addDiameter(c.value, R[r[0]], g)
        elif t == "angle":
            s.addAngle(c.value, False, L[r[0]], L[r[1]], wp, g)
        elif t == "tangent":
            self._tangent(c)
        else:
            raise Unsupported(t)

    def _tangent(self, c) -> None:
        """Tangency through a helper touch point (construction as in Pliable)."""
        s, wp, g, r = self.s, self.wp, GROUP_SOLVE, c.refs
        (cx, cy), rad, centre = self._centre_radius(r[1])
        if r[0] in self.sk.lines:
            ln = self.sk.lines[r[0]]
            (ax, ay), (bx, by) = self._xy(ln.p1), self._xy(ln.p2)
            dx, dy = bx - ax, by - ay
            k = ((cx - ax) * dx + (cy - ay) * dy) / (dx * dx + dy * dy or 1.0)
            fx, fy = ax + k * dx, ay + k * dy
            ux, uy = fx - cx, fy - cy
            n = math.hypot(ux, uy) or 1.0
            touch = self._touch(cx + rad * ux / n, cy + rad * uy / n)
            s.addPointOnCircle(touch, self.rounds[r[1]], g)
            s.addPointOnLine(touch, self.lines[r[0]], wp, g)
            spoke = s.addLineSegment(self.pts[centre], touch, g)
            s.addPerpendicular(spoke, self.lines[r[0]], wp, g)
            return
        (c1x, c1y), r1, centre1 = self._centre_radius(r[0])
        ux, uy = cx - c1x, cy - c1y
        n = math.hypot(ux, uy)
        if n < 1e-9:
            raise Unsupported("tangent circles with the same centre")
        internal = bool(c.data and c.data[0] > 0.5)
        if internal and r1 < rad:      # the touch point is on the bigger circle's far side from the smaller centre
            tx, ty = cx - rad * ux / n, cy - rad * uy / n
        else:
            tx, ty = c1x + r1 * ux / n, c1y + r1 * uy / n
        touch = self._touch(tx, ty)
        s.addPointOnCircle(touch, self.rounds[r[0]], g)
        s.addPointOnCircle(touch, self.rounds[r[1]], g)
        through = s.addLineSegment(self.pts[centre1], self.pts[centre], g)
        s.addPointOnLine(touch, through, wp, g)

    # -- solve -----------------------------------------------------------------
    def solve(self) -> bool:
        return self.s.solve(GROUP_SOLVE, True, False) == 0

    def write_back(self) -> None:
        s = self.s
        for pid, p in self.sk.points.items():
            h = self.pts[pid]
            p.x = float(s.getParam(s.getEntityParam(h, 0)).val)
            p.y = float(s.getParam(s.getEntityParam(h, 1)).val)
        for cid, param in self.radius_params.items():
            self.sk.circles[cid].radius = float(s.getParam(param).val)


def solve(sketch, fixed_points=frozenset()) -> bool:
    """Try SolveSpace on the sketch. On success the sketch is updated and True is
    returned; otherwise the sketch is left exactly as it was."""
    if not available():
        return False
    from forgecad.sketch.constraints import _System
    constraints = sketch.constraints_list()
    try:
        bridge = _Bridge(sketch, fixed_points)
        for c in constraints:
            bridge.add(c)
        if not bridge.solve():
            return False
    except (Unsupported, KeyError):
        return False
    saved = ({pid: (p.x, p.y) for pid, p in sketch.points.items()},
             {cid: c.radius for cid, c in sketch.circles.items()})
    bridge.write_back()
    values = [v for p in sketch.points.values() for v in (p.x, p.y)] + [c.radius for c in sketch.circles.values()]
    ok = all(math.isfinite(v) and abs(v) < 1e9 for v in values)
    if ok:
        # ForgeCAD checks SolveSpace's answer against its own equations, including arc ends.
        system = _System(sketch, constraints, fixed_points)
        f, _owner = system.rows(system.m.x0)
        ok = (float((f ** 2).sum()) ** 0.5 if len(f) else 0.0) < ACCEPT
        ok = ok and all(c.radius > 0 for c in sketch.circles.values())
    if not ok:
        for pid, (x, y) in saved[0].items():
            sketch.points[pid].x, sketch.points[pid].y = x, y
        for cid, rad in saved[1].items():
            sketch.circles[cid].radius = rad
    return ok
