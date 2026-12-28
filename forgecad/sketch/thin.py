# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Thin walls from open (or closed) sketch chains, and walking along a chain.

A chain is the sketch's lines and arcs joined end to end. Its wall of thickness t
is bounded by the chain offset to each side (lines move parallel, arcs become
concentric arcs) joined at sharp corners by extending both offsets to meet, and,
for an open chain, closed by square ends. The wall's area is exactly the length
of its middle line times the thickness, which is checked.
"""
from __future__ import annotations

import math

from forgecad.core.errors import ProfileError
from forgecad.kernel.types import PathLoop, Region, Seg

TOL = 1e-9


def chain(sketch) -> tuple[list[Seg], bool]:
    """The sketch's (non-construction) lines and arcs as one ordered chain:
    (segments, closed). Circles are not part of a chain."""
    pieces = []
    for lid, ln in sketch.lines.items():
        if lid in sketch.construction:
            continue
        a, b = sketch.points[ln.p1], sketch.points[ln.p2]
        pieces.append((ln.p1, ln.p2, Seg((a.x, a.y), (b.x, b.y))))
    for aid, arc in sketch.arcs.items():
        if aid in sketch.construction:
            continue
        c, s, e = (sketch.points[i] for i in (arc.center, arc.start, arc.end))
        pieces.append((arc.start, arc.end, Seg((s.x, s.y), (e.x, e.y), (c.x, c.y), True)))
    if not pieces:
        raise ProfileError("The sketch has no lines or arcs to follow.")
    uses: dict[str, int] = {}
    for p, q, _s in pieces:
        uses[p] = uses.get(p, 0) + 1
        uses[q] = uses.get(q, 0) + 1
    if any(n > 2 for n in uses.values()):
        raise ProfileError("The sketch branches; a thin wall or path follows one chain of lines and arcs.")
    ends = [p for p, n in uses.items() if n == 1]
    if len(ends) not in (0, 2):
        raise ProfileError("The lines and arcs do not form one connected chain.")
    closed = not ends
    start = ends[0] if ends else pieces[0][0]
    order: list[Seg] = []
    left = list(pieces)
    here = start
    while left:
        for i, (p, q, seg) in enumerate(left):
            if p == here:
                order.append(seg)
                here = q
                break
            if q == here:
                order.append(seg.reversed())
                here = p
                break
        else:
            raise ProfileError("The lines and arcs do not form one connected chain.")
        left.pop(i)
    return order, closed


def length(segments) -> float:
    return sum(abs(s.sweep) * s.radius if s.is_arc else math.dist(s.start, s.end) for s in segments)


def _normal_at(seg: Seg, t: float):
    """Unit normal to the left of the direction of travel at parameter t."""
    if not seg.is_arc:
        dx, dy = seg.end[0] - seg.start[0], seg.end[1] - seg.start[1]
        d = math.hypot(dx, dy)
        return (-dy / d, dx / d)
    p = seg.point_at(t)
    c = seg.center
    rx, ry = p[0] - c[0], p[1] - c[1]
    r = math.hypot(rx, ry)
    # counter-clockwise travel: left is toward the centre
    return (-rx / r, -ry / r) if seg.ccw else (rx / r, ry / r)


def tangent_at(seg: Seg, t: float):
    n = _normal_at(seg, t)
    return (n[1], -n[0])


def _offset(seg: Seg, d: float) -> Seg:
    """The segment moved distance d to its left (an arc becomes concentric)."""
    if not seg.is_arc:
        n = _normal_at(seg, 0.0)
        return Seg((seg.start[0] + n[0] * d, seg.start[1] + n[1] * d), (seg.end[0] + n[0] * d, seg.end[1] + n[1] * d))
    n0, n1 = _normal_at(seg, 0.0), _normal_at(seg, 1.0)
    r_new = seg.radius - d if seg.ccw else seg.radius + d
    if r_new <= TOL:
        raise ProfileError("The wall is too thick for an arc of the chain (its inner side would vanish).")
    return Seg((seg.start[0] + n0[0] * d, seg.start[1] + n0[1] * d), (seg.end[0] + n1[0] * d, seg.end[1] + n1[1] * d),
               seg.center, seg.ccw)


def _meet(a: Seg, b: Seg, near):
    """Where offset pieces a (before) and b (after) meet near the corner point `near`."""
    if math.dist(a.end, b.start) < 1e-9:
        return a.end                                       # tangent join: they already meet
    cands = _intersections(a, b)
    if not cands:
        raise ProfileError("The wall's sides do not meet at a corner; the thickness is too large there.")
    return min(cands, key=lambda q: math.dist(q, near))


def _line_of(seg):
    return seg.start, (seg.end[0] - seg.start[0], seg.end[1] - seg.start[1])


def _intersections(a: Seg, b: Seg):
    """Intersections of the full line / circle carrying a and b."""
    if not a.is_arc and not b.is_arc:
        (p, u), (q, v) = _line_of(a), _line_of(b)
        den = u[0] * v[1] - u[1] * v[0]
        if abs(den) < 1e-15:
            return []
        t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / den
        return [(p[0] + u[0] * t, p[1] + u[1] * t)]
    if a.is_arc and b.is_arc:
        c1, r1, c2, r2 = a.center, a.radius, b.center, b.radius
        d = math.dist(c1, c2)
        if d < 1e-15 or d > r1 + r2 or d < abs(r1 - r2):
            return []
        x = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
        h = math.sqrt(max(r1 * r1 - x * x, 0.0))
        mx, my = c1[0] + x * (c2[0] - c1[0]) / d, c1[1] + x * (c2[1] - c1[1]) / d
        return [(mx + s * h * (c2[1] - c1[1]) / d, my - s * h * (c2[0] - c1[0]) / d) for s in (1, -1)]
    line, rnd = (a, b) if not a.is_arc else (b, a)
    (p, u), c, r = _line_of(line), rnd.center, rnd.radius
    fx, fy = p[0] - c[0], p[1] - c[1]
    A = u[0] * u[0] + u[1] * u[1]
    B = 2 * (fx * u[0] + fy * u[1])
    C = fx * fx + fy * fy - r * r
    disc = B * B - 4 * A * C
    if disc < 0:
        return []
    root = math.sqrt(disc)
    return [(p[0] + u[0] * t, p[1] + u[1] * t) for t in ((-B - root) / (2 * A), (-B + root) / (2 * A))]


def _retrim(seg: Seg, start, end) -> Seg:
    return Seg(start, end, seg.center, seg.ccw)


def _side(segments, d, closed) -> list[Seg]:
    """The chain offset by d to the left, corners joined."""
    off = [_offset(s, d) for s in segments]
    n = len(off)
    starts = [o.start for o in off]
    ends = [o.end for o in off]
    joins = range(n) if closed else range(1, n)
    for i in joins:
        prev = (i - 1) % n
        q = _meet(off[prev], off[i], segments[i].start)
        ends[prev], starts[i] = q, q
    return [_retrim(o, s, e) for o, s, e in zip(off, starts, ends)]


def thin_region(segments, closed: bool, thickness: float, side: str = "mid") -> Region:
    """The wall around a chain: "mid" centred on it, "left" or "right" of it (as the
    chain runs). Exact: its area is the chain length times the thickness."""
    if not thickness > TOL:
        raise ProfileError("The wall thickness must be greater than zero.")
    if side not in ("mid", "left", "right"):
        raise ProfileError("The wall goes mid, left or right of the chain.")
    lo, hi = {"mid": (-thickness / 2, thickness / 2), "left": (0.0, thickness), "right": (-thickness, 0.0)}[side]
    upper = _side(segments, hi, closed)
    lower = _side(segments, lo, closed)
    if closed:
        a, b = PathLoop(tuple(upper)), PathLoop(tuple(lower))
        outer, inner = (a, b) if a.area > b.area else (b, a)
        if outer.signed_area < 0:
            outer = outer.reversed()
        if inner.signed_area > 0:
            inner = inner.reversed()
        region = Region(outer, (inner,))
    else:
        back = [s.reversed() for s in reversed(lower)]
        loop = upper + [Seg(upper[-1].end, back[0].start)] + back + [Seg(back[-1].end, upper[0].start)]
        loop = [s for s in loop if math.dist(s.start, s.end) > 1e-12]
        outline = PathLoop(tuple(loop))
        if outline.signed_area < 0:
            outline = outline.reversed()
        region = Region(outline)
    # a mitred wall's area is its middle line's length times its thickness
    expected = length(_side(segments, (lo + hi) / 2, closed)) * thickness
    if abs(region.area - expected) > 1e-7 * max(1.0, expected):
        raise ProfileError("The wall overlaps itself (a corner or arc is too tight for that thickness).")
    return region


def walk(segments, distance: float):
    """(point, unit tangent) at `distance` along the chain from its start."""
    run = 0.0
    for seg in segments:
        L = abs(seg.sweep) * seg.radius if seg.is_arc else math.dist(seg.start, seg.end)
        if distance <= run + L + 1e-12 or seg is segments[-1]:
            t = min(max((distance - run) / L, 0.0), 1.0) if L > 0 else 0.0
            return seg.point_at(t), tangent_at(seg, t)
        run += L
    raise ProfileError("The chain is empty.")
