# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Recognise lines, circles and arcs among projected spline curves.

Many IGES files (Solid Edge's among them) store every edge as a spline, so a hole
seen end on projects as a spline that happens to be round. A drawing needs real
circles to snap to centres and to dimension radii, so each projected polyline is
tested: points within `tol` mm of a straight line become a line, within `tol` of
a circle become a circle (closed) or arc. Arcs that share a centre and radius and
together go all the way round become one circle. Anything else stays as drawn.
"""
from __future__ import annotations

import math

import numpy as np

TOL = 1e-3          # mm; values print to 0.001 in (0.0254 mm) at most
GROUP_TOL = 5e-3    # mm: pieces of one circle fitted together (spline exports are not exact)


def _fit_circle(p: np.ndarray):
    """Least-squares circle (algebraic start, then geometric Gauss-Newton)."""
    A = np.column_stack([2 * p[:, 0], 2 * p[:, 1], np.ones(len(p))])
    b = (p ** 2).sum(axis=1)
    try:
        (cx, cy, c), *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    r2 = c + cx * cx + cy * cy
    if not r2 > 0:
        return None
    x = np.array([cx, cy, math.sqrt(r2)])
    for _ in range(10):
        d = p - x[:2]
        dist = np.hypot(d[:, 0], d[:, 1])
        if np.any(dist < 1e-12):
            return None
        res = dist - x[2]
        J = np.column_stack([-d[:, 0] / dist, -d[:, 1] / dist, -np.ones(len(p))])
        step, *_ = np.linalg.lstsq(J, -res, rcond=None)
        x += step
        if np.max(np.abs(step)) < 1e-12:
            break
    return x


def recognise_one(e, tol: float = TOL):
    if e[0] != "poly":
        return e
    p = np.array(e[1], float)
    if len(p) < 2:
        return e
    closed = math.hypot(*(p[0] - p[-1])) <= tol
    chord = p[-1] - p[0]
    L = math.hypot(*chord)
    if not closed and L > tol:
        u = chord / L
        off = np.abs((p - p[0]) @ np.array([-u[1], u[0]]))
        if off.max() <= tol:
            return ("line", tuple(p[0]), tuple(p[-1]))
    if len(p) < 4:
        return e
    fit = _fit_circle(p)
    if fit is None:
        return e
    cx, cy, r = fit
    if r > 1e5 or r < tol:
        return e
    if np.max(np.abs(np.hypot(p[:, 0] - cx, p[:, 1] - cy) - r)) > tol:
        return e
    ang = np.unwrap(np.arctan2(p[:, 1] - cy, p[:, 0] - cx))
    turn = math.degrees(abs(ang[-1] - ang[0]))
    steps = np.diff(ang)
    if steps.size and not (np.all(steps >= -1e-9) or np.all(steps <= 1e-9)):
        return e                                  # it doubles back: not one sweep round a centre
    if closed:
        return ("circle", (cx, cy), r) if turn >= 359.0 else e
    if turn < 1.0 and r > 1e3 * max(L, tol):
        return e                                  # practically straight but not within tol: leave it
    a0, a1 = math.degrees(ang[0]), math.degrees(ang[-1])
    if a1 < a0:                                   # drawn clockwise: same arc counter-clockwise
        a0, a1 = a1, a0
    if a1 - a0 >= 360.0 - 1e-6:
        return ("circle", (cx, cy), r)
    return ("arc", (cx, cy), r, a0 % 360.0, a1 % 360.0)


def recognise(entities: list, tol: float = TOL) -> list:
    out = [recognise_one(e, tol) for e in entities]
    _unify_circles(entities, out, max(tol, GROUP_TOL))
    # arcs on one circle that go all the way round become that circle
    groups: dict = {}
    for i, e in enumerate(out):
        if e[0] == "arc":
            key = (round(e[1][0] / (10 * tol)), round(e[1][1] / (10 * tol)), round(e[2] / (10 * tol)))
            groups.setdefault(key, []).append(i)
    drop = set()
    for idx in groups.values():
        sweep = sum(((out[i][4] - out[i][3]) % 360.0) or 360.0 for i in idx)
        if len(idx) > 1 and abs(sweep - 360.0) <= 0.05:
            first = out[idx[0]]
            out[idx[0]] = ("circle", first[1], first[2])
            drop.update(idx[1:])
    return [e for i, e in enumerate(out) if i not in drop]


def _unify_circles(source: list, out: list, tol: float) -> None:
    """Short spline pieces of one circle each fit a slightly different circle; pieces
    whose fits nearly agree are fitted again together, and when all their points lie
    within `tol` of one circle they all take that circle (so a hole reads the same
    wherever it is clicked)."""
    arcs = [i for i, e in enumerate(out) if e[0] in ("arc", "circle") and source[i][0] == "poly"]
    arcs.sort(key=lambda i: -len(source[i][1]))
    done = set()
    for i in arcs:
        if i in done:
            continue
        c0, r0 = np.array(out[i][1]), out[i][2]
        near = 0.02 * r0 + 0.05
        members = [j for j in arcs if j not in done
                   and abs(out[j][2] - r0) <= near and np.hypot(*(np.array(out[j][1]) - c0)) <= near]
        if len(members) < 2:
            continue
        pts = np.concatenate([np.array(source[j][1], float) for j in members])
        fit = _fit_circle(pts)
        if fit is None:
            continue
        cx, cy, r = fit
        if np.max(np.abs(np.hypot(pts[:, 0] - cx, pts[:, 1] - cy) - r)) > tol:
            continue
        for j in members:
            e = out[j]
            if e[0] == "circle":
                out[j] = ("circle", (cx, cy), r)
            else:
                q = np.array(source[j][1], float)
                ang = np.unwrap(np.arctan2(q[:, 1] - cy, q[:, 0] - cx))
                a0, a1 = sorted((math.degrees(ang[0]), math.degrees(ang[-1])))
                out[j] = ("arc", (cx, cy), r, a0 % 360.0, a1 % 360.0)
            done.add(j)
