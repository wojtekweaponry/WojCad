# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""3D milling: parallel (raster) finishing with a drop cutter, and its G-code.

The drop-cutter is the classic algorithm (the one opencamlib uses, written here
from the geometry, since opencamlib has no wheels for current Python): at each
XY point the cutter is lowered along Z until it first touches the part's
triangle mesh. Three kinds of contact are tested against every triangle and the
highest wins:

- a triangle vertex,
- the inside of a triangle (the cutter resting on its plane),
- a triangle edge.

Ball-end mills (diameter D, tip at the bottom of the ball) and flat end mills are
supported. All formulas are exact for the mesh; the mesh itself is within the
tessellation tolerance of the true surface (fine quality: 0.01 mm), so the path
is within that of an exact path. Nothing here needs OCCT: the mesh comes through
the verified STL path.

Toolpath heights are tool-tip Z. Below the part the cutter stops at `floor`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from forgecad.core.errors import ExchangeError

NO_CONTACT = -np.inf


@dataclass
class Tool:
    kind: str = "ball"          # "ball" | "flat"
    diameter: float = 6.0       # mm

    def __post_init__(self):
        if self.kind not in ("ball", "flat"):
            raise ExchangeError("The cutter must be a ball-end or a flat end mill.")
        if not self.diameter > 0:
            raise ExchangeError("The cutter diameter must be greater than zero.")

    @property
    def radius(self) -> float:
        return self.diameter / 2.0


@dataclass
class RasterSettings:
    stepover: float = 0.5       # mm between passes
    step: float = 0.25          # mm between points along a pass
    direction: str = "X"        # passes run along X or Y
    margin: float | None = None  # mm beyond the part outline; default: the tool radius
    floor: float | None = None  # lowest tool-tip Z; default: the bottom of the part
    safe_z: float = 5.0         # mm above the top of the part for rapids
    feed: float = 1000.0        # mm/min cutting
    plunge: float = 300.0       # mm/min plunging
    spindle: float = 12000.0    # rpm
    decimals: int = 4
    tolerance: float = 0.002    # mm: points in line within this are merged
    notes: list[str] = field(default_factory=list)


def as_array(triangles) -> np.ndarray:
    tris = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
    if len(tris) == 0:
        raise ExchangeError("The part has no surface to machine.")
    return tris


# ---- drop-cutter ---------------------------------------------------------------------------
def _vertex_ball(v, x, y, r):
    dx = x[:, None] - v[None, :, 0]
    dy = y[:, None] - v[None, :, 1]
    d2 = dx * dx + dy * dy
    h = np.sqrt(np.clip(r * r - d2, 0.0, None))
    z = v[None, :, 2] + h - r                     # tip = centre - r
    return np.where(d2 <= r * r, z, NO_CONTACT).max(axis=1)


def _vertex_flat(v, x, y, r):
    dx = x[:, None] - v[None, :, 0]
    dy = y[:, None] - v[None, :, 1]
    d2 = dx * dx + dy * dy
    return np.where(d2 <= r * r, v[None, :, 2], NO_CONTACT).max(axis=1)


def _inside(p, a, b, c, n):
    """Points p (N, M, 3) inside triangles a, b, c (M, 3) with normals n (M, 3)."""
    eps = 1e-12
    s0 = np.einsum("nmk,mk->nm", np.cross(b - a, p - a[None]), n)
    s1 = np.einsum("nmk,mk->nm", np.cross(c - b, p - b[None]), n)
    s2 = np.einsum("nmk,mk->nm", np.cross(a - c, p - c[None]), n)
    return (s0 >= -eps) & (s1 >= -eps) & (s2 >= -eps)


def _facets(tris):
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    n = np.cross(b - a, c - a)
    length = np.linalg.norm(n, axis=1)
    keep = length > 1e-15
    a, b, c, n = a[keep], b[keep], c[keep], n[keep] / length[keep, None]
    flip = n[:, 2] < 0
    n[flip] *= -1.0                                # contact is from above: use the upward normal
    up = n[:, 2] > 1e-12                           # vertical facets are reached through their edges
    return a[up], b[up], c[up], n[up]


def _facet_ball(f, x, y, r):
    a, b, c, n = f
    if len(a) == 0:
        return np.full(len(x), NO_CONTACT)
    d = np.einsum("mk,mk->m", n, a)
    zc = (d[None] + r - n[None, :, 0] * x[:, None] - n[None, :, 1] * y[:, None]) / n[None, :, 2]
    contact = np.stack([x[:, None] - r * n[None, :, 0], y[:, None] - r * n[None, :, 1], zc - r * n[None, :, 2]], axis=-1)
    ok = _inside(contact, a, b, c, n)
    return np.where(ok, zc - r, NO_CONTACT).max(axis=1)


