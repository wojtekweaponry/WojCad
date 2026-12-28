# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Mesh to features: turn the flat facet strips of an imported mesh (STL) back into
true cylindrical holes, bosses and rounds.

An STL import is a solid made of flat faces (coplanar triangles already merged).
A hole, boss or fillet arrives as a strip of narrow flat facets. Here:

1. Facets joined by gentle edges (a small bend, all bend lines parallel) are
   grouped; wide flat faces next to a strip are left out of it.
2. A circle is fitted to the group's vertices in the plane across the bend lines
   (vertices of a CAD-exported mesh lie on the true surface); groups that do not
   fit a circle within the tolerance are left alone.
3. The group is rebuilt as the real thing:
   - all the way round, hollow (a hole): the facets (and a flat bottom, if any)
     are removed with OCCT's defeaturing and a true cylinder is cut;
   - all the way round, solid (a boss): removed with its flat top, a true
     cylinder is fused;
   - part of the way round (a fillet or round): removed, which leaves the sharp
     edge, and that edge is filleted with the fitted radius.
4. Each rebuild must give a valid solid whose volume differs from the mesh's by no
   more than the facets' area times their deviation from the fitted cylinder (the
   faceting error); otherwise that group is left as facets and reported.

The whole analysis runs again after every rebuild (face identities change), at
most `max_features` times. Cones, spheres and tori are not recognised yet.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Defeaturing, BRepAlgoAPI_Fuse
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape, TopTools_ListOfShape
from OCP.BRep import BRep_Tool

MAX_BEND = math.radians(40.0)     # largest bend between two facets of one curved surface
PARALLEL = math.cos(math.radians(1.0))


@dataclass
class Facet:
    index: int
    face: object
    normal: np.ndarray            # outward unit normal
    points: np.ndarray            # (k, 3) vertices
    area: float
    centroid: np.ndarray


@dataclass
class Group:
    facets: list
    axis: np.ndarray
    centre: np.ndarray = field(default_factory=lambda: np.zeros(3))   # a point on the axis
    radius: float = 0.0
    residual: float = 0.0
    deviation: float = 0.0        # how far the facets lie inside / outside the true surface
    hollow: bool = True
    full: bool = False
    t0: float = 0.0
    t1: float = 0.0
    caps: list = field(default_factory=list)
    area: float = 0.0
    kind: str = "cylinder"        # or "cone": centre is the apex, radius r0 at t0 and r1 at t1
    r0: float = 0.0
    r1: float = 0.0

    def describe(self) -> str:
        if self.kind == "cone":
            angle = 2 * math.degrees(math.atan2(abs(self.r1 - self.r0), self.t1 - self.t0))
            what = "countersink" if self.hollow else "cone"
            return f"{what} {angle:.4g}° Ø{2 * max(self.r0, self.r1):.4g}"
        kind = ("hole" if self.hollow else "boss") if self.full else ("inside round" if self.hollow else "round")
        return f"{kind} R{self.radius:.4g}"


def _volume(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def _count(shape, kind) -> int:
    seen = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, seen)
    return seen.Extent()


def _facets(shape):
    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    out = []
    for i in range(1, faces.Extent() + 1):
        face = TopoDS.Face_s(faces.FindKey(i))
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            out.append(None)
            continue
        d = surface.Plane().Axis().Direction()
        n = np.array([d.X(), d.Y(), d.Z()])
        if face.Orientation() == TopAbs_REVERSED:
            n = -n
        verts = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(face, TopAbs_VERTEX, verts)
        pts = []
        for j in range(1, verts.Extent() + 1):
            p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(verts.FindKey(j)))
            pts.append((p.X(), p.Y(), p.Z()))
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        c = props.CentreOfMass()
        out.append(Facet(i, face, n, np.array(pts), props.Mass(), np.array([c.X(), c.Y(), c.Z()])))
    return faces, out


def _frame(axis):
    a = axis / np.linalg.norm(axis)
    helper = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(a, helper)
    u /= np.linalg.norm(u)
    return a, u, np.cross(a, u)


