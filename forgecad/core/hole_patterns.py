# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding hole patterns: bolt circles, rows and rectangular grids among a body's holes.

Pure geometry on hole descriptions, so it works the same for any kernel. A hole is a
dict with "diameter", "entry" (x, y, z on its axis at the opening), "direction" (unit,
into the material), "depth", "through", "kind" (plain, counterbore, countersink). Holes
alike in every way but position are grouped; each group is tested as a circle, a row
or a grid, in that order.
"""

from __future__ import annotations

import math

TOL = 1e-4          # mm: positions must fit the pattern this closely
ANGLE_TOL = 1e-6    # degrees on unit vectors


def _norm(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _basis(d):
    """Two unit vectors across direction d."""
    a = (1.0, 0.0, 0.0) if abs(d[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _norm(_sub(a, tuple(_dot(a, d) * c for c in d)))
    v = (d[1] * u[2] - d[2] * u[1], d[2] * u[0] - d[0] * u[2], d[0] * u[1] - d[1] * u[0])
    return u, v


def _key(h):
    d = _norm(h["direction"])
    # a row of through holes drilled from either side is still one pattern: compare the line
    s = max(range(3), key=lambda i: abs(d[i]))
    if d[s] < 0:
        d = tuple(-c for c in d)
    return (round(h["diameter"], 4), h.get("kind", "plain"), bool(h.get("through")),
            None if h.get("through") else round(h.get("depth", 0.0), 4), tuple(round(c, 6) for c in d))


def groups(holes: list[dict]) -> list[list[int]]:
    """Indices of holes alike in all but position."""
    out: dict = {}
    for i, h in enumerate(holes):
        out.setdefault(_key(h), []).append(i)
    return list(out.values())


def _plane_points(holes, idx):
    d = _norm(holes[idx[0]]["direction"])
    s = max(range(3), key=lambda i: abs(d[i]))
    if d[s] < 0:
        d = tuple(-c for c in d)
    u, v = _basis(d)
    origin = holes[idx[0]]["entry"]
    pts = []
    for i in idx:
        r = _sub(holes[i]["entry"], origin)
        pts.append((_dot(r, u), _dot(r, v)))
    return d, u, v, origin, pts


def _circle(pts):
    """Least-squares circle (cx, cy, r) through 2D points, or None."""
    n = len(pts)
    sx = sum(p[0] for p in pts) / n
    sy = sum(p[1] for p in pts) / n
    q = [(p[0] - sx, p[1] - sy) for p in pts]
    suu = sum(a * a for a, _ in q)
    svv = sum(b * b for _, b in q)
    suv = sum(a * b for a, b in q)
    suuu = sum(a ** 3 for a, _ in q)
    svvv = sum(b ** 3 for _, b in q)
    suvv = sum(a * b * b for a, b in q)
    svuu = sum(b * a * a for a, b in q)
    det = suu * svv - suv * suv
    if abs(det) < 1e-18:
        return None
    rhs1, rhs2 = 0.5 * (suuu + suvv), 0.5 * (svvv + svuu)
    uc = (rhs1 * svv - rhs2 * suv) / det
    vc = (suu * rhs2 - suv * rhs1) / det
    r = math.sqrt(uc * uc + vc * vc + (suu + svv) / n)
    return sx + uc, sy + vc, r


def _cluster(values, tol=TOL):
    vals = sorted(values)
    out = [[vals[0]]]
    for x in vals[1:]:
        if x - out[-1][-1] <= tol:
            out[-1].append(x)
        else:
            out.append([x])
    return [sum(c) / len(c) for c in out]


def _even(values, tol=TOL):
    steps = [b - a for a, b in zip(values, values[1:])]
    return steps and all(abs(s - steps[0]) <= tol for s in steps), (steps[0] if steps else 0.0)


def classify(holes: list[dict], idx: list[int]) -> dict:
    """The pattern the holes `idx` (all alike) make."""
    h0 = holes[idx[0]]
    base = {"holes": list(idx), "count": len(idx), "diameter": h0["diameter"], "kind_of_hole": h0.get("kind", "plain"),
            "through": bool(h0.get("through")), "depth": h0.get("depth", 0.0)}
    if len(idx) == 1:
        return {**base, "pattern": "single"}
    d, u, v, origin, pts = _plane_points(holes, idx)
    to3 = lambda a, b: tuple(origin[k] + a * u[k] + b * v[k] for k in range(3))   # noqa: E731
    if len(idx) >= 3:
        c = _circle(pts)
        if c is not None and c[2] > 10 * TOL and all(abs(math.hypot(p[0] - c[0], p[1] - c[1]) - c[2]) <= TOL for p in pts):
            angles = sorted((math.degrees(math.atan2(p[1] - c[1], p[0] - c[0])) % 360.0, i)
                            for p, i in zip(pts, idx))
            gaps = [(b[0] - a[0]) for a, b in zip(angles, angles[1:])] + [angles[0][0] + 360.0 - angles[-1][0]]
            step = 360.0 / len(idx)
            equal = all(abs(g - step) <= 1e-4 for g in gaps)
            if not equal and len(idx) == 3:
                return {**base, "pattern": "group"}       # any three points lie on some circle
            return {**base, "pattern": "circle", "centre": to3(c[0], c[1]), "axis": d, "radius": c[2],
                    "equal": equal, "step": step if equal else None,
                    "order": [i for _a, i in angles]}
    # a row or a grid: frame along the line from the first hole to its nearest neighbour
    p0 = pts[0]
    near = min(pts[1:], key=lambda p: math.hypot(p[0] - p0[0], p[1] - p0[1]))
    ex = _norm((near[0] - p0[0], near[1] - p0[1], 0.0))[:2]

    def canonical(e):          # point the frame the same way whichever hole came first
        w = tuple(e[0] * u[k] + e[1] * v[k] for k in range(3))
        big = max(range(3), key=lambda k: abs(w[k]))
        return e if w[big] > 0 else (-e[0], -e[1])
    ex = canonical(ex)
    ey = canonical((-ex[1], ex[0]))
    loc = [((p[0] - p0[0]) * ex[0] + (p[1] - p0[1]) * ex[1], (p[0] - p0[0]) * ey[0] + (p[1] - p0[1]) * ey[1])
           for p in pts]
    us, vs = _cluster([a for a, _ in loc]), _cluster([b for _, b in loc])
    eu, su = _even(us)
    ev, sv = _even(vs)
    full = len(us) * len(vs) == len(idx)
    if full and (len(us) == 1 or eu) and (len(vs) == 1 or ev):
        dir1 = tuple(ex[0] * u[k] + ex[1] * v[k] for k in range(3))
        dir2 = tuple(ey[0] * u[k] + ey[1] * v[k] for k in range(3))
        first = to3(p0[0] + us[0] * ex[0] + vs[0] * ey[0], p0[1] + us[0] * ex[1] + vs[0] * ey[1])
        if len(vs) == 1 or len(us) == 1:
            n, s, direction = (len(us), su, dir1) if len(vs) == 1 else (len(vs), sv, dir2)
            return {**base, "pattern": "row", "spacing": s, "along": direction, "start": first}
        return {**base, "pattern": "grid", "spacing": su, "spacing2": sv, "count1": len(us), "count2": len(vs),
                "along": dir1, "across": dir2, "start": first}
    return {**base, "pattern": "group"}


def find_patterns(holes: list[dict]) -> list[dict]:
    """Every group of alike holes with the pattern it makes, biggest groups first."""
    found = [classify(holes, g) for g in groups(holes)]
    return sorted(found, key=lambda p: (-p["count"], -p["diameter"]))


def describe(p: dict, unit=lambda mm: f"{mm:.2f} mm") -> str:
    """One plain line for a pattern."""
    size = f"Ø {unit(p['diameter'])}" + ("" if p["kind_of_hole"] == "plain" else f" {p['kind_of_hole']}") + \
        (" through" if p["through"] else f", {unit(p['depth'])} deep")
    n = p["count"]
    if p["pattern"] == "single":
        return f"1 hole {size}"
    if p["pattern"] == "circle":
        c = ", ".join(f"{x:.3f}" for x in p["centre"])
        spread = f"{p['step']:.4g}° apart" if p["equal"] else "unevenly spaced"
        return f"{n} holes {size} on a Ø {unit(2 * p['radius'])} bolt circle, {spread} (centre {c})"
    if p["pattern"] == "row":
        return f"{n} holes {size} in a row, {unit(p['spacing'])} apart"
    if p["pattern"] == "grid":
        return (f"{n} holes {size} in a {p['count1']} x {p['count2']} grid, "
                f"{unit(p['spacing'])} by {unit(p['spacing2'])}")
    return f"{n} holes {size}, not in a regular pattern"


def moved_positions(holes: list[dict], p: dict, changes: dict) -> dict:
    """{hole index: (dx, dy, dz)} that turn pattern `p` into one with `changes`:
    circle: "radius" (bolt circle) and/or "rotate" (degrees about its axis);
    row: "spacing" (the first hole stays); grid: "spacing" and/or "spacing2"."""
    out = {}
    if p["pattern"] == "circle":
        r_new = changes.get("radius", p["radius"])
        turn = math.radians(changes.get("rotate", 0.0))
        if r_new <= 0:
            raise ValueError("The bolt circle must be bigger than zero.")
        c, a = p["centre"], p["axis"]
        u, v = _basis(a)
        for i in p["holes"]:
            e = holes[i]["entry"]
            r = _sub(e, c)
            x, y = _dot(r, u), _dot(r, v)
            ang = math.atan2(y, x) + turn
            along = _dot(r, a)
            new = tuple(c[k] + along * a[k] + r_new * (math.cos(ang) * u[k] + math.sin(ang) * v[k]) for k in range(3))
            out[i] = _sub(new, e)
        return out
    if p["pattern"] in ("row", "grid"):
        s1 = changes.get("spacing", p["spacing"])
        s2 = changes.get("spacing2", p.get("spacing2", 0.0))
        if s1 <= 0 or (p["pattern"] == "grid" and s2 <= 0):
            raise ValueError("The spacing must be more than zero.")
        start, a1 = p["start"], p["along"]
        a2 = p.get("across")
        for i in p["holes"]:
            r = _sub(holes[i]["entry"], start)
            k1 = round(_dot(r, a1) / p["spacing"])
            k2 = round(_dot(r, a2) / p["spacing2"]) if a2 is not None else 0
            # what is left (an offset along the hole axis, normally none) stays as it was
            rest = _sub(r, tuple(_dot(r, a1) * c for c in a1))
            if a2 is not None:
                rest = _sub(rest, tuple(_dot(r, a2) * c for c in a2))
            new = tuple(start[k] + k1 * s1 * a1[k] + (k2 * s2 * a2[k] if a2 is not None else 0.0) + rest[k]
                        for k in range(3))
            out[i] = _sub(new, holes[i]["entry"])
        return out
    raise ValueError("Only bolt circles, rows and grids can be respaced.")