def _facet_flat(f, x, y, r):
    a, b, c, n = f
    if len(a) == 0:
        return np.full(len(x), NO_CONTACT)
    d = np.einsum("mk,mk->m", n, a)
    hxy = np.hypot(n[:, 0], n[:, 1])
    ux = np.where(hxy > 1e-15, n[:, 0] / np.where(hxy > 1e-15, hxy, 1.0), 0.0)
    uy = np.where(hxy > 1e-15, n[:, 1] / np.where(hxy > 1e-15, hxy, 1.0), 0.0)
    # the rim point furthest down the slope touches first
    px = x[:, None] - r * ux[None]
    py = y[:, None] - r * uy[None]
    pz = (d[None] - n[None, :, 0] * px - n[None, :, 1] * py) / n[None, :, 2]
    ok = _inside(np.stack([px, py, pz], axis=-1), a, b, c, n)
    # flat facets: the cutter centre over the facet touches at its height
    cz = (d[None] - n[None, :, 0] * x[:, None] - n[None, :, 1] * y[:, None]) / n[None, :, 2]
    centre_ok = _inside(np.stack([x[:, None] + 0 * cz, y[:, None] + 0 * cz, cz], axis=-1), a, b, c, n)
    z = np.where(ok, pz, NO_CONTACT)
    z = np.maximum(z, np.where(centre_ok & (hxy[None] <= 1e-15), cz, NO_CONTACT))
    return z.max(axis=1)


def _edges(tris):
    """Start and end points of every triangle edge (shared edges appear twice; harmless)."""
    e = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    return e[:, 0], e[:, 1]


def _edge_ball(p0, p1, x, y, r):
    """Centre heights where the ball touches the edge segments (cylinder of radius r about each edge)."""
    u = p1 - p0
    uu = np.einsum("mk,mk->m", u, u)
    keep = uu > 1e-24
    p0, u, uu = p0[keep], u[keep], uu[keep]
    # w = C - p0 with C = (x, y, z): |w|^2 - (w.u)^2/uu = r^2, quadratic in z
    wx = x[:, None] - p0[None, :, 0]
    wy = y[:, None] - p0[None, :, 1]
    z0 = p0[None, :, 2]
    ux, uy, uz = u[None, :, 0], u[None, :, 1], u[None, :, 2]
    # write w_z = z - z0 = s
    # |w|^2 = wx^2 + wy^2 + s^2 ; w.u = wx ux + wy uy + s uz = k + s uz
    k = wx * ux + wy * uy
    A = 1.0 - uz * uz / uu[None]
    B = -2.0 * k * uz / uu[None]
    C = wx * wx + wy * wy - k * k / uu[None] - r * r
    vertical = A < 1e-12
    disc = B * B - 4.0 * A * C
    safe_a = np.where(vertical, 1.0, A)
    s = (-B + np.sqrt(np.clip(disc, 0.0, None))) / (2.0 * safe_a)
    t = (k + s * uz) / uu[None]
    ok = (~vertical) & (disc >= 0.0) & (t >= 0.0) & (t <= 1.0)
    return np.where(ok, z0 + s - r, NO_CONTACT).max(axis=1)


def _edge_flat(p0, p1, x, y, r):
    """Highest point of each edge within the cutter's disk (in plan)."""
    u = p1 - p0
    a = u[:, 0] ** 2 + u[:, 1] ** 2
    keep = a > 1e-24                              # vertical edges are covered by their vertices
    p0, u, a = p0[keep], u[keep], a[keep]
    dx = p0[None, :, 0] - x[:, None]
    dy = p0[None, :, 1] - y[:, None]
    b = 2.0 * (dx * u[None, :, 0] + dy * u[None, :, 1])
    c = dx * dx + dy * dy - r * r
    disc = b * b - 4.0 * a[None] * c
    root = np.sqrt(np.clip(disc, 0.0, None))
    t0 = np.clip((-b - root) / (2.0 * a[None]), 0.0, 1.0)
    t1 = np.clip((-b + root) / (2.0 * a[None]), 0.0, 1.0)
    ok = (disc >= 0.0) & (t0 < t1 + 1e-15) & ((-b + root) / (2.0 * a[None]) >= 0.0) & ((-b - root) / (2.0 * a[None]) <= 1.0)
    z = np.maximum(p0[None, :, 2] + t0 * u[None, :, 2], p0[None, :, 2] + t1 * u[None, :, 2])
    return np.where(ok, z, NO_CONTACT).max(axis=1)


