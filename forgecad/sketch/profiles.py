# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Turn a sketch into closed regions that can be swept into solids.

Pure 2D computation, no kernel involved. A sketch is accepted only if every
line and arc belongs to exactly one closed loop and no two boundaries touch
or cross. Nested loops alternate between material and hole (even-odd rule),
so a circle inside a rectangle becomes a hole and a circle inside that becomes
an island.

Anything else raises ProfileError with a message that says what is wrong and
where, and with the ids of the offending entities.

Intersection tests on arcs use a fine polyline (chordal error 1e-5 mm, at
most 512 pieces per arc). Very large arcs that nearly touch something can
therefore slip past this check; the kernel's own validity check is the
backstop and rejects the resulting solid.
"""
from __future__ import annotations

import math

from forgecad.core.errors import ProfileError
from forgecad.kernel.types import CircleLoop, Loop, PathLoop, PolyLoop, Pt2, Region, Seg
from forgecad.sketch.sketch import Sketch

WELD_TOL = 1e-7   # points closer than this are the same vertex (mm)
TOUCH_TOL = 1e-7  # boundaries closer than this are treated as touching (mm)


def _fmt(p: Pt2) -> str:
    return f"({p[0]:.4g}, {p[1]:.4g})"


def _pt_seg_dist(p: Pt2, a: Pt2, b: Pt2) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    len2 = dx * dx + dy * dy
    t = 0.0 if len2 == 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _orient(a: Pt2, b: Pt2, c: Pt2) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _seg_seg_dist(a: Pt2, b: Pt2, c: Pt2, d: Pt2) -> float:
    o1, o2, o3, o4 = _orient(a, b, c), _orient(a, b, d), _orient(c, d, a), _orient(c, d, b)
    if ((o1 > 0) != (o2 > 0)) and ((o3 > 0) != (o4 > 0)) and 0.0 not in (o1, o2, o3, o4):
        return 0.0
    return min(_pt_seg_dist(a, c, d), _pt_seg_dist(b, c, d), _pt_seg_dist(c, a, b), _pt_seg_dist(d, a, b))


def _boxes(pts: list[Pt2]) -> list[tuple[float, float, float, float]]:
    n = len(pts)
    return [(min(pts[i][0], pts[(i + 1) % n][0]), min(pts[i][1], pts[(i + 1) % n][1]),
             max(pts[i][0], pts[(i + 1) % n][0]), max(pts[i][1], pts[(i + 1) % n][1])) for i in range(n)]


def _near(b1, b2, tol: float) -> bool:
    return b1[0] <= b2[2] + tol and b2[0] <= b1[2] + tol and b1[1] <= b2[3] + tol and b2[1] <= b1[3] + tol


# --- chaining lines and arcs into loops -----------------------------------
def _edges(sketch: Sketch):
    """(edge id, start point id, end point id, arc centre or None) for every line and arc."""
    skip = sketch.construction
    out = [(lid, ln.p1, ln.p2, None) for lid, ln in sketch.lines.items() if lid not in skip]
    for aid, arc in sketch.arcs.items():
        if aid in skip:
            continue
        c = sketch.points[arc.center]
        out.append((aid, arc.start, arc.end, (c.x, c.y)))
    return out


def _path_loops(sketch: Sketch) -> list[tuple[Loop, tuple[str, ...]]]:
    edges = _edges(sketch)
    # Weld coincident points so separately drawn pieces that meet do connect.
    canon: dict[str, int] = {}
    verts: list[Pt2] = []
    for pid in sorted({p for _e, a, b, _c in edges for p in (a, b)}):
        pt = (sketch.points[pid].x, sketch.points[pid].y)
        for i, v in enumerate(verts):
            if math.hypot(pt[0] - v[0], pt[1] - v[1]) <= WELD_TOL:
                canon[pid] = i
                break
        else:
            canon[pid] = len(verts)
            verts.append(pt)

    adjacency: dict[int, list[tuple[str, int]]] = {}
    info: dict[str, tuple[int, int, Pt2 | None]] = {}
    seen_lines: dict[frozenset, str] = {}
    for eid, p1, p2, centre in edges:
        a, b = canon[p1], canon[p2]
        if a == b:
            raise ProfileError(f"{eid} starts and ends at the same point.", (eid,))
        if centre is None:
            key = frozenset((a, b))
            if key in seen_lines:
                raise ProfileError(
                    f"Lines {seen_lines[key]} and {eid} lie on top of each other between "
                    f"{_fmt(verts[a])} and {_fmt(verts[b])}.", (seen_lines[key], eid))
            seen_lines[key] = eid
        info[eid] = (a, b, centre)
        adjacency.setdefault(a, []).append((eid, b))
        adjacency.setdefault(b, []).append((eid, a))

    for v, links in adjacency.items():
        ids = tuple(e for e, _ in links)
        if len(links) == 1:
            raise ProfileError(
                f"The profile is open: {ids[0]} ends at {_fmt(verts[v])} without connecting "
                "to another line or arc.", ids)
        if len(links) > 2:
            raise ProfileError(
                f"The profile branches: {len(links)} lines/arcs meet at {_fmt(verts[v])}. "
                "Each corner must join exactly two.", ids)

    loops: list[tuple[Loop, tuple[str, ...]]] = []
    visited: set[str] = set()
    for start_eid, _p1, _p2, _c in edges:
        if start_eid in visited:
            continue
        start = info[start_eid][0]
        segs: list[Seg] = []
        ids: list[str] = []
        current, via = start, None
        while True:
            eid, nxt = next((e, n) for e, n in adjacency[current] if e != via)
            if eid in visited and eid != via:
                break
            visited.add(eid)
            a, b, centre = info[eid]
            forward = (a == current)
            if centre is None:
                segs.append(Seg(verts[current], verts[nxt]))
            else:   # arcs are stored counter-clockwise from their start point
                segs.append(Seg(verts[current], verts[nxt], centre, ccw=forward))
            ids.append(eid)
            via, current = eid, nxt
            if current == start:
                break
        loops.append(_finish_loop(segs, tuple(ids)))
    return loops


def _finish_loop(segs: list[Seg], ids: tuple[str, ...]) -> tuple[Loop, tuple[str, ...]]:
    # Polyline approximation, remembering which entity each piece came from.
    pts: list[Pt2] = []
    piece_ids: list[str] = []
    for seg, eid in zip(segs, ids):
        part = seg.polyline()
        pts += part
        piece_ids += [eid] * len(part)
    n = len(pts)
    boxes = _boxes(pts)
    for i in range(n):
        a, b, c = pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        cross = _orient(a, b, c)
        dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
        if abs(cross) <= TOUCH_TOL * max(math.dist(a, b), math.dist(b, c)) and dot < 0:
            raise ProfileError(f"The profile folds back on itself at {_fmt(b)}.", ids)
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # first and last pieces are neighbours
            if not _near(boxes[i], boxes[j], TOUCH_TOL):
                continue
            if _seg_seg_dist(a, b, pts[j], pts[(j + 1) % n]) <= TOUCH_TOL:
                pair = tuple(dict.fromkeys((piece_ids[i], piece_ids[j])))
                raise ProfileError(f"The profile crosses or touches itself ({' and '.join(pair)}).", pair)

    if all(not s.is_arc for s in segs):
        signed = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(pts, pts[1:] + pts[:1])) / 2.0
        if abs(signed) < 1e-9:
            raise ProfileError("A closed loop encloses no area.", ids)
        poly = [s.start for s in segs]
        return PolyLoop(tuple(poly if signed > 0 else reversed(poly))), ids
    loop = PathLoop(tuple(segs))
    signed = loop.signed_area
    if abs(signed) < 1e-9:
        raise ProfileError("A closed loop encloses no area.", ids)
    return (loop if signed > 0 else loop.reversed()), ids


# --- relations between loops ---------------------------------------------
def _poly(loop: Loop) -> list[Pt2]:
    return list(loop.points) if isinstance(loop, PolyLoop) else loop.polyline()


def _boundaries_touch(a: Loop, b: Loop) -> bool:
    if isinstance(a, CircleLoop) and isinstance(b, CircleLoop):
        d = math.hypot(a.cx - b.cx, a.cy - b.cy)
        return abs(a.r - b.r) - TOUCH_TOL <= d <= a.r + b.r + TOUCH_TOL
    if isinstance(a, CircleLoop):
        a, b = b, a
    pa = _poly(a)
    if isinstance(b, CircleLoop):
        c = (b.cx, b.cy)
        for i, p in enumerate(pa):
            q = pa[(i + 1) % len(pa)]
            nearest = _pt_seg_dist(c, p, q)
            farthest = max(math.dist(c, p), math.dist(c, q))
            if nearest <= b.r + TOUCH_TOL and farthest >= b.r - TOUCH_TOL:
                return True
        return False
    pb = _poly(b)
    ba, bb = _boxes(pa), _boxes(pb)
    for i, p in enumerate(pa):
        for j, q in enumerate(pb):
            if _near(ba[i], bb[j], TOUCH_TOL) and \
                    _seg_seg_dist(p, pa[(i + 1) % len(pa)], q, pb[(j + 1) % len(pb)]) <= TOUCH_TOL:
                return True
    return False


def _sample(loop: Loop) -> Pt2:
    if isinstance(loop, CircleLoop):
        return (loop.cx + loop.r, loop.cy)
    if isinstance(loop, PolyLoop):
        return loop.points[0]
    return loop.segments[0].start


def _contains(loop: Loop, p: Pt2) -> bool:
    if isinstance(loop, CircleLoop):
        return math.hypot(p[0] - loop.cx, p[1] - loop.cy) < loop.r
    inside = False
    pts = _poly(loop)
    for i, a in enumerate(pts):
        b = pts[(i + 1) % len(pts)]
        if (a[1] > p[1]) != (b[1] > p[1]):
            if p[0] < a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                inside = not inside
    return inside


def extract_regions(sketch: Sketch) -> list[Region]:
    """Return the closed regions of a sketch, or raise ProfileError."""
    if sketch.is_empty():
        raise ProfileError("The sketch is empty. Add a closed shape before using it.")
    if not sketch.has_profile_geometry():
        raise ProfileError("The sketch has only construction geometry. Add a closed shape.")

    loops: list[tuple[Loop, tuple[str, ...]]] = list(_path_loops(sketch))
    for cid, c in sketch.circles.items():
        if cid in sketch.construction:
            continue
        centre = sketch.points[c.center]
        loops.append((CircleLoop(centre.x, centre.y, c.radius), (cid,)))

    for i in range(len(loops)):
        for j in range(i + 1, len(loops)):
            if _boundaries_touch(loops[i][0], loops[j][0]):
                ids = loops[i][1] + loops[j][1]
                raise ProfileError(
                    "Two shapes in the sketch touch or overlap "
                    f"({', '.join(loops[i][1])} and {', '.join(loops[j][1])}). "
                    "Shapes must be clearly separate or one fully inside the other.", ids)

    # Boundaries never touch, so one boundary point decides containment.
    containers = [[j for j in range(len(loops)) if j != i and _contains(loops[j][0], _sample(loops[i][0]))]
                  for i in range(len(loops))]
    depth = [len(c) for c in containers]
    holes: dict[int, list[Loop]] = {i: [] for i in range(len(loops)) if depth[i] % 2 == 0}
    for i in range(len(loops)):
        if depth[i] % 2 == 1:
            parent = max(containers[i], key=lambda j: depth[j])
            holes[parent].append(loops[i][0])
    return [Region(loops[i][0], tuple(h)) for i, h in holes.items()]


def extract_path(sketch: Sketch) -> list[Seg]:
    """The sketch's lines and arcs (not construction) as one ordered chain, for sweeps.
    Open chains run from one free end to the other; closed chains are allowed."""
    edges = _edges(sketch)
    if not edges or sketch.circles.keys() - sketch.construction:
        raise ProfileError("A sweep path must be a chain of lines and arcs (no circles).")
    canon: dict[str, int] = {}
    verts: list[Pt2] = []
    for pid in sorted({p for _e, a, b, _c in edges for p in (a, b)}):
        pt = (sketch.points[pid].x, sketch.points[pid].y)
        for i, v in enumerate(verts):
            if math.hypot(pt[0] - v[0], pt[1] - v[1]) <= WELD_TOL:
                canon[pid] = i
                break
        else:
            canon[pid] = len(verts)
            verts.append(pt)
    adjacency: dict[int, list[tuple[str, int, int, Pt2 | None]]] = {}
    for eid, p1, p2, centre in edges:
        a, b = canon[p1], canon[p2]
        adjacency.setdefault(a, []).append((eid, b, a, centre))
        adjacency.setdefault(b, []).append((eid, a, a, centre))
    if any(len(v) > 2 for v in adjacency.values()):
        raise ProfileError("The sweep path branches; it must be a single chain.")
    ends = [v for v, links in adjacency.items() if len(links) == 1]
    if len(ends) not in (0, 2):
        raise ProfileError("The sweep path must be one connected chain.")
    start = ends[0] if ends else next(iter(adjacency))
    segs: list[Seg] = []
    current, via = start, None
    while True:
        nxt = [l for l in adjacency[current] if l[0] != via]
        if not nxt:
            break
        eid, other, arc_start, centre = nxt[0]
        if centre is None:
            segs.append(Seg(verts[current], verts[other]))
        else:
            segs.append(Seg(verts[current], verts[other], centre, ccw=(arc_start == current)))
        via, current = eid, other
        if current == start:
            break
    if len(segs) != len(edges):
        raise ProfileError("The sweep path must be one connected chain.")
    return segs
