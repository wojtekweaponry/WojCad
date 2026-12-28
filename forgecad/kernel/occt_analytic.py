# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Turn spline geometry that is really analytic into true planes, cylinders, cones,
spheres, tori, lines and circles. Called only by occt_kernel.py.

Several CAD systems write IGES (and some STEP) with every face a B-spline surface
and every edge a B-spline curve, even where the part is a plain block with holes.
Hole recognition, live rules, direct edits and drawings all work on true geometry,
so such files are rebuilt:

1. on a copy of the part, each face's surface goes through OCCT's
   GeomConvert_SurfToAnaSurf with a small tolerance (exact exports convert with
   gaps near 1e-12 mm) and is swapped in place, its normal kept the same way and a
   cylinder's or cone's seam turned away from the face;
2. each edge between faces that convert is sampled and fitted: a straight line or
   a circle within the tolerance replaces the spline curve, keeping its vertices;
3. curves on surfaces are computed again where anything changed, then OCCT's
   shape repair runs if needed;
4. every face must be valid and keep its share of the volume, or it goes back to
   its spline and the pass runs again; the whole must be valid and keep its
   volume (relative 1e-4, measured by adaptive integration), or the original
   is kept. A second route splits faces closed on themselves first; the route
   that converts more faces wins. Faces that stay splines are left exactly as
   they were, edges included.
"""
from __future__ import annotations

import math

import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.Geom import Geom_Circle, Geom_Line
from OCP.GeomAbs import (GeomAbs_BezierCurve, GeomAbs_BezierSurface, GeomAbs_BSplineCurve, GeomAbs_BSplineSurface,
                         GeomAbs_Plane)
from OCP.GeomAdaptor import GeomAdaptor_Surface
from OCP.GeomConvert import GeomConvert_SurfToAnaSurf
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
from OCP.ShapeFix import ShapeFix_Shape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Lin, gp_Pnt, gp_TrsfForm

SPLINE_SURFACES = (GeomAbs_BSplineSurface, GeomAbs_BezierSurface)
SPLINE_CURVES = (GeomAbs_BSplineCurve, GeomAbs_BezierCurve)


def _volume(shape) -> float:
    """Volume by adaptive integration: the default rule is off by up to ~1 % on
    spline faces, which would hide (or invent) a change."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, 1e-7)
    return abs(props.Mass())


def _area(face) -> float:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props, 1e-7)
    return props.Mass()


def _count(shape, kind) -> int:
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    return m.Extent()


def spline_faces(shape) -> int:
    n = 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        if GeomAdaptor_Surface(BRep_Tool.Surface_s(TopoDS.Face_s(ex.Current()))).GetType() in SPLINE_SURFACES:
            n += 1
        ex.Next()
    return n


# ---- edges ---------------------------------------------------------------------------------
def _fit_edge(edge, tol: float):
    """(Geom curve, first, last) for a spline edge that is a line or circle within tol,
    parametrised from its forward first vertex to its last; None otherwise."""
    curve = BRepAdaptor_Curve(edge)
    if curve.GetType() not in SPLINE_CURVES:
        return None
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    n = 33
    pts = np.array([[*(lambda q: (q.X(), q.Y(), q.Z()))(curve.Value(t0 + (t1 - t0) * i / (n - 1)))] for i in range(n)])
    a, b = pts[0], pts[-1]
    chord = b - a
    L = float(np.linalg.norm(chord))
    if L > tol:
        u = chord / L
        off = pts - a
        dist = np.linalg.norm(off - np.outer(off @ u, u), axis=1)
        if dist.max() <= tol:
            line = Geom_Line(gp_Lin(gp_Pnt(*a), gp_Dir(*u)))
            return line, 0.0, L
    # circle: best plane, then a circle in it
    centroid = pts.mean(axis=0)
    _, s, vt = np.linalg.svd(pts - centroid)
    normal = vt[2]
    if s[1] < 1e-9:
        return None
    if np.abs((pts - centroid) @ normal).max() > tol:
        return None
    ex, ey = vt[0], vt[1]
    normal = np.cross(ex, ey)                        # right-handed: angles increase about +normal
    xy = np.column_stack([(pts - centroid) @ ex, (pts - centroid) @ ey])
    A = np.column_stack([2 * xy, np.ones(n)])
    sol, *_ = np.linalg.lstsq(A, (xy ** 2).sum(axis=1), rcond=None)
    cx, cy = sol[0], sol[1]
    r2 = sol[2] + cx * cx + cy * cy
    if not r2 > 0:
        return None
    r = math.sqrt(r2)
    if np.abs(np.hypot(xy[:, 0] - cx, xy[:, 1] - cy) - r).max() > tol or r > 1e5:
        return None
    centre = centroid + cx * ex + cy * ey
    ang = np.unwrap(np.arctan2(xy[:, 1] - cy, xy[:, 0] - cx))
    if ang[-1] < ang[0]:                       # make the sweep run counter-clockwise about the normal
        normal, ey = -normal, -ey
        ang = -ang
    steps = np.diff(ang)
    if not np.all(steps > -1e-9):
        return None
    xdir = (a - centre) / np.linalg.norm(a - centre)
    circ = Geom_Circle(gp_Circ(gp_Ax2(gp_Pnt(*centre), gp_Dir(*normal), gp_Dir(*xdir)), r))
    sweep = float(ang[-1] - ang[0])
    return circ, 0.0, sweep