def _fit_circle(xy):
    """Least-squares circle (algebraic start, then geometric refinement): (cx, cy, r, max residual)."""
    x, y = xy[:, 0], xy[:, 1]
    A = np.column_stack([x, y, np.ones_like(x)])
    b = x * x + y * y
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 0.0))
    for _ in range(20):
        dx, dy = x - cx, y - cy
        d = np.hypot(dx, dy)
        d[d < 1e-15] = 1e-15
        J = np.column_stack([-dx / d, -dy / d, -np.ones_like(d)])
        res = d - r
        step, *_ = np.linalg.lstsq(J, -res, rcond=None)
        cx, cy, r = cx + step[0], cy + step[1], r + step[2]
        if np.abs(step).max() < 1e-12:
            break
    res = np.abs(np.hypot(x - cx, y - cy) - r)
    return cx, cy, r, float(res.max())


def _segment_width(facet, u, v):
    """Width of the facet across the bend direction (its length in the cross-section)."""
    q = np.column_stack([facet.points @ u, facet.points @ v])
    return float(np.linalg.norm(q.max(axis=0) - q.min(axis=0)))


def find_groups(shape, tol: float = 0.01) -> list[Group]:
    """Facet strips that fit a cylinder, with what they are."""
    faces, facets = _facets(shape)
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    parent = {f.index: f.index for f in facets if f is not None}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    bends: dict[tuple, np.ndarray] = {}
    for e in range(1, edge_faces.Extent() + 1):
        owners = edge_faces.FindFromIndex(e)
        if owners.Size() != 2:
            continue
        ids = [faces.FindIndex(owners.First()), faces.FindIndex(owners.Last())]
        a, b = facets[ids[0] - 1], facets[ids[1] - 1]
        if a is None or b is None or a.index == b.index:
            continue
        cos = float(np.clip(a.normal @ b.normal, -1.0, 1.0))
        angle = math.acos(cos)
        if not 1e-4 < angle < MAX_BEND:
            continue
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge_faces.FindKey(e)))
        if curve.GetType() != GeomAbs_Line:
            continue
        d = curve.Line().Direction()
        bends[(a.index, b.index)] = np.array([d.X(), d.Y(), d.Z()])
        parent[root(a.index)] = root(b.index)

    members: dict[int, list[Facet]] = {}
    for f in facets:
        if f is not None and any(f.index in k for k in bends):
            members.setdefault(root(f.index), []).append(f)
    groups = []
    for chain in members.values():
        dirs = [d for k, d in bends.items() if k[0] in {f.index for f in chain}]
        axis = dirs[0]
        if any(abs(d @ axis) < PARALLEL for d in dirs):
            cone = _fit_cone(chain, tol)            # bends in different directions: a cone?
            if cone is not None:
                cone.caps = _caps(shape, faces, facets, cone, edge_faces)
                groups.append(cone)
            continue
        a, u, v = _frame(axis)
        if any(abs(f.normal @ a) > 1e-6 for f in chain):
            continue
        for part in _narrow_parts(chain, bends, u, v):
            if len(part) < 2:
                continue
            group = _fit(part, a, u, v, tol)
            if group is not None:
                group.caps = _caps(shape, faces, facets, group, edge_faces)
                groups.append(group)
    return groups


def _fit_cone(chain, tol) -> Group | None:
    """A full cone (countersink, chamfered hole edge, cone boss) from its facets.
    Wide flat faces caught in the chain are dropped one at a time."""
    facets = sorted(chain, key=lambda f: f.area)
    for _drop in range(3):
        if len(facets) < 6:
            return None
        group = _cone_from(facets, tol)
        if group is not None:
            return group
        facets = facets[:-1]
    return None


def _cone_residuals(params, pts):
    """Distance of each point from the cone (apex, axis angles, half angle)."""
    px, py, pz, th, ph, half = params
    axis = np.array([math.sin(th) * math.cos(ph), math.sin(th) * math.sin(ph), math.cos(th)])
    w = pts - np.array([px, py, pz])
    t = w @ axis
    radial = np.linalg.norm(w - np.outer(t, axis), axis=1)
    return radial * math.cos(half) - t * math.sin(half)


