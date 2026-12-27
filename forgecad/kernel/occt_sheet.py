# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
#
# The scheme of unrolling a side of the sheet face by face (flat faces rigidly, bends by
# arc length across the bend and position along it) and the _shared helper come from
# Pliable's core/src/pliable/unwrap_unrolling.py (_strip_unrolling), AGPL-3.0-or-later,
# commit 0b5429c. ForgeCAD adds: finding the sheet's side from one face, branched
# (tree) unfolding with bends in any direction, the thickness and inner radii,
# unrolling bends at the neutral layer (K-factor), mapping the outline and holes as
# lines and arcs, bend lines, and the exact volume cross-check.
"""Flat patterns of bent sheet-metal parts (constant thickness, straight bends;
a base flange may have flanges on several sides, each with further bends).

`flat_pattern(shape, seed_face, k)` starts from any face on one side of the sheet,
collects that side (flat faces and bend cylinders joined tangentially along
straight edges, which must form a tree: corners joined all round need relief),
measures the thickness T, and unfolds every face about the edge it shares with
the face before it, with each bend at its neutral radius R_inner + K x T. It returns the outline (with holes) as 2D
lines and arcs seen from the picked side, a bend line per bend, and the flat area.

Trusted only when the part's volume equals, exactly up to rounding,
    T x flat area + T^2 x (0.5 - K) x sum(bend face area / bend face radius),
which holds for constant-thickness sheet with square-cut edges and any bend
angles, trims or holes; anything else (tapers, bevels, non-sheet solids) is refused.
"""
from __future__ import annotations

import math

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_REVERSED, TopAbs_VERTEX
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt, gp_Pnt2d

from forgecad.core.errors import KernelError

TOL = 1e-6


# --- small vector helpers --------------------------------------------------------------
def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _scale(a, k):
    return tuple(x * k for x in a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(_dot(a, a))


def _xyz(p):
    return (p.X(), p.Y(), p.Z())


def _kind(face):
    return BRepAdaptor_Surface(face).GetType()


def _edges(shape) -> list:
    out, ex = [], TopExp_Explorer(shape, TopAbs_EDGE)
    while ex.More():
        out.append(TopoDS.Edge_s(ex.Current()))
        ex.Next()
    return out


def _vertices(shape) -> list:
    out, ex = [], TopExp_Explorer(shape, TopAbs_VERTEX)
    while ex.More():
        out.append(_xyz(BRep_Tool.Pnt_s(TopoDS.Vertex_s(ex.Current()))))
        ex.Next()
    return out


def _area(shape) -> float:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    return props.Mass()


def _volume(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


# --- ported from Pliable (unwrap_unrolling.py) ------------------------------------------
def _shared(f1, f2):
    e2 = _edges(f2)
    return [e for e in _edges(f1) if any(e.IsSame(o) for o in e2)]






# --- ForgeCAD: the sheet side, thickness and radii --------------------------------------
def _axis_distance(cyl, point) -> float:
    return gp_Lin(cyl.Axis()).Distance(gp_Pnt(*point))


def _tangent_join(a, b, edge) -> bool:
    """Flat face and bend, or two bends, meeting tangentially along a straight edge."""
    curve = BRepAdaptor_Curve(edge)
    if curve.GetType() != GeomAbs_Line:
        return False
    ka, kb = _kind(a), _kind(b)
    if ka == GeomAbs_Plane and kb == GeomAbs_Plane:
        return False                                   # a sharp corner: a sheet edge, not a bend
    if GeomAbs_Plane in (ka, kb):
        plane_face, cyl_face = (a, b) if ka == GeomAbs_Plane else (b, a)
        if _kind(cyl_face) != GeomAbs_Cylinder:
            return False
        cyl = BRepAdaptor_Surface(cyl_face).Cylinder()
        pln = BRepAdaptor_Surface(plane_face).Plane()
        return abs(pln.Distance(cyl.Location()) - cyl.Radius()) < 1e-6 and \
            abs(_dot(_xyz(pln.Axis().Direction()), _xyz(cyl.Axis().Direction()))) < 1e-9
    if ka == GeomAbs_Cylinder and kb == GeomAbs_Cylinder:
        c1, c2 = BRepAdaptor_Surface(a).Cylinder(), BRepAdaptor_Surface(b).Cylinder()
        if abs(abs(_dot(_xyz(c1.Axis().Direction()), _xyz(c2.Axis().Direction()))) - 1) > 1e-9:
            return False
        d = gp_Lin(c1.Axis()).Distance(c2.Location())
        return min(abs(d - c1.Radius() - c2.Radius()), abs(d - abs(c1.Radius() - c2.Radius()))) < 1e-6
    return False


def sheet_side(shape, seed) -> list:
    """The faces on the seed face's side of the sheet: flanges and bends joined tangentially."""
    if _kind(seed) not in (GeomAbs_Plane, GeomAbs_Cylinder):
        raise KernelError("Pick a flat face or a bend on one side of the sheet.")
    ancestors = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, ancestors)
    side, queue = [seed], [seed]
    while queue:
        face = queue.pop()
        for edge in _edges(face):
            if not ancestors.Contains(edge):
                continue
            for other in ancestors.FindFromKey(edge):
                other = TopoDS.Face_s(other)
                if any(other.IsSame(f) for f in side):
                    continue
                if _kind(other) in (GeomAbs_Plane, GeomAbs_Cylinder) and _tangent_join(face, other, edge):
                    side.append(other)
                    queue.append(other)
    return side


def _outward(face):
    """Unit normal of a flat face pointing out of the material."""
    d = _xyz(BRepAdaptor_Surface(face).Plane().Axis().Direction())
    return _scale(d, -1.0) if face.Orientation() == TopAbs_REVERSED else d


def _inside_points(face, grid: int = 7) -> list:
    adaptor = BRepAdaptor_Surface(face)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    out = []
    for i in range(grid):
        for j in range(grid):
            u = u0 + (u1 - u0) * (i + 0.5) / grid
            v = v0 + (v1 - v0) * (j + 0.5) / grid
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-7).State() == TopAbs_IN:
                out.append(adaptor.Value(u, v))
    return out