# ---- faces ---------------------------------------------------------------------------------
def _normal(surface, p: gp_Pnt, tol: float):
    uv = ShapeAnalysis_Surface(surface).ValueOfUV(p, tol)
    props = GeomLProp_SLProps(surface, uv.X(), uv.Y(), 1, tol)
    if not props.IsNormalDefined():
        return None
    n = props.Normal()
    return np.array([n.X(), n.Y(), n.Z()])


def _seam_away(surface, face, loc) -> None:
    """Turn a cylinder or cone about its axis so its seam (u = 0) lies on the far side
    from the face: curves on the face then never wrap across the seam."""
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder
    from OCP.gp import gp_Ax3
    if GeomAdaptor_Surface(surface).GetType() not in (GeomAbs_Cylinder, GeomAbs_Cone):
        return
    pos = surface.Position()
    o = np.array([pos.Location().X(), pos.Location().Y(), pos.Location().Z()])
    a = np.array([pos.Direction().X(), pos.Direction().Y(), pos.Direction().Z()])
    ex = TopExp_Explorer(face, TopAbs_EDGE)
    while ex.More():                                 # a face closed on itself: the seam goes on its seam edge
        e = TopoDS.Edge_s(ex.Current())
        if BRep_Tool.IsClosed_s(e, face):
            c = BRepAdaptor_Curve(e)
            q = c.Value(0.5 * (c.FirstParameter() + c.LastParameter())).Transformed(loc.Inverted().Transformation())
            d = np.array([q.X(), q.Y(), q.Z()]) - o
            d = d - (d @ a) * a
            if np.linalg.norm(d) > 1e-9:
                new = gp_Ax3(pos.Location(), pos.Direction(), gp_Dir(*(d / np.linalg.norm(d))))
                if not pos.Direct():
                    new.YReverse()
                surface.SetPosition(new)
            return
        ex.Next()
    pts = []
    ex = TopExp_Explorer(face, TopAbs_VERTEX)
    while ex.More():
        q = BRep_Tool.Pnt_s(TopoDS.Vertex_s(ex.Current())).Transformed(loc.Inverted().Transformation())
        pts.append((q.X(), q.Y(), q.Z()))
        ex.Next()
    ex = TopExp_Explorer(face, TopAbs_EDGE)          # mid-points too: a face may have few vertices
    while ex.More():
        c = BRepAdaptor_Curve(TopoDS.Edge_s(ex.Current()))
        q = c.Value(0.5 * (c.FirstParameter() + c.LastParameter())).Transformed(loc.Inverted().Transformation())
        pts.append((q.X(), q.Y(), q.Z()))
        ex.Next()
    if not pts:
        return
    radial = []
    for q in pts:
        d = np.array(q) - o
        d = d - (d @ a) * a
        n = np.linalg.norm(d)
        if n > 1e-9:
            radial.append(d / n)
    if not radial:
        return
    mean = np.mean(radial, axis=0)
    if np.linalg.norm(mean) < 1e-6:                  # wraps (nearly) all the way round: leave it
        return
    xdir = -mean / np.linalg.norm(mean)
    new = gp_Ax3(pos.Location(), pos.Direction(), gp_Dir(*xdir))
    if not pos.Direct():
        new.YReverse()                                # keep the handedness, so the normal stays
    surface.SetPosition(new)


