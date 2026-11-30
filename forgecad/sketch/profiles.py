"""Turn a sketch into closed regions that can be swept into solids.

Pure 2D computation, no kernel involved. A sketch is accepted only if every
line belongs to exactly one closed loop and no two boundaries touch or cross.
Nested loops alternate between material and hole (even-odd rule), so a circle
inside a rectangle becomes a hole and a circle inside that becomes an island.

Anything else raises ProfileError with a message that says what is wrong and
where, and with the ids of the offending entities.
"""
from __future__ import annotations

import math

from forgecad.core.errors import ProfileError
from forgecad.kernel.types import CircleLoop, Loop, PolyLoop, Pt2, Region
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


def _signed_area(pts: list[Pt2]) -> float:
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
               for i in range(len(pts))) / 2.0


def _poly_loops(sketch: Sketch) -> list[tuple[PolyLoop, tuple[str, ...]]]:
    """Chain lines into closed polygons. Returns (loop, line ids) pairs."""
    # Weld coincident points so separately drawn lines that meet do connect.
    canon: dict[str, int] = {}
    verts: list[Pt2] = []
    for pid in {p for ln in sketch.lines.values() for p in (ln.p1, ln.p2)}:
        pt = (sketch.points[pid].x, sketch.points[pid].y)
        for i, v in enumerate(verts):
            if math.hypot(pt[0] - v[0], pt[1] - v[1]) <= WELD_TOL:
                canon[pid] = i
                break
        else:
            canon[pid] = len(verts)
            verts.append(pt)

    adjacency: dict[int, list[tuple[str, int]]] = {}
    seen_pairs: dict[frozenset, str] = {}
    for lid, ln in sketch.lines.items():
        a, b = canon[ln.p1], canon[ln.p2]
        if a == b:
            raise ProfileError(f"Line {lid} has zero length.", (lid,))
        key = frozenset((a, b))
        if key in seen_pairs:
            raise ProfileError(
                f"Lines {seen_pairs[key]} and {lid} lie on top of each other between "
                f"{_fmt(verts[a])} and {_fmt(verts[b])}.", (seen_pairs[key], lid))
        seen_pairs[key] = lid
        adjacency.setdefault(a, []).append((lid, b))
        adjacency.setdefault(b, []).append((lid, a))

    for v, links in adjacency.items():
        ids = tuple(l for l, _ in links)
        if len(links) == 1:
            raise ProfileError(
                f"The profile is open: line {ids[0]} ends at {_fmt(verts[v])} without "
                f"connecting to another line.", ids)
        if len(links) > 2:
            raise ProfileError(
                f"The profile branches: {len(links)} lines meet at {_fmt(verts[v])}. "
                f"Each corner must join exactly two lines.", ids)

    loops: list[tuple[PolyLoop, tuple[str, ...]]] = []
    visited: set[str] = set()
    for start_lid, ln in sketch.lines.items():
        if start_lid in visited:
            continue
        start = canon[ln.p1]
        chain_pts, chain_ids = [start], []
        current, via = start, None
        while True:
            lid, nxt = next((l, n) for l, n in adjacency[current] if l != via)
            visited.add(lid)
            chain_ids.append(lid)
            via, current = lid, nxt
            if current == start:
                break
            chain_pts.append(current)
        pts = [verts[i] for i in chain_pts]
        ids = tuple(chain_ids)
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
            cross = _orient(a, b, c)
            dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
            if abs(cross) <= TOUCH_TOL * max(math.dist(a, b), math.dist(b, c)) and dot < 0:
                raise ProfileError(f"The profile folds back on itself at {_fmt(b)}.", ids)
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue  # first and last segments are neighbours
                if _seg_seg_dist(a, b, pts[j], pts[(j + 1) % n]) <= TOUCH_TOL:
                    raise ProfileError(
                        f"The profile crosses itself (lines {ids[i]} and {ids[j]}).", (ids[i], ids[j]))
        area = _signed_area(pts)
        if abs(area) < 1e-9:
            raise ProfileError("A closed loop of lines encloses no area.", ids)
        if area < 0:
            pts.reverse()
        loops.append((PolyLoop(tuple(pts)), ids))
    return loops


def _boundaries_touch(a: Loop, b: Loop) -> bool:
    if isinstance(a, CircleLoop) and isinstance(b, CircleLoop):
        d = math.hypot(a.cx - b.cx, a.cy - b.cy)
        return abs(a.r - b.r) - TOUCH_TOL <= d <= a.r + b.r + TOUCH_TOL
    if isinstance(a, CircleLoop):
        a, b = b, a
    assert isinstance(a, PolyLoop)
    pa = a.points
    if isinstance(b, CircleLoop):
        c = (b.cx, b.cy)
        for i, p in enumerate(pa):
            q = pa[(i + 1) % len(pa)]
            nearest = _pt_seg_dist(c, p, q)
            farthest = max(math.dist(c, p), math.dist(c, q))
            if nearest <= b.r + TOUCH_TOL and farthest >= b.r - TOUCH_TOL:
                return True
        return False
    pb = b.points
    return any(_seg_seg_dist(p, pa[(i + 1) % len(pa)], q, pb[(j + 1) % len(pb)]) <= TOUCH_TOL
               for i, p in enumerate(pa) for j, q in enumerate(pb))


def _sample(loop: Loop) -> Pt2:
    return (loop.cx + loop.r, loop.cy) if isinstance(loop, CircleLoop) else loop.points[0]


def _contains(loop: Loop, p: Pt2) -> bool:
    if isinstance(loop, CircleLoop):
        return math.hypot(p[0] - loop.cx, p[1] - loop.cy) < loop.r
    inside = False
    pts = loop.points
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

    loops: list[tuple[Loop, tuple[str, ...]]] = list(_poly_loops(sketch))
    for cid, c in sketch.circles.items():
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