def _refine_cone(params, pts, steps: int = 30):
    """Gauss-Newton on the vertices (they lie on the true surface)."""
    params = np.array(params, float)
    for _ in range(steps):
        r = _cone_residuals(params, pts)
        J = np.empty((len(pts), 6))
        for j in range(6):
            h = 1e-7 * max(1.0, abs(params[j]))
            q = params.copy()
            q[j] += h
            J[:, j] = (_cone_residuals(q, pts) - r) / h
        step, *_ = np.linalg.lstsq(J, -r, rcond=None)
        params += step
        if np.abs(step).max() < 1e-12:
            break
    return params, float(np.abs(_cone_residuals(params, pts)).max())


def _cone_from(facets, tol) -> Group | None:
    normals = np.array([f.normal for f in facets])
    centre = normals.mean(axis=0)
    _u, _s, vt = np.linalg.svd(normals - centre)
    a = vt[2] / np.linalg.norm(vt[2])                   # normals lie near a circle around the axis
    c = float((normals @ a).mean())
    if abs(c) < 0.02 or abs(c) > 0.98 or np.abs(normals @ a - c).max() > 0.05:
        return None                                    # a cylinder, a flat fan, or no cone
    d = np.array([f.normal @ f.points[0] for f in facets])
    apex, *_ = np.linalg.lstsq(normals, d, rcond=None)
    pts = np.unique(np.concatenate([f.points for f in facets]), axis=0)
    if ((pts - apex) @ a).mean() < 0:
        a = -a                                         # axis from the apex into the cone
    th, ph = math.acos(max(-1.0, min(1.0, a[2]))), math.atan2(a[1], a[0])
    params, residual = _refine_cone([*apex, th, ph, math.asin(min(abs(c), 0.999))], pts)
    if not np.all(np.isfinite(params)) or residual > tol + 1e-3 * float(np.ptp(pts, axis=0).max()):
        return None
    apex = params[:3]
    a = np.array([math.sin(params[3]) * math.cos(params[4]), math.sin(params[3]) * math.sin(params[4]),
                  math.cos(params[3])])
    half = abs(params[5])
    if not 1e-3 < half < math.pi / 2 - 1e-3:
        return None
    t = (pts - apex) @ a
    if t.min() < -1e-6 and t.max() > 1e-6:
        return None                                    # facets on both sides of the apex
    if t.max() <= 1e-6:
        a, t = -a, -t
    slope = math.tan(half)
    _x, u, v = _frame(a)
    w = pts - apex
    angles = np.sort(np.arctan2(w @ v, w @ u))
    gaps = np.diff(np.concatenate([angles, angles[:1] + 2 * math.pi]))
    if gaps.max() > math.radians(60):
        return None                                    # only part of the way round
    t0, t1 = float(t.min()), float(t.max())
    if t1 - t0 < 1e-6:
        return None
    hollow_votes, deviation = 0, 0.0
    for f in facets:
        q = f.centroid - apex
        ft = q @ a
        radial = q - ft * a
        hollow_votes += 1 if f.normal @ radial < 0 else -1      # facing the axis: a countersink
        deviation = max(deviation, abs(np.linalg.norm(radial) - abs(ft) * slope) * math.cos(half))
    return Group(list(facets), a, apex, 0.0, residual, deviation + residual, hollow_votes > 0, True, t0, t1, [],
                 float(sum(f.area for f in facets)), "cone", t0 * slope, t1 * slope)


def _narrow_parts(chain, bends, u, v) -> list[list]:
    """The chain without its wide faces (flat faces next to a round), split into the
    runs of narrow facets that remain connected (e.g. the four rounds of a box)."""
    widths = {f.index: _segment_width(f, u, v) for f in chain}
    limit = 2.5 * min(widths.values()) + 1e-9
    narrow = {f.index: f for f in chain if widths[f.index] <= limit}
    links: dict[int, set] = {i: set() for i in narrow}
    for a, b in bends:
        if a in narrow and b in narrow:
            links[a].add(b)
            links[b].add(a)
    parts, seen = [], set()
    for start in narrow:
        if start in seen:
            continue
        stack, part = [start], []
        seen.add(start)
        while stack:
            i = stack.pop()
            part.append(narrow[i])
            for j in links[i] - seen:
                seen.add(j)
                stack.append(j)
        parts.append(part)
    return parts