def _has_seam(face) -> bool:
    ex = TopExp_Explorer(face, TopAbs_EDGE)
    while ex.More():
        if BRep_Tool.IsClosed_s(TopoDS.Edge_s(ex.Current()), face):
            return True
        ex.Next()
    return False


def _sample_point(face) -> gp_Pnt:
    """A point on the face itself (any of its vertices will do for the surface normal)."""
    ex = TopExp_Explorer(face, TopAbs_VERTEX)
    return BRep_Tool.Pnt_s(TopoDS.Vertex_s(ex.Current()))


def convert(shape, tol: float = 1e-3, rounds: int = 5) -> tuple:
    """(new shape or None, report dict). Faces closed on themselves (a full hole wall)
    are split in two first, so no face has a seam; faces whose conversion OCCT cannot
    validate go back to their splines and the conversion runs again (up to `rounds`
    times); then faces that lie on one surface are merged again (the two halves of a
    hole become one cylinder). The result must be valid and keep the volume."""
    from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideClosed, ShapeUpgrade_UnifySameDomain
    original_faces = _count(shape, TopAbs_FACE)
    candidates = []
    # route 1: as it is (faces closed on themselves stay splines)
    candidates.append(_convert_rounds(shape, tol, rounds))
    # route 2: closed faces split in two first, so full hole walls can convert as well
    try:
        divide = ShapeUpgrade_ShapeDivideClosed(shape)
        divide.SetNbSplitPoints(1)
        divide.Perform()
        split = divide.Result()
        if not BRepCheck_Analyzer(split).IsValid():
            fix = ShapeFix_Shape(split)
            fix.SetPrecision(tol)
            fix.Perform()
            split = fix.Shape()
        if BRepCheck_Analyzer(split).IsValid() and \
                abs(_volume(split) - _volume(shape)) <= 1e-4 * max(1.0, _volume(shape)):
            res2, rep2 = _convert_rounds(split, tol, rounds)
            if res2 is not None:                      # only worth it when the halves join up again
                from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
                unify = ShapeUpgrade_UnifySameDomain(BRepBuilderAPI_Copy(res2, True, False).Shape(), True, True,
                                                     False)
                unify.SetLinearTolerance(tol)
                unify.Build()
                merged = unify.Shape()
                if (_count(merged, TopAbs_FACE) <= original_faces and BRepCheck_Analyzer(merged).IsValid()
                        and abs(_volume(merged) - _volume(shape)) <= 1e-4 * max(1.0, _volume(shape))):
                    candidates.append((merged, rep2))
    except Exception:
        pass
    good = [c for c in candidates if c[0] is not None]
    result, report = max(good, key=lambda c: c[1].get("faces_converted", 0)) if good else candidates[0]
    report["faces"] = original_faces
    if result is None:
        return None, report
    try:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
        unify = ShapeUpgrade_UnifySameDomain(BRepBuilderAPI_Copy(result, True, False).Shape(), True, True, False)
        unify.SetLinearTolerance(tol)                 # on a copy: the tool may touch what it is given
        unify.Build()
        merged = unify.Shape()
        if BRepCheck_Analyzer(merged).IsValid() and \
                abs(_volume(merged) - _volume(shape)) <= 1e-4 * max(1.0, _volume(shape)):
            result = merged
    except Exception:
        pass
    if not BRepCheck_Analyzer(result).IsValid():
        return None, {**report, "reason": "the merged shape is not valid"}
    report["faces_after"] = _count(result, TopAbs_FACE)
    report["spline_faces_after"] = spline_faces(result)
    report["volume"] = _volume(result)
    return result, report


def _convert_rounds(shape, tol: float, rounds: int) -> tuple:
    skip: set = set()
    result, report = None, {}
    for _ in range(rounds):
        result, report = _convert_once(shape, tol, skip)
        bad = report.pop("_bad_faces", None)
        if result is not None or not bad:
            break
        skip |= bad
    report.pop("_shape", None)
    report["kept_as_splines"] = report.get("spline_faces", 0) - report.get("faces_converted", 0)
    return result, report