def thickness(shape, side) -> float:
    """Sheet thickness: rays from the flat faces of one side straight into the material
    must all hit the other side at the same distance."""
    finder = IntCurvesFace_ShapeIntersector()
    finder.Load(shape, 1e-7)
    found = []
    for face in side:
        if _kind(face) != GeomAbs_Plane:
            continue
        inward = _scale(_outward(face), -1.0)
        for p in _inside_points(face)[:9]:
            finder.PerformNearest(gp_Lin(p, gp_Dir(*inward)), 1e-6, 1e9)
            if finder.NbPnt() > 0:
                found.append(finder.WParameter(1))
    if not found:
        raise KernelError("Could not measure the sheet thickness (pick a flat face of the sheet).")
    t = min(found)
    if max(found) - t > 1e-6:
        raise KernelError(f"The part is not one constant thickness (measured {t:.4f} to {max(found):.4f} mm).")
    return t


def _inner_radius(shape, cyl_face, t: float) -> tuple[float, bool]:
    """(inner bend radius, True when this side is the inside of the bend). The other
    side of the bend must be a coaxial cylinder exactly one thickness away."""
    cyl = BRepAdaptor_Surface(cyl_face).Cylinder()
    r = cyl.Radius()
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        other = TopoDS.Face_s(ex.Current())
        ex.Next()
        if other.IsSame(cyl_face) or _kind(other) != GeomAbs_Cylinder:
            continue
        oc = BRepAdaptor_Surface(other).Cylinder()
        if abs(abs(_dot(_xyz(oc.Axis().Direction()), _xyz(cyl.Axis().Direction()))) - 1) > 1e-9:
            continue
        if gp_Lin(cyl.Axis()).Distance(oc.Location()) > 1e-6:
            continue
        if abs(abs(oc.Radius() - r) - t) < 1e-6:
            return (r, True) if oc.Radius() > r else (oc.Radius(), False)
    raise KernelError(f"A bend (radius {r:.3f} mm) has no matching bend on the other side of the sheet, "
                      "so the part is not constant-thickness sheet.")


# --- unrolling ---------------------------------------------------------------------------


def _occurrence(face, edge):
    """The edge as it occurs in the face (with the face's orientation of it)."""
    ex = TopExp_Explorer(face, TopAbs_EDGE)
    while ex.More():
        e = TopoDS.Edge_s(ex.Current())
        if e.IsSame(edge):
            return e
        ex.Next()
    raise KernelError("Internal error: an edge is not on its face.")


def _line_frame(face, edge):
    """(start point A, unit direction e, unit direction into the face) of a straight
    boundary edge of a face. The face lies to the left of its oriented boundary seen
    from outside the material, so the inward direction is normal x tangent."""
    occ = _occurrence(face, edge)
    curve = BRepAdaptor_Curve(occ)
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    a, b = _xyz(curve.Value(t0)), _xyz(curve.Value(t1))
    tangent = _sub(b, a)
    if occ.Orientation() == TopAbs_REVERSED:
        tangent = _scale(tangent, -1.0)
    tangent = _scale(tangent, 1 / _norm(tangent))
    mid = _scale(_add(a, b), 0.5)
    if _kind(face) == GeomAbs_Plane:
        n = _outward(face)
    else:
        cyl = BRepAdaptor_Surface(face).Cylinder()
        c, ax = _xyz(cyl.Location()), _xyz(cyl.Axis().Direction())
        rel = _sub(mid, c)
        radial = _sub(rel, _scale(ax, _dot(rel, ax)))
        n = _scale(radial, 1 / _norm(radial))
        if face.Orientation() == TopAbs_REVERSED:
            n = _scale(n, -1.0)
    inward = _cross(n, tangent)
    inward = _scale(inward, 1 / _norm(inward))
    e = _scale(_sub(b, a), 1 / _norm(_sub(b, a)))
    return a, e, inward