def drop_cutter(triangles, tool: Tool, points, chunk: int = 4000) -> np.ndarray:
    """Tool-tip Z at each XY point where the cutter first touches the mesh, -inf where it
    touches nothing. `points` is (N, 2)."""
    tris = as_array(triangles)
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    r = tool.radius
    out = np.full(len(pts), NO_CONTACT)
    lo, hi = tris[:, :, :2].min(axis=1), tris[:, :, :2].max(axis=1)
    verts = np.unique(tris.reshape(-1, 3), axis=0)
    e0, e1 = _edges(tris)
    budget = max(1, chunk * 64 // max(1, len(tris)))   # points per block, to bound memory
    for start in range(0, len(pts), budget):
        block = pts[start:start + budget]
        x, y = block[:, 0], block[:, 1]
        # triangles whose plan box is within reach of any point in the block
        near = ((lo[:, 0] <= x.max() + r) & (hi[:, 0] >= x.min() - r)
                & (lo[:, 1] <= y.max() + r) & (hi[:, 1] >= y.min() - r))
        if not near.any():
            continue
        sub = tris[near]
        sv = verts[(verts[:, 0] >= x.min() - r) & (verts[:, 0] <= x.max() + r)
                   & (verts[:, 1] >= y.min() - r) & (verts[:, 1] <= y.max() + r)]
        e_near = np.concatenate([near, near, near])
        f = _facets(sub)
        if tool.kind == "ball":
            z = np.maximum.reduce([_vertex_ball(sv, x, y, r) if len(sv) else np.full(len(x), NO_CONTACT),
                                   _facet_ball(f, x, y, r), _edge_ball(e0[e_near], e1[e_near], x, y, r)])
        else:
            z = np.maximum.reduce([_vertex_flat(sv, x, y, r) if len(sv) else np.full(len(x), NO_CONTACT),
                                   _facet_flat(f, x, y, r), _edge_flat(e0[e_near], e1[e_near], x, y, r)])
        out[start:start + len(block)] = z
    return out


# ---- raster finishing ----------------------------------------------------------------------
def raster(triangles, tool: Tool, settings: RasterSettings | None = None) -> list[np.ndarray]:
    """Zig-zag passes over the part: a list of (K, 3) arrays of tool-tip points."""
    s = settings or RasterSettings()
    if not s.stepover > 0 or not s.step > 0:
        raise ExchangeError("Stepover and step must be greater than zero.")
    if s.stepover > tool.diameter:
        raise ExchangeError("The stepover is larger than the cutter; it would leave ridges of stock.")
    if s.direction not in ("X", "Y"):
        raise ExchangeError("Passes run along X or Y.")
    tris = as_array(triangles)
    lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
    margin = tool.radius if s.margin is None else s.margin
    floor = lo[2] if s.floor is None else s.floor
    along, across = (0, 1) if s.direction == "X" else (1, 0)
    a0, a1 = lo[along] - margin, hi[along] + margin
    c0, c1 = lo[across] - margin, hi[across] + margin
    n_along = max(2, int(math.ceil((a1 - a0) / s.step)) + 1)
    n_across = max(1, int(math.ceil((c1 - c0) / s.stepover)) + 1)
    if n_along * n_across > 4_000_000:
        raise ExchangeError("That would be more than 4 million points; use a larger step or stepover.")
    av = np.linspace(a0, a1, n_along)
    cv = np.linspace(c0, c1, n_across)
    passes = []
    for i, c in enumerate(cv):
        line = av if i % 2 == 0 else av[::-1]
        pts = np.empty((len(line), 2))
        pts[:, along], pts[:, across] = line, c
        z = np.maximum(drop_cutter(tris, tool, pts), floor)
        passes.append(_simplify(np.column_stack([pts, z]), s.tolerance))
    return passes


def _simplify(path: np.ndarray, tol: float) -> np.ndarray:
    """Drop points that lie within `tol` of the straight line through their neighbours."""
    if len(path) < 3 or tol <= 0:
        return path
    keep = [0]
    for i in range(1, len(path) - 1):
        a, b = path[keep[-1]], path[i + 1]
        ab = b - a
        L = np.linalg.norm(ab)
        if L < 1e-12:
            continue
        # every point skipped since the last kept one must stay close to the chord a-b
        seg = path[keep[-1] + 1:i + 1]
        dist = np.linalg.norm(np.cross(seg - a, ab), axis=1) / L
        if dist.max() > tol:
            keep.append(i)
    keep.append(len(path) - 1)
    return path[keep]


def gouges(triangles, tool: Tool, passes, samples_per_edge: int = 4) -> float:
    """Independent check: the deepest the cutter at any path point reaches below the mesh,
    tested against every vertex and points along every edge in reach (0 = no gouge)."""
    tris = as_array(triangles)
    pts = [tris.reshape(-1, 3)]
    for k in range(1, samples_per_edge):
        t = k / samples_per_edge
        for i, j in ((0, 1), (1, 2), (2, 0)):
            pts.append(tris[:, i] * (1 - t) + tris[:, j] * t)
    probe = np.unique(np.concatenate(pts), axis=0)
    r = tool.radius
    worst = 0.0
    for path in passes:
        for x, y, z in path:
            dx, dy = probe[:, 0] - x, probe[:, 1] - y
            d2 = dx * dx + dy * dy
            near = d2 < r * r - 1e-12
            if not near.any():
                continue
            if tool.kind == "ball":
                bottom = z + r - np.sqrt(r * r - d2[near])   # lower surface of the ball
            else:
                bottom = np.full(near.sum(), z)
            worst = max(worst, float((probe[near, 2] - bottom).max()))
    return worst


def write_gcode(passes, path: str, tool: Tool, settings: RasterSettings | None = None, title: str = "") -> dict:
    """Write the passes as G-code (mm, absolute) and read it back to check every move."""
    s = settings or RasterSettings()
    top = max(float(p[:, 2].max()) for p in passes)
    safe = top + s.safe_z
    f = s.decimals

    def num(v):
        text = f"{v:.{f}f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text

    lines = ["%", f"(ForgeCAD 3D raster finishing{': ' + title if title else ''})",
             f"({tool.kind} end mill D{num(tool.diameter)}, stepover {num(s.stepover)}, step {num(s.step)})",
             "(Z is the tool tip)", "G21", "G90", "G17", "G94", f"S{num(s.spindle)} M3", f"G0 Z{num(safe)}"]
    moves = 0
    for n, p in enumerate(passes):
        x0, y0, z0 = p[0]
        if n == 0:
            lines.append(f"G0 X{num(x0)} Y{num(y0)}")
            lines.append(f"G1 Z{num(z0)} F{num(s.plunge)}")
        else:
            lines.append(f"G1 X{num(x0)} Y{num(y0)} Z{num(z0)} F{num(s.feed)}")   # step over, staying down
        lines.append(f"F{num(s.feed)}")
        for x, y, z in p[1:]:
            lines.append(f"G1 X{num(x)} Y{num(y)} Z{num(z)}")
            moves += 1
    lines += [f"G0 Z{num(safe)}", "M5", "G0 X0 Y0", "M30", "%", ""]
    text = "\n".join(lines)
    try:
        with open(path, "w", encoding="ascii", newline="\n") as fh:
            fh.write(text)
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc
    with open(path, "r", encoding="ascii") as fh:
        back = read_moves(fh.read())
    meant = np.concatenate(passes)
    if len(back) != len(meant) or np.abs(np.asarray(back) - meant).max() > 10 ** -f:
        raise ExchangeError("The G-code read back does not match the toolpath.")
    length = float(sum(np.linalg.norm(np.diff(p, axis=0), axis=1).sum() for p in passes))
    return {"path": path, "passes": len(passes), "points": len(meant), "moves": moves, "length": length,
            "minutes": length / s.feed, "safe_z": safe, "lowest": float(meant[:, 2].min())}


def read_moves(text: str) -> list[tuple[float, float, float]]:
    """Independent reader: the G1 tool positions after the first plunge, in order."""
    pos = {"X": 0.0, "Y": 0.0, "Z": 0.0}
    out, cutting = [], False
    for raw in text.splitlines():
        line = raw.split("(")[0].strip()
        if not line or line == "%":
            continue
        words = {w[0]: w[1:] for w in line.split()}
        moved = False
        for axis in "XYZ":
            if axis in words:
                pos[axis] = float(words[axis])
                moved = True
        if words.get("G") == "1" and moved:
            cutting = True
            out.append((pos["X"], pos["Y"], pos["Z"]))
        elif words.get("G") == "0" and cutting and "Z" in words:
            cutting = False
    return out