def _fit(chain, a, u, v, tol) -> Group | None:
    pts = np.concatenate([f.points for f in chain])
    xy = np.column_stack([pts @ u, pts @ v])
    cx, cy, r, residual = _fit_circle(xy)
    if not r > 0 or residual > tol + 2e-3 * r:
        return None
    # parts are drawn in round numbers: snap the diameter to 0.001 mm when the
    # vertices allow it (file coordinates are single precision)
    snapped = round(r * 2000.0) / 2000.0
    if snapped > 0 and abs(snapped - r) <= 1e-4:
        r = snapped
        residual = float(np.abs(np.hypot(xy[:, 0] - cx, xy[:, 1] - cy) - r).max())
    centre = cx * u + cy * v
    # each facet's plane lies a little inside a convex surface (outside a hollow one)
    deviation, hollow_votes = 0.0, 0
    for f in chain:
        radial = f.centroid - centre - ((f.centroid - centre) @ a) * a
        hollow_votes += 1 if f.normal @ radial < 0 else -1
        plane_distance = abs(f.normal @ (f.points[0] - centre))
        deviation = max(deviation, abs(r - plane_distance))
    angles = np.sort(np.arctan2(xy[:, 1] - cy, xy[:, 0] - cx))
    gaps = np.diff(np.concatenate([angles, angles[:1] + 2 * math.pi]))
    step = max(2 * math.asin(min(1.0, _max_chord(chain, u, v) / (2 * r))), 1e-6)
    full = bool(gaps.max() < 1.5 * step)
    t = pts @ a
    # a cylinder's facets are strips that all run the full length of the surface;
    # fans of triangles (cones, spheres) are not
    span = float(t.max() - t.min())
    if span < 1e-6:
        return None
    for f in chain:
        if _axial_edges(f.face, a) < 2:
            return None                            # a triangle of a fan, not a strip
        ft = f.points @ a
        if abs(ft.min() - t.min()) > 1e-6 * max(1.0, span) + tol or abs(ft.max() - t.max()) > 1e-6 * max(1.0, span) + tol:
            return None
    return Group(chain, a, centre, r, residual, deviation + residual, hollow_votes > 0, full,
                 float(t.min()), float(t.max()), [], float(sum(f.area for f in chain)))


def _axial_edges(face, a) -> int:
    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(face, TopAbs_EDGE, edges)
    n = 0
    for i in range(1, edges.Extent() + 1):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edges.FindKey(i)))
        if curve.GetType() == GeomAbs_Line:
            d = curve.Line().Direction()
            n += abs(d.X() * a[0] + d.Y() * a[1] + d.Z() * a[2]) >= PARALLEL
    return n


def _max_chord(chain, u, v) -> float:
    return max(_segment_width(f, u, v) for f in chain)


def _caps(shape, faces, facets, group, edge_faces) -> list:
    """Flat faces across the axis whose every edge is shared with the group (a blind
    hole's bottom, a boss's top)."""
    if not group.full:
        return []
    ids = {f.index for f in group.facets}
    caps = []
    for f in facets:
        if f is None or f.index in ids or abs(abs(f.normal @ group.axis) - 1.0) > 1e-6:
            continue
        edges = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(f.face, TopAbs_EDGE, edges)
        ok = True
        for j in range(1, edges.Extent() + 1):
            owners = edge_faces.FindFromKey(edges.FindKey(j))
            others = [faces.FindIndex(s) for s in _iterate(owners)]
            if not any(o in ids for o in others if o != f.index):
                ok = False
                break
        if ok:
            caps.append(f)
    return caps


def _iterate(shapes: TopTools_ListOfShape):
    """The shapes of an OCCT list (OCP 7.9 lists are Python iterables)."""
    return list(shapes)