def _shared_line(f1, f2):
    lines = [e for e in _shared(f1, f2) if BRepAdaptor_Curve(e).GetType() == GeomAbs_Line]
    return lines


def flat_pattern(shape, seed, k_factor: float) -> dict:
    if not 0.0 <= k_factor <= 1.0:
        raise KernelError("The K-factor must be between 0 and 1 (typically 0.3 to 0.5).")
    faces = sheet_side(shape, seed)
    t = thickness(shape, faces)
    n = len(faces)
    links = {}
    for i in range(n):
        for j in range(i + 1, n):
            shared = _shared_line(faces[i], faces[j])
            if len(shared) > 1:
                raise KernelError("Two faces of the sheet meet along more than one bend edge; cannot unfold.")
            if shared:
                links[(i, j)] = links[(j, i)] = shared[0]
    if len(links) // 2 != n - 1:
        raise KernelError("This side of the part closes on itself (a tube or a box with joined corners); "
                          "it needs a seam or corner relief before it can be unfolded.")
    root = 0 if _kind(faces[0]) == GeomAbs_Plane else next(
        (i for i, f in enumerate(faces) if _kind(f) == GeomAbs_Plane), None)
    if root is None:
        raise KernelError("Pick a flat face of the sheet.")

    # Root: its own plane, seen from outside the material.
    n_root = _outward(faces[root])
    # X runs along the picked face's longest straight edge.
    straight = [e for e in _edges(faces[root]) if BRepAdaptor_Curve(e).GetType() == GeomAbs_Line]
    a0 = e0 = None
    if straight:
        longest = max(straight, key=lambda e: _norm(_sub(*(_vertices(e)[:2]))) if len(_vertices(e)) >= 2 else 0.0)
        a0, e0, _inw = _line_frame(faces[root], longest)
    if a0 is None:
        u = _cross(n_root, (1.0, 0.0, 0.0)) if abs(n_root[0]) < 0.9 else _cross(n_root, (0.0, 1.0, 0.0))
        e0 = _scale(u, 1 / _norm(u))
        a0 = _vertices(faces[root])[0] if _vertices(faces[root]) else (0.0, 0.0, 0.0)
    v0 = _cross(n_root, e0)
    maps = {root: ("root", a0, e0, v0)}
    infos = {}
    order, queue = [root], [root]
    while queue:
        i = queue.pop(0)
        for j in range(n):
            if j in maps or (i, j) not in links:
                continue
            edge = links[(i, j)]
            # The shared edge as drawn in the parent's flat layout.
            a3, e3, inward_child = _line_frame(faces[j], edge)
            p0, p1 = _map_point(maps[i], infos.get(i), a3), _map_point(maps[i], infos.get(i), _add(a3, e3))
            e2 = _sub(p1, p0)
            e2 = _scale(e2, 1 / _norm(e2))
            _ap, _ep, inward_parent = _line_frame(faces[i], edge)
            inside = _map_point(maps[i], infos.get(i), _add(a3, _scale(inward_parent, 1e-3)))
            n2 = (-e2[1], e2[0])
            if _dot(n2, _sub(p0, inside)) < 0:
                n2 = (-n2[0], -n2[1])
            maps[j] = ("child", a3, e3, inward_child, p0, e2, n2)
            if _kind(faces[j]) == GeomAbs_Cylinder:
                cyl = BRepAdaptor_Surface(faces[j]).Cylinder()
                r_in, inside_bend = _inner_radius(shape, faces[j], t)
                u0, u1, _v0, _v1 = BRepTools.UVBounds_s(faces[j])
                infos[j] = {"axis_point": _xyz(cyl.Location()), "axis": _xyz(cyl.Axis().Direction()),
                            "radius": cyl.Radius(), "r_in": r_in, "inside": inside_bend,
                            "r_neutral": r_in + k_factor * t, "sweep": u1 - u0}
            order.append(j)
            queue.append(j)

    outline, bends = [], []
    for i in order:
        face = faces[i]
        joined = [links[(i, j)] for j in range(n) if (i, j) in links]
        to2d = (lambda m, inf: lambda _piece, p: _map_point(m, inf, p))(maps[i], infos.get(i))
        piece = {"kind": "plane" if _kind(face) == GeomAbs_Plane else "bend"}
        for edge in _edges(face):
            if any(edge.IsSame(jn) for jn in joined) or BRep_Tool.Degenerated_s(edge):
                continue
            outline.append(_map_edge(piece, edge, to2d))
        if i in infos:
            info = infos[i]
            _tag, a3, e3, _inw, p0, e2, n2 = maps[i]
            ss = [_dot(_sub(p, a3), e3) for p in _vertices(face)]
            half = info["r_neutral"] * info["sweep"] / 2
            ends = [(p0[0] + s * e2[0] + half * n2[0], p0[1] + s * e2[1] + half * n2[1]) for s in (min(ss), max(ss))]
            bends.append({"line": ("line", ends[0], ends[1]), "angle": math.degrees(info["sweep"]),
                          "inner_radius": info["r_in"], "direction": "UP" if info["inside"] else "DOWN",
                          "allowance": info["r_neutral"] * info["sweep"]})

    flat_area = sum(_area(faces[i]) * (infos[i]["r_neutral"] / infos[i]["radius"] if i in infos else 1.0)
                    for i in range(n))
    theta_h = sum(_area(faces[i]) / infos[i]["radius"] for i in infos)
    expected = t * flat_area + t * t * (0.5 - k_factor) * theta_h
    volume = _volume(shape)
    if abs(volume - expected) > 1e-6 * max(1.0, volume):
        raise KernelError("This part is not plain bent sheet of one thickness (its volume does not match the "
                          f"unfolded sheet: {volume:.4f} vs {expected:.4f} mm^3), so no flat pattern is given.")
    return {"outline": outline, "bends": bends, "thickness": t, "k_factor": k_factor, "area": flat_area,
            "faces": n}


