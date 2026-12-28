# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable (AGPL-3.0-or-later, commit 0b5429c): files3dm.py (the import half).
# Changes: OCCT 7.9 bindings (TColStd/TColgp arrays in place of OCP.collections, `_s`
# static methods), no build123d, file units scaled to millimetres, a path in place of
# bytes, KernelError for failures. Export lives in exchange/rhino.py (no OCCT needed).
"""Rhino .3dm (openNURBS) import through the rhino3dm package (MIT).

Every boundary representation and extrusion in the file becomes kernel faces (its NURBS
surface trimmed by its 3D edges); the faces are sewn and become solids where the shells
close. Meshes, curves and points are not read."""
from __future__ import annotations

from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeWire, BRepBuilderAPI_Sewing, BRepBuilderAPI_Transform)
from OCP.Geom import Geom_BSplineCurve, Geom_BSplineSurface
from OCP.gp import gp_Pnt, gp_Trsf
from OCP.ShapeFix import ShapeFix_Face, ShapeFix_Shape
from OCP.TColgp import TColgp_Array1OfPnt, TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal, TColStd_Array2OfReal
from OCP.TopAbs import TopAbs_FACE
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape, TopoDS_Shell

from forgecad.core.errors import KernelError

TOLERANCE = 1e-3  # model units (mm): gaps up to this size between converted faces are stitched shut


def _import_rhino():
    try:
        import rhino3dm
    except ImportError as e:  # the wheel is a normal dependency; this only guards a broken install
        raise KernelError("Reading .3dm files needs the rhino3dm package (pip install rhino3dm).") from e
    return rhino3dm


def _knots(values) -> tuple[list[float], list[int]]:
    """OCC (distinct knots, multiplicities) from the file's knot list, which omits the first and last knot of the usual vector."""
    full = [values[0], *values, values[-1]]
    distinct, mults = [], []
    for k in full:
        if distinct and abs(k - distinct[-1]) < 1e-12:
            mults[-1] += 1
        else:
            distinct.append(k)
            mults.append(1)
    return distinct, mults


def _arrays(distinct, mults):
    knots, multiplicities = TColStd_Array1OfReal(1, len(distinct)), TColStd_Array1OfInteger(1, len(mults))
    for i, (k, m) in enumerate(zip(distinct, mults), 1):
        knots.SetValue(i, k)
        multiplicities.SetValue(i, m)
    return knots, multiplicities


def _euclid(p):
    w = getattr(p, "W", None)
    if w is None:
        w = p.Weight          # rhino3dm 9: ControlPoint (homogeneous X, Y, Z and Weight)
    w = w if w else 1.0
    return p.X / w, p.Y / w, p.Z / w, w


def _surface_point(points, i, j):
    """Control point (i, j): rhino3dm 8 indexes the list, rhino3dm 9 has GetControlPoint."""
    getter = getattr(points, "GetControlPoint", None)
    return getter(i, j) if getter is not None else points[i, j]


def _surface(nurbs):
    nu, nv = nurbs.Points.CountU, nurbs.Points.CountV
    poles, weights = TColgp_Array2OfPnt(1, nu, 1, nv), TColStd_Array2OfReal(1, nu, 1, nv)
    for i in range(nu):
        for j in range(nv):
            x, y, z, w = _euclid(_surface_point(nurbs.Points, i, j))
            poles.SetValue(i + 1, j + 1, gp_Pnt(x, y, z))
            weights.SetValue(i + 1, j + 1, w)
    ku, mu = _arrays(*_knots(list(nurbs.KnotsU)))
    kv, mv = _arrays(*_knots(list(nurbs.KnotsV)))
    return Geom_BSplineSurface(poles, weights, ku, kv, mu, mv, nurbs.OrderU - 1, nurbs.OrderV - 1)


def _curve(nurbs):
    n = len(nurbs.Points)
    poles, weights = TColgp_Array1OfPnt(1, n), TColStd_Array1OfReal(1, n)
    for i in range(n):
        x, y, z, w = _euclid(nurbs.Points[i])
        poles.SetValue(i + 1, gp_Pnt(x, y, z))
        weights.SetValue(i + 1, w)
    knots, mults = _arrays(*_knots(list(nurbs.Knots)))
    return Geom_BSplineCurve(poles, weights, knots, mults, nurbs.Order - 1)


def _edge_index(trim) -> int:
    """The trim's edge index, -1 for a singular trim (rhino3dm 8: EdgeIndex; 9: Edge)."""
    index = getattr(trim, "EdgeIndex", None)
    if index is not None:
        return index
    edge = trim.Edge
    return -1 if edge is None else edge.EdgeIndex


def _reversed(trim) -> bool:
    flag = trim.IsReversed
    return bool(flag() if callable(flag) else flag)


def _is_whole_patch(face) -> bool:
    """True for a face that is its whole surface patch with seams or poles (a full sphere, cone tip or torus): one loop whose
    trims are all degenerate or seams, which are used twice."""
    loops = list(face.Loops)
    if len(loops) != 1:
        return False
    ids = [_edge_index(t) for t in loops[0].Trims]
    if all(i >= 0 and ids.count(i) == 1 for i in ids):
        return False
    return all(i < 0 or ids.count(i) == 2 for i in ids)


