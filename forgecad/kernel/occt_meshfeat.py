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

    def describe(self) -> str:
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
            continue                               # bends in different directions: not a cylinder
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
    base = group.centre + (group.t0 - extra) * a
    ax = gp_Ax2(gp_Pnt(*base), gp_Dir(*a))
    return BRepPrimAPI_MakeCylinder(ax, group.radius, group.t1 - group.t0 + 2 * extra).Shape()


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
        groups = [g for g in find_groups(shape, tol) if _key(g) not in tried]
        if not groups:
            break
        for group in groups:
            # rebuilding one group keeps the other faces, so several fit in one pass;
            # a group whose faces were touched waits for the next analysis
            if not _still_there(shape, group):
                continue
            tried.add(_key(group))
            methods = (_rebuild, _direct) if group.full else (_rebuild,)
            result = None
            for method in methods:
                result = _attempt(method, shape, group, solids)
                if result is not None:
                    break
            if result is not None:
                shape = result
                done.append(group.describe())
            else:
                skipped.append(group.describe())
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


def _key(g: Group) -> tuple:
    return (round(g.radius, 4), *np.round(g.centre, 3), round(g.t0, 3), round(g.t1, 3), g.full, g.hollow)


def _acceptable(before, after, group, solids) -> bool:
    if after is None or after.IsNull() or not BRepCheck_Analyzer(after).IsValid():
        return False
    if _count(after, TopAbs_SOLID) != solids:
        return False
    # the facets (and caps) become one face (plus a cap): anything else means the
    # neighbouring faces were reshaped, e.g. a countersink's cone pulled down
    if _count(after, TopAbs_FACE) > _count(before, TopAbs_FACE) - len(group.facets) + 2:
        return False
    # the volume between facets and true surface: area x deviation (plus a little for caps)
    bound = group.area * group.deviation * 1.05 + 1e-6 * max(1.0, abs(_volume(before)))
    return abs(_volume(after) - _volume(before)) <= bound