def _map_point(m, info, p):
    """A 3D point of a face to the flat layout, by the face's placement `m`."""
    if m[0] == "root":
        _tag, a0, e0, v0 = m
        d = _sub(p, a0)
        return (_dot(d, e0), _dot(d, v0))
    _tag, a3, e3, inward, p0, e2, n2 = m
    d = _sub(p, a3)
    s = _dot(d, e3)
    if info is None:                               # flat face: distance into the face from the shared edge
        tt = _dot(d, inward)
    else:                                          # bend: arc length at the neutral radius from the shared edge
        c, ax = info["axis_point"], info["axis"]

        def radial(q):
            rel = _sub(q, c)
            return _sub(rel, _scale(ax, _dot(rel, ax)))
        ra, rp = radial(a3), radial(p)
        sense = 1.0 if _dot(_cross(ra, inward), ax) >= 0 else -1.0
        phi = math.atan2(sense * _dot(_cross(ra, rp), ax), _dot(ra, rp))
        if phi < -1e-9:
            phi += 2 * math.pi
        tt = info["r_neutral"] * max(phi, 0.0)
    return (p0[0] + s * e2[0] + tt * n2[0], p0[1] + s * e2[1] + tt * n2[1])


def _map_edge(piece, edge, to2d):
    curve = BRepAdaptor_Curve(edge)
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    ctype = curve.GetType()
    if piece["kind"] == "plane" and ctype == GeomAbs_Line:
        return ("line", to2d(piece, _xyz(curve.Value(t0))), to2d(piece, _xyz(curve.Value(t1))))
    if piece["kind"] == "plane" and ctype == GeomAbs_Circle:
        circle = curve.Circle()
        c, r = to2d(piece, _xyz(circle.Location())), circle.Radius()
        if abs((t1 - t0) - 2 * math.pi) < 1e-9:
            return ("circle", c, r)
        a, m, b = (to2d(piece, _xyz(curve.Value(s))) for s in (t0, (t0 + t1) / 2, t1))
        ccw = (a[0] - c[0]) * (m[1] - c[1]) - (a[1] - c[1]) * (m[0] - c[0]) > 0
        s, e = (a, b) if ccw else (b, a)
        return ("arc", c, r, math.degrees(math.atan2(s[1] - c[1], s[0] - c[0])) % 360.0,
                math.degrees(math.atan2(e[1] - c[1], e[0] - c[0])) % 360.0)
    pts = [to2d(piece, _xyz(curve.Value(t0 + (t1 - t0) * i / 64))) for i in range(65)]
    a, b = pts[0], pts[-1]
    span = math.dist(a, b)
    if span > TOL:
        dev = max(abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / span for p in pts)
        if dev < 1e-7:
            return ("line", a, b)
    return ("poly", pts)