def _convert_once(shape, tol: float, skip: set) -> tuple:
    """One pass on a copy: surfaces and curves are swapped in place, so faces, edges,
    vertices and seams keep their topology, and every curve on a surface touched is
    computed again. Faces numbered in `skip` are left as splines."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.ShapeBuild import ShapeBuild_Edge
    from OCP.ShapeFix import ShapeFix_Edge
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    report = {"faces": _count(shape, TopAbs_FACE), "spline_faces": spline_faces(shape),
              "faces_converted": 0, "edges_converted": 0, "kinds": {}}
    if not report["spline_faces"]:
        return None, report
    try:
        copy = BRepBuilderAPI_Copy(shape, True, False).Shape()
        b = BRep_Builder()
        faces_of = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(copy, TopAbs_EDGE, TopAbs_FACE, faces_of)
        # remember which edges are seams on which faces, before anything changes
        seam = {}
        pairs = []
        for i in range(1, faces_of.Extent() + 1):
            e = TopoDS.Edge_s(faces_of.FindKey(i))
            seen = []
            for f in faces_of.FindFromIndex(i):
                f = TopoDS.Face_s(f)
                if any(f.IsSame(g) for g in seen):
                    continue
                seen.append(f)
                pairs.append((i, e, f))
                seam[(i, len(pairs) - 1)] = BRep_Tool.IsClosed_s(e, f)
        touched_faces, touched_edges = set(), set()
        # faces: swap in the analytic surface, normal kept pointing the same way
        fmap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(copy, TopAbs_FACE, fmap)
        for j in range(1, fmap.Extent() + 1):
            f = TopoDS.Face_s(fmap.FindKey(j))
            loc = TopLoc_Location()
            surface = BRep_Tool.Surface_s(f, loc)
            if GeomAdaptor_Surface(surface).GetType() not in SPLINE_SURFACES:
                continue
            if _has_seam(f) or j in skip:
                continue                              # closed on itself, or failed before: stays as it was
            conv = GeomConvert_SurfToAnaSurf(surface)
            ana = conv.ConvertToAnalytical(tol)
            if ana is None or conv.Gap() > tol:
                continue
            p = _sample_point(f).Transformed(loc.Inverted().Transformation())
            _seam_away(ana, f, loc)
            n_old, n_new = _normal(surface, p, tol), _normal(ana, p, tol)
            if n_old is None or n_new is None:
                continue
            if float(n_old @ n_new) < 0:
                ana.UReverse()                      # same surface, normal the other way
            b.UpdateFace(f, ana, loc, BRep_Tool.Tolerance_s(f))
            touched_faces.add(j)
            name = str(GeomAdaptor_Surface(ana).GetType()).split("_")[-1]
            report["kinds"][name] = report["kinds"].get(name, 0) + 1
            report["faces_converted"] += 1
        # edges: a straight line or circle where the spline is one, vertices kept
        def stays_spline(f):
            j = fmap.FindIndex(f)
            return j not in touched_faces and \
                GeomAdaptor_Surface(BRep_Tool.Surface_s(f)).GetType() in SPLINE_SURFACES

        for i in range(1, faces_of.Extent() + 1):
            e = TopoDS.Edge_s(faces_of.FindKey(i))
            if any(stays_spline(TopoDS.Face_s(f)) for f in faces_of.FindFromIndex(i)):
                continue                              # a spline face keeps its edges exactly as they were
            fwd = TopoDS.Edge_s(e.Oriented(TopAbs_FORWARD))
            fit = _fit_edge(fwd, tol)
            if fit is None:
                continue
            curve, f0, f1 = fit
            loc = fwd.Location()
            if not loc.IsIdentity():
                curve = curve.Transformed(loc.Inverted().Transformation())
            v1, v2 = TopExp.FirstVertex_s(fwd), TopExp.LastVertex_s(fwd)
            b.UpdateEdge(fwd, curve, loc, BRep_Tool.Tolerance_s(fwd))
            b.Range(fwd, f0, f1)
            b.UpdateVertex(v1, f0, fwd, BRep_Tool.Tolerance_s(v1))
            b.UpdateVertex(v2, f1, fwd, BRep_Tool.Tolerance_s(v2))
            touched_edges.add(i)
            report["edges_converted"] += 1
        # curves on surfaces: computed again wherever the face or the edge changed
        sbe, sfe = ShapeBuild_Edge(), ShapeFix_Edge()
        for k, (i, e, f) in enumerate(pairs):
            if i not in touched_edges and fmap.FindIndex(f) not in touched_faces:
                continue
            if stays_spline(f):
                continue
            is_seam = seam[(i, k)]
            sbe.RemovePCurve(e, f)
            if is_seam:                              # a seam carries two; remove both
                sbe.RemovePCurve(TopoDS.Edge_s(e.Reversed()), f)
            if not sfe.FixAddPCurve(e, f, is_seam, tol):
                pass
        # curves on periodic surfaces (cylinders, cones) may land a turn apart: shift them into line
        from OCP.ShapeFix import ShapeFix_Wire
        for j in touched_faces:
            f = TopoDS.Face_s(fmap.FindKey(j))
            if GeomAdaptor_Surface(BRep_Tool.Surface_s(f)).GetType() == GeomAbs_Plane:
                continue
            wx = TopExp_Explorer(f, TopAbs_WIRE)
            while wx.More():
                sfw = ShapeFix_Wire(TopoDS.Wire_s(wx.Current()), f, tol)
                sfw.FixShifted()
                wx.Next()
        for i in touched_edges | {i for i, _e, f in pairs if fmap.FindIndex(f) in touched_faces}:
            e = TopoDS.Edge_s(faces_of.FindKey(i))
            b.SameRange(e, False)                    # the old flags would make the check skip it
            b.SameParameter(e, False)
            try:
                BRepLib.SameParameter_s(e, tol)
            except Exception:
                pass
        result = copy
        if not BRepCheck_Analyzer(result).IsValid():  # tidy up only when needed
            try:
                fix = ShapeFix_Shape(copy)
                fix.SetPrecision(tol)
                fix.Perform()
                result = fix.Shape()
            except Exception:
                result = copy
        rmap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(result, TopAbs_FACE, rmap)
        if rmap.Extent() == fmap.Extent():           # the repair keeps the order: name what still fails
            bad_now = {j for j in touched_faces if not BRepCheck_Analyzer(rmap.FindKey(j)).IsValid()}
            if not bad_now:
                # each face must keep its area (a mis-trimmed face shows)
                omap = TopTools_IndexedMapOfShape()
                TopExp.MapShapes_s(shape, TopAbs_FACE, omap)

                for j in range(1, rmap.Extent() + 1):
                    a0, a1 = _area(omap.FindKey(j)), _area(rmap.FindKey(j))
                    # a mis-trim (an edge gone the wrong way round) changes an area by a large
                    # fraction; re-trimming a loose (0.1 mm-tolerance) export moves it by 1e-4
                    if abs(a1 - a0) > max(1e-3 * a0, 0.01):
                        bad_now.add(j)
                pass
                bad_now &= touched_faces | {j for j in range(1, rmap.Extent() + 1)}
            if bad_now:
                return None, {**report, "reason": "some converted faces are not right", "_bad_faces": bad_now}

    except Exception as exc:                          # any trouble keeps the original
        return None, {**report, "reason": f"rebuild failed ({type(exc).__name__}: {exc})"}
    if not report["faces_converted"] and not report["edges_converted"]:
        return None, {**report, "reason": "nothing could be converted"}
    if not BRepCheck_Analyzer(result).IsValid():
        bad = set()
        if result is copy:                           # same numbering as the original: name the faults
            for j in touched_faces:
                if not BRepCheck_Analyzer(fmap.FindKey(j)).IsValid():
                    bad.add(j)
        return None, {**report, "reason": "rebuilt shape is not valid", "_shape": result, "_bad_faces": bad}
    if _count(result, TopAbs_FACE) != report["faces"]:
        return None, {**report, "reason": "face count changed"}
    v0, v1 = _volume(shape), _volume(result)
    if abs(v1 - v0) > 1e-4 * max(1.0, v0):
        return None, {**report, "reason": f"volume changed ({v0:.6f} -> {v1:.6f} mm³)"}
    report["volume"] = v1
    return result, report


def _curve_of(edge):
    """The edge's 3D curve with its placement applied."""
    adaptor = BRepAdaptor_Curve(edge)
    curve = adaptor.Curve().Curve()
    trsf = adaptor.Trsf()
    if trsf.Form() != gp_TrsfForm.gp_Identity:
        curve = curve.Transformed(trsf)
    return curve