def _cylinder(group, extra: float = 0.0):
    a = group.axis
    if group.kind == "cone":
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
        base = group.centre + group.t0 * a           # centre holds the apex for a cone
        return BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(*base), gp_Dir(*a)), group.r0, group.r1,
                                    group.t1 - group.t0).Shape()
    base = group.centre + (group.t0 - extra) * a
    ax = gp_Ax2(gp_Pnt(*base), gp_Dir(*a))
    return BRepPrimAPI_MakeCylinder(ax, group.radius, group.t1 - group.t0 + 2 * extra).Shape()


# ---- coaxial stacks (countersink + hole, counterbore + hole) and revolved tools ---------------
EXTEND = 0.05     # mm a hollow tool reaches past an open end, into air, so ends are not coincident


def _snap_axis(a):
    for i in range(3):
        if abs(abs(a[i]) - 1.0) < 1e-6:
            out = np.zeros(3)
            out[i] = math.copysign(1.0, a[i])
            return out
    return a


def _snap(value: float, step: float, within: float) -> float:
    """Round to a multiple of `step` when that is within `within` (files hold single
    precision; parts are drawn in round numbers)."""
    snapped = round(value / step) * step
    return snapped if abs(snapped - value) <= within else value


def _world_span(g):
    """(axis, point on the axis at the start, at the end, radius at start, at end)."""
    a = _snap_axis(g.axis)
    if g.kind == "cone":
        return a, g.centre + g.t0 * a, g.centre + g.t1 * a, g.r0, g.r1
    base = g.centre - (g.centre @ a) * a
    return a, base + g.t0 * a, base + g.t1 * a, g.radius, g.radius


def stacks(groups, tol=0.01) -> list[list]:
    """Full hollow groups on one axis that meet end to end, in order along the axis."""
    hollow = [g for g in groups if g.full and g.hollow]
    used, out = set(), []
    for g in hollow:
        if id(g) in used:
            continue
        a, p0, _p1, _r0, _r1 = _world_span(g)
        members = [h for h in hollow if id(h) not in used and abs(abs(_world_span(h)[0] @ a) - 1) < 1e-6
                   and np.linalg.norm(np.cross(_world_span(h)[1] - p0, a)) < tol]

        def lo(h):
            return min(_world_span(h)[1] @ a, _world_span(h)[2] @ a)

        def hi(h):
            return max(_world_span(h)[1] @ a, _world_span(h)[2] @ a)
        members.sort(key=lo)
        chain = [members[0]]
        for h in members[1:]:
            if abs(lo(h) - hi(chain[-1])) <= tol:
                chain.append(h)
        used.update(id(h) for h in chain)
        out.append(chain)
    return out


def _profile(members, a):
    """[(s, r)] along the common axis (s = position on a), snapped to 0.0001 mm
    positions and 0.001 mm diameters where the file allows."""
    pts = []
    for g in members:
        _ga, p0, p1, r0, r1 = _world_span(g)
        s0, s1 = p0 @ a, p1 @ a
        if s0 > s1:
            s0, s1, r0, r1 = s1, s0, r1, r0
        pts += [(_snap(s0, 1e-4, 2e-6), _snap(r0, 5e-4, 1e-4)), (_snap(s1, 1e-4, 2e-6), _snap(r1, 5e-4, 1e-4))]
    return pts


def _cap_ends(members, a) -> set:
    """"lo" / "hi" for ends of the stack closed by a flat bottom (a blind hole)."""
    prof = _profile(members, a)
    ends = set()
    for g in members:
        for cap in g.caps:
            s = cap.points[0] @ a
            if abs(s - prof[0][0]) < 1e-3:
                ends.add("lo")
            if abs(s - prof[-1][0]) < 1e-3:
                ends.add("hi")
    return ends