def _brep_shape(brep) -> TopoDS_Shape | None:
    """One 3dm brep as a kernel shape (a solid when its faces close), or None when nothing could be converted."""
    edges = {}
    for index in range(len(brep.Edges)):
        try:
            edges[index] = BRepBuilderAPI_MakeEdge(_curve(brep.Edges[index].ToNurbsCurve())).Edge()
        except Exception:  # an edge the kernel cannot build; its faces are healed or dropped
            continue
    sewing = BRepBuilderAPI_Sewing(TOLERANCE)
    added = 0
    for face in brep.Faces:
        try:
            surface = _surface(face.ToNurbsSurface())
            if _is_whole_patch(face):
                result = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()  # natural bounds carry the seam and pole edges
                sewing.Add(result.Reversed() if face.OrientationIsReversed else result)
                added += 1
                continue
            wires = []
            for loop in face.Loops:
                maker = BRepBuilderAPI_MakeWire()
                for trim in loop.Trims:
                    edge = edges.get(_edge_index(trim))
                    if edge is None:  # a degenerate trim (a surface pole); the repair below restores it
                        continue
                    maker.Add(TopoDS.Edge_s(edge.Reversed() if _reversed(trim) else edge))
                if maker.IsDone():
                    wires.append(maker.Wire())
            outer = wires[0]
            made = BRepBuilderAPI_MakeFace(surface, outer, True)
            for inner in wires[1:]:
                made.Add(inner)
            fixer = ShapeFix_Face(made.Face())
            fixer.FixOrientation()
            fixer.Perform()
            result = fixer.Face()
            sewing.Add(result.Reversed() if face.OrientationIsReversed else result)
            added += 1
        except Exception:  # one face that fails to convert leaves a gap that the import warnings report
            continue
    if not added:
        return None
    sewing.Perform()
    sewn = sewing.SewedShape()
    if sewn.ShapeType() == TopAbs_FACE:  # a lone face (a whole sphere) still goes through the shell repair
        builder, shell = BRep_Builder(), TopoDS_Shell()
        builder.MakeShell(shell)
        builder.Add(shell, sewn)
        sewn = shell
    fixer = ShapeFix_Shape(sewn)
    fixer.Perform()
    return fixer.Shape()


def _solid_if_closed(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Closed shells become solids, oriented outward (a ForgeCAD addition: the sewn faces
    of a closed brep are otherwise left as a shell)."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    builder, out = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(out)
    explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    changed = False
    while explorer.More():
        shell = TopoDS.Shell_s(explorer.Current())
        if _closed(shell):
            solid = ShapeFix_Solid().SolidFromShell(shell)
            if not solid.IsNull() and BRepCheck_Analyzer(solid).IsValid():
                builder.Add(out, solid)
                changed = True
                explorer.Next()
                continue
        builder.Add(out, shell)
        explorer.Next()
    return out if changed else shape


def _closed(shell) -> bool:
    """Free-boundary check: a shell is closed when no edge bounds only one face."""
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopAbs import TopAbs_EDGE
    bounds = ShapeAnalysis_FreeBounds(shell)
    explorer = TopExp_Explorer(bounds.GetClosedWires(), TopAbs_EDGE)
    if explorer.More():
        return False
    return not TopExp_Explorer(bounds.GetOpenWires(), TopAbs_EDGE).More()


# millimetres per file unit
UNIT_MM = {"Millimeters": 1.0, "Centimeters": 10.0, "Meters": 1000.0, "Inches": 25.4, "Feet": 304.8,
           "Microns": 0.001, "Mils": 0.0254, "Decimeters": 100.0, "Yards": 914.4, "None": 1.0, "Unset": 1.0}


def read_3dm(path: str) -> tuple[TopoDS_Shape, int, int, str]:
    """(shape in mm, breps read, objects skipped, file unit name) for a .3dm file."""
    rhino3dm = _import_rhino()
    try:
        model = rhino3dm.File3dm.Read(path)
    except Exception as exc:  # rhino3dm raises plain OS / runtime errors
        raise KernelError(f"Could not read that file as a Rhino .3dm model ({exc}).") from None
    if model is None:
        raise KernelError("Could not read that file as a Rhino .3dm model.")
    unit = str(model.Settings.ModelUnitSystem).split(".")[-1]
    scale = UNIT_MM.get(unit)
    if scale is None:
        raise KernelError(f"The .3dm file uses the unit '{unit}', which ForgeCAD does not convert.")
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    count = skipped = 0
    for obj in model.Objects:
        geometry = obj.Geometry
        if isinstance(geometry, rhino3dm.Extrusion):
            geometry = geometry.ToBrep(True)
        if not isinstance(geometry, rhino3dm.Brep):
            skipped += 1
            continue
        shape = _brep_shape(geometry)
        if shape is not None and not shape.IsNull():
            shape = _solid_if_closed(shape)
            builder.Add(compound, shape)
            count += 1
        else:
            skipped += 1
    if not count:
        raise KernelError("That .3dm file has no surfaces or solids to import (meshes and curves are not read).")
    if abs(scale - 1.0) > 1e-15:
        trsf = gp_Trsf()
        trsf.SetScale(gp_Pnt(0, 0, 0), scale)
        compound = BRepBuilderAPI_Transform(compound, trsf, True).Shape()
    return compound, count, skipped, unit
