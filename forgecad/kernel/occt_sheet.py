# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
#
# The face-chain helpers (_shared, _order, _common_direction) and the way each face of
# the chain is unrolled (arc length along the cross-section, position along the common
# direction, cylinder angles taken within the face's range) are ported from Pliable's
# core/src/pliable/unwrap_unrolling.py (_strip_unrolling), AGPL-3.0-or-later, commit
# 0b5429c. ForgeCAD adds: finding the sheet's side from one face, the thickness and
# inner radii, unrolling bends at the neutral layer (K-factor), mapping the outline and
# holes as lines and arcs, bend lines, and the exact volume cross-check.
"""Flat patterns of bent sheet-metal parts (press-brake bends: every bend runs in
one direction, constant thickness).

`flat_pattern(shape, seed_face, k)` starts from any face on one side of the sheet,
collects that side (flat faces and bend cylinders joined tangentially along
straight edges), measures the thickness T, and unrolls the side with every bend
at its neutral radius R_inner + K x T. It returns the outline (with holes) as 2D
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
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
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


def _order(faces):
    """Indices of the faces as a chain (each joined to the next by a shared edge), or an error."""
    n = len(faces)
    if n == 1:
        return [0]
    neighbours = {i: [j for j in range(n) if j != i and _shared(faces[i], faces[j])] for i in range(n)}
    ends = [i for i in range(n) if len(neighbours[i]) == 1]
    if any(len(v) == 0 or len(v) > 2 for v in neighbours.values()) or len(ends) != 2:
        raise KernelError("This side of the part does not form a single chain of flanges and bends "
                          "(branching flanges are not supported yet).")
    order, previous = [ends[0]], None
    while len(order) < n:
        current = order[-1]
        following = [j for j in neighbours[current] if j != previous]
        if not following:
            break
        previous = current
        order.append(following[0])
    if len(order) != n:
        raise KernelError("This side of the part does not form a single chain of flanges and bends.")
    return order


def _common_direction(faces):
    for face in faces:
        if _kind(face) == GeomAbs_Cylinder:
            return _xyz(BRepAdaptor_Surface(face).Cylinder().Axis().Direction())
    for face in faces:
        for edge in _edges(face):
            curve = BRepAdaptor_Curve(edge)
            if curve.GetType() == GeomAbs_Line:
                v = _sub(_xyz(curve.Value(curve.LastParameter())), _xyz(curve.Value(curve.FirstParameter())))
                if _norm(v) > TOL:
                    return _scale(v, 1 / _norm(v))
    raise KernelError("Could not find the direction the bends run in.")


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
def _angle_in_range(analysis, point, u0, u1) -> float:
    u = analysis.ValueOfUV(gp_Pnt(*point), TOL).X()
    for k in (-2, -1, 0, 1, 2):
        if u0 - 1e-7 <= u + 2 * math.pi * k <= u1 + 1e-7:
            return u + 2 * math.pi * k
    return min((u0, u1), key=lambda e: abs(((u - e + math.pi) % (2 * math.pi)) - math.pi))


def flat_pattern(shape, seed, k_factor: float) -> dict:
    if not 0.0 <= k_factor <= 1.0:
        raise KernelError("The K-factor must be between 0 and 1 (typically 0.3 to 0.5).")
    faces = sheet_side(shape, seed)
    faces = [faces[i] for i in _order(faces)]
    t = thickness(shape, faces)
    d = _common_direction(faces)

    def flat(p):
        return _sub(p, _scale(d, _dot(p, d)))

    heights = [_dot(p, d) for f in faces for p in _vertices(f)]
    vmid = (min(heights) + max(heights)) / 2

    pieces, x = [], 0.0
    for index, face in enumerate(faces):
        prev = _shared(face, faces[index - 1]) if index > 0 else []
        nxt = _shared(face, faces[index + 1]) if index + 1 < len(faces) else []
        if _kind(face) == GeomAbs_Plane:
            n = _outward(face)
            if abs(_dot(n, d)) > 1e-6:
                raise KernelError("A flange is not parallel to the bend direction; bends must all run one way.")
            verts = [flat(p) for p in _vertices(face)]
            if prev:
                start = flat(_vertices(prev[0])[0])
            elif nxt:
                far = flat(_vertices(nxt[0])[0])
                start = max(verts, key=lambda p: _norm(_sub(p, far)))
            else:
                start = max(verts, key=lambda p: _norm(_sub(p, verts[0])))
            end = flat(_vertices(nxt[0])[0]) if nxt else max(verts, key=lambda p: _norm(_sub(p, start)))
            length = _norm(_sub(end, start))
            unit = _scale(_sub(end, start), 1 / length) if length > TOL else _cross(d, n)
            if not nxt and not prev:          # a flat plate: full width along the face, measured from its edge
                ext = [_dot(_sub(p, start), unit) for p in verts]
                length = max(ext) - min(ext)
                start = _add(start, _scale(unit, min(ext)))
            pieces.append({"kind": "plane", "face": face, "x0": x, "start": start, "unit": unit, "normal": n,
                           "length": length})
        else:
            cyl = BRepAdaptor_Surface(face).Cylinder()
            if abs(abs(_dot(_xyz(cyl.Axis().Direction()), d)) - 1) > 1e-9:
                raise KernelError("A bend's axis is not parallel to the others; bends must all run one way.")
            u0, u1, _v0, _v1 = BRepTools.UVBounds_s(face)
            analysis = ShapeAnalysis_Surface(BRep_Tool.Surface_s(face))
            ua, ub = u0, u1
            if prev:
                ua = _angle_in_range(analysis, _vertices(prev[0])[0], u0, u1)
                ub = u1 if abs(ua - u0) <= abs(ua - u1) else u0
            elif nxt:
                ub = _angle_in_range(analysis, _vertices(nxt[0])[0], u0, u1)
                ua = u1 if abs(ub - u0) <= abs(ub - u1) else u0
            r_in, inside = _inner_radius(shape, face, t)
            r_neutral = r_in + k_factor * t
            sweep = abs(ub - ua)
            pieces.append({"kind": "bend", "face": face, "x0": x, "ua": ua, "sign": 1.0 if ub >= ua else -1.0,
                           "analysis": analysis, "u0": u0, "u1": u1, "radius": cyl.Radius(), "r_in": r_in,
                           "r_neutral": r_neutral, "inside": inside, "angle": math.degrees(sweep),
                           "length": r_neutral * sweep})
        x += pieces[-1]["length"]

    # Seen from the picked side: x along the unrolled strip, y along the bend direction.
    ref = next((p for p in pieces if p["kind"] == "plane"), None)
    mirror = ref is not None and _dot(_cross(ref["unit"], d), ref["normal"]) < 0

    def to2d(piece, p):
        if piece["kind"] == "plane":
            u = piece["x0"] + _dot(_sub(flat(p), piece["start"]), piece["unit"])
        else:
            ang = _angle_in_range(piece["analysis"], p, piece["u0"], piece["u1"])
            u = piece["x0"] + piece["sign"] * (ang - piece["ua"]) * piece["r_neutral"]
        return (-u if mirror else u, _dot(p, d) - vmid)

    outline, bends = [], []
    for index, piece in enumerate(pieces):
        face = piece["face"]
        joined = (_shared(face, faces[index - 1]) if index > 0 else []) + \
                 (_shared(face, faces[index + 1]) if index + 1 < len(faces) else [])
        for edge in _edges(face):
            if any(edge.IsSame(j) for j in joined) or BRep_Tool.Degenerated_s(edge):
                continue
            outline.append(_map_edge(piece, edge, to2d))
        if piece["kind"] == "bend":
            ys = [_dot(p, d) - vmid for p in _vertices(face)]
            xc = piece["x0"] + piece["length"] / 2
            xc = -xc if mirror else xc
            bends.append({"line": ("line", (xc, min(ys)), (xc, max(ys))), "angle": piece["angle"],
                          "inner_radius": piece["r_in"], "direction": "UP" if piece["inside"] else "DOWN",
                          "allowance": piece["length"]})

    flat_area = sum(_area(p["face"]) * (p["r_neutral"] / p["radius"] if p["kind"] == "bend" else 1.0)
                    for p in pieces)
    theta_h = sum(_area(p["face"]) / p["radius"] for p in pieces if p["kind"] == "bend")
    expected = t * flat_area + t * t * (0.5 - k_factor) * theta_h
    volume = _volume(shape)
    if abs(volume - expected) > 1e-6 * max(1.0, volume):
        raise KernelError("This part is not plain bent sheet of one thickness (its volume does not match the "
                          f"unfolded sheet: {volume:.4f} vs {expected:.4f} mm^3), so no flat pattern is given.")
    return {"outline": outline, "bends": bends, "thickness": t, "k_factor": k_factor, "area": flat_area,
            "faces": len(faces)}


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