def _revolved_tool(members, grow: float = 0.0):
    """Revolve the stack's profile about its axis; ends without a cap reach EXTEND past.
    `grow` makes every radius that much larger."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1
    a, origin, *_rest = _world_span(members[0])
    prof = [(s, r + grow) for s, r in _profile(members, a)]
    caps_at = _cap_ends(members, a)
    (s_lo, r_lo), (s_hi, r_hi) = prof[0], prof[-1]
    lo_slope = (prof[1][1] - prof[0][1]) / max(prof[1][0] - prof[0][0], 1e-12)
    hi_slope = (prof[-1][1] - prof[-2][1]) / max(prof[-1][0] - prof[-2][0], 1e-12)
    if "lo" not in caps_at:
        s_lo, r_lo = s_lo - EXTEND, r_lo - EXTEND * lo_slope
    elif grow:
        s_lo -= grow                    # oversize in depth too, clear of the flat bottom
    if "hi" not in caps_at:
        s_hi, r_hi = s_hi + EXTEND, r_hi + EXTEND * hi_slope
    elif grow:
        s_hi += grow
    if r_lo <= 0 or r_hi <= 0:
        return None
    _x, u, _v = _frame(a)
    o = origin - (origin @ a) * a

    def P(s, r):
        q = o + s * a + r * u
        return gp_Pnt(float(q[0]), float(q[1]), float(q[2]))
    corners = [(s_lo, 0.0), (s_lo, r_lo)] + prof[1:-1] + [(s_hi, r_hi), (s_hi, 0.0)]
    poly = BRepBuilderAPI_MakePolygon()
    last = None
    for s, r in corners:
        if last is None or abs(s - last[0]) > 1e-9 or abs(r - last[1]) > 1e-9:
            poly.Add(P(s, r))
            last = (s, r)
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire(), True).Face()
    return BRepPrimAPI_MakeRevol(face, gp_Ax1(P(0.0, 0.0), gp_Dir(*a)), 2 * math.pi).Shape()


@dataclass
class Stack:
    members: list

    @property
    def facets(self):
        return [f for g in self.members for f in g.facets]

    @property
    def caps(self):
        return [c for g in self.members for c in g.caps]

    @property
    def area(self):
        return sum(g.area for g in self.members)

    @property
    def deviation(self):
        return max(g.deviation for g in self.members)

    def describe(self) -> str:
        return " + ".join(self.parts())

    def parts(self) -> list[str]:
        """Descriptions of the members, with neighbouring cones of one angle (a cone the
        mesh split into rings) told as one."""
        out, run = [], None
        for g in self.members:
            if g.kind == "cone" and run is not None and run.kind == "cone" and abs(
                    (run.r1 - run.r0) / (run.t1 - run.t0) - (g.r1 - g.r0) / (g.t1 - g.t0)) < 1e-3:
                run = Group(run.facets + g.facets, run.axis, run.centre, 0.0, 0.0, 0.0, run.hollow, True,
                            min(run.t0, g.t0), max(run.t1, g.t1), [], 0.0, "cone",
                            min(run.r0, g.r0), max(run.r1, g.r1))
                out[-1] = run.describe()
                continue
            run = g
            out.append(g.describe())
        return out


GROW = 1e-3   # mm: the first cut is this much oversize, clear of the facet edges


def _cut_stack(shape, stack):
    """Facet edges lie exactly on the true surface, so cutting the exact tool into
    them is degenerate. Instead: cut a tool GROW oversize (clean), remove the clean
    oversize faces (the hole fills in), and cut the exact tool."""
    for method in (_cut_via_oversize, _cut_via_defeature):
        try:
            result = method(shape, stack)
        except Exception:  # OCCT gave up this way; try the other
            result = None
        if result is not None and BRepCheck_Analyzer(result).IsValid():
            return result
    return None


def _unified(shape):
    unify = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
    unify.Build()
    return unify.Shape()


def _cut(shape, tool):
    op = BRepAlgoAPI_Cut(shape, tool)
    return _unified(op.Shape()) if op.IsDone() else None


def _cut_via_oversize(shape, stack):
    big, exact = _revolved_tool(stack.members, GROW), _revolved_tool(stack.members)
    if big is None or exact is None:
        return None
    rough = _cut(shape, big)
    if rough is None or not BRepCheck_Analyzer(rough).IsValid():
        return None
    a, origin, *_r = _world_span(stack.members[0])
    walls = _revolved_faces(rough, a, origin)
    if not walls:
        return None
    filled = _defeature(rough, walls)
    if filled is None or not BRepCheck_Analyzer(filled).IsValid():
        return None
    return _cut(filled, exact)


def _cut_via_defeature(shape, stack):
    tool = _revolved_tool(stack.members)
    if tool is None:
        return None
    filled = _defeature(shape, [f.face for f in stack.facets] + [c.face for c in stack.caps])
    if filled is None or not BRepCheck_Analyzer(filled).IsValid():
        return None
    return _cut(filled, tool)


def _revolved_faces(shape, a, origin) -> list:
    """Cylindrical and conical faces on the axis (a, through origin), with flat faces
    square to it that only border them (a blind hole's bottom)."""
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder
    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    out = []
    for i in range(1, faces.Extent() + 1):
        face = TopoDS.Face_s(faces.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        kind = surf.GetType()
        if kind == GeomAbs_Cylinder:
            ax = surf.Cylinder().Axis()
        elif kind == GeomAbs_Cone:
            ax = surf.Cone().Axis()
        else:
            continue
        d, loc = ax.Direction(), ax.Location()
        dv = np.array([d.X(), d.Y(), d.Z()])
        if abs(abs(dv @ a) - 1.0) > 1e-6:
            continue
        off = np.array([loc.X(), loc.Y(), loc.Z()]) - origin
        if np.linalg.norm(off - (off @ a) * a) > 1e-4:
            continue
        out.append(face)
    # flat faces square to the axis bounded only by circles on it: a step between
    # coaxial pieces (counterbore floor) or a flat bottom
    from OCP.GeomAbs import GeomAbs_Circle
    for i in range(1, faces.Extent() + 1):
        face = TopoDS.Face_s(faces.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Plane:
            continue
        d = surf.Plane().Axis().Direction()
        if abs(abs(np.array([d.X(), d.Y(), d.Z()]) @ a) - 1.0) > 1e-6:
            continue
        edges = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(face, TopAbs_EDGE, edges)
        ok = edges.Extent() > 0
        for j in range(1, edges.Extent() + 1):
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(edges.FindKey(j)))
            if curve.GetType() != GeomAbs_Circle:
                ok = False
                break
            c = curve.Circle().Location()
            off = np.array([c.X(), c.Y(), c.Z()]) - origin
            if np.linalg.norm(off - (off @ a) * a) > 1e-4:
                ok = False
                break
        if ok:
            out.append(face)
    return out


def _defeature(shape, faces):
    algo = BRepAlgoAPI_Defeaturing()
    algo.SetShape(shape)
    for f in faces:
        algo.AddFaceToRemove(f)
    algo.SetRunParallel(False)
    algo.Build()
    if not algo.IsDone():
        return None
    return algo.Shape()


def _sharp_edge(shape, group):
    """The straight edge along the axis that a removed round leaves behind."""
    a = group.axis
    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, edges)
    pts = np.concatenate([f.points for f in group.facets])
    mid = pts.mean(axis=0)
    best, best_d = None, None
    for i in range(1, edges.Extent() + 1):
        edge = TopoDS.Edge_s(edges.FindKey(i))
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() != GeomAbs_Line:
            continue
        d = curve.Line().Direction()
        if abs(np.array([d.X(), d.Y(), d.Z()]) @ a) < PARALLEL:
            continue
        p = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
        q = np.array([p.X(), p.Y(), p.Z()])
        off = q - group.centre - ((q - group.centre) @ a) * a
        dist = np.linalg.norm(off)
        if not group.radius * 0.99 < dist < group.radius * 3.0:
            continue
        lateral = np.linalg.norm((q - mid) - ((q - mid) @ a) * a)
        if best is None or lateral < best_d:
            best, best_d = edge, lateral
    return best


def _direct(shape, group):
    """Holes and bosses: the facets are chords inside the true circle, so cutting (or
    fusing) the true cylinder replaces them without touching anything else."""
    tool = _cylinder(group)
    op = BRepAlgoAPI_Cut(shape, tool) if group.hollow else BRepAlgoAPI_Fuse(shape, tool)
    if not op.IsDone():
        return None
    unify = ShapeUpgrade_UnifySameDomain(op.Shape(), True, True, True)
    unify.Build()
    return unify.Shape()


def _rebuild(shape, group):
    removed = _defeature(shape, [f.face for f in group.facets] + [c.face for c in group.caps])
    if removed is None or not BRepCheck_Analyzer(removed).IsValid():
        return None
    if group.full:
        tool = _cylinder(group)
        op = BRepAlgoAPI_Cut(removed, tool) if group.hollow else BRepAlgoAPI_Fuse(removed, tool)
        if not op.IsDone():
            return None
        result = op.Shape()
    else:
        edge = _sharp_edge(removed, group)
        if edge is None:
            return None
        maker = BRepFilletAPI_MakeFillet(removed)
        maker.Add(group.radius, edge)
        maker.Build()
        if not maker.IsDone():
            return None
        result = maker.Shape()
    unify = ShapeUpgrade_UnifySameDomain(result, True, True, True)
    unify.Build()
    return unify.Shape()


def recognise(shape, tol: float = 0.01, max_features: int = 200, time_limit: float = 180.0):
    """(new shape, [descriptions of rebuilt features], [descriptions of groups left alone]).
    Stops after `time_limit` seconds with what it has (big meshes)."""
    import time
    done, skipped = [], []
    tried: set = set()
    solids = _count(shape, TopAbs_SOLID)
    start = time.monotonic()
    for _ in range(max_features):
        if time.monotonic() - start > time_limit:
            skipped.append("the rest (time limit reached)")
            break
        found = find_groups(shape, tol)
        # holes (with their countersinks and counterbores) are cut as one revolved tool
        work = [Stack(chain) for chain in stacks(found, tol)]
        work += [g for g in found if not (g.full and g.hollow)]
        work = [w for w in work if _key(w) not in tried]
        if not work:
            break
        changed, failed = False, []
        for item in work:
            # rebuilding one item keeps the other faces, so several fit in one pass;
            # one whose faces were touched waits for the next analysis
            if not _still_there(shape, item):
                continue
            tried.add(_key(item))
            if isinstance(item, Stack):
                methods = (_cut_stack,)
                if len(item.members) == 1:          # a lone hole: the older routes as fallback
                    lone = item.members[0]
                    methods += (lambda sh, _st, g=lone: _rebuild(sh, g), lambda sh, _st, g=lone: _direct(sh, g))
            elif item.full:
                methods = (_rebuild, _direct)
            else:
                methods = (_rebuild,)
            result = None
            for method in methods:
                result = _attempt(method, shape, item, solids)
                if result is not None:
                    break
            if result is not None:
                shape, changed = result, True
                done += item.parts() if isinstance(item, Stack) else [item.describe()]
            else:
                failed.append(item)
        if changed:
            for item in failed:                     # worth another try on the changed shape
                tried.discard(_key(item))
        else:
            for item in failed:
                skipped += item.parts() if isinstance(item, Stack) else [item.describe()]
    return shape, done, skipped


def _still_there(shape, group) -> bool:
    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    return all(faces.Contains(f.face) for f in group.facets + group.caps)


def _attempt(method, shape, group, solids):
    try:
        result = method(shape, group)
    except Exception:  # an OCCT algorithm gave up on this group; it stays as facets
        return None
    return result if result is not None and _acceptable(shape, result, group, solids) else None


def _key(g) -> tuple:
    if isinstance(g, Stack):
        return tuple(_key(m) for m in g.members)
    return (g.kind, round(g.r0, 4), round(g.r1, 4), round(g.radius, 4), *np.round(g.centre, 3), round(g.t0, 3), round(g.t1, 3), g.full, g.hollow)


def _acceptable(before, after, group, solids) -> bool:
    if after is None or after.IsNull() or not BRepCheck_Analyzer(after).IsValid():
        return False
    if _count(after, TopAbs_SOLID) != solids:
        return False
    # the facets (and caps) become one face (plus a cap): anything else means the
    # neighbouring faces were reshaped, e.g. a countersink's cone pulled down
    pieces = len(group.members) if isinstance(group, Stack) else 1
    if _count(after, TopAbs_FACE) > _count(before, TopAbs_FACE) - len(group.facets) + pieces + 1:
        return False
    # the volume between facets and true surface: area x deviation (plus a little for caps)
    bound = group.area * group.deviation * 1.05 + 1e-6 * max(1.0, abs(_volume(before)))
    return abs(_volume(after) - _volume(before)) <= bound
