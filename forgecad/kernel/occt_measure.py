# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable, AGPL-3.0-or-later, commit 0b5429c9c7fcf253ef141e92181954dbf2c5dee2:
#   core/src/pliable/measure.py      (_row, _fmt, _hole_facts, _is_fillet, hole_centre, measure_edge,
#                                     measure_face, measure_vertex, _direction, _pair_rows, measure)
#   core/src/pliable/measurebody.py  (measure_body, mass_grams)
# Changes for ForgeCAD: the on-model dimension drawing data left out (rows only); items are
# passed as shapes with an optional owning body; Pliable's Topology replaced by
# occt_features.Topology. Listed in docs/THIRD_PARTY.md.
"""Measurements of picked faces, edges and points as label / value / unit rows, with
totals for several items and distance / angle / centre distance for two."""
from __future__ import annotations

import math

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import (GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Ellipse, GeomAbs_Line,
                         GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus)
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Vec

from forgecad.core.errors import KernelError
from forgecad.kernel.occt_stretch._shim import _tangent

FULL_TURN_TOL = 1e-6


def _row(label: str, value, unit: str = "") -> dict:
    return {"label": label, "value": value, "unit": unit}


def _xyz(p) -> list:
    return [p.X(), p.Y(), p.Z()]


def _dir_row(label: str, d) -> dict:
    return _row(label, [d.X(), d.Y(), d.Z()])


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".").replace("-0", "0") if abs(value) >= 5e-4 else "0"


def _props(shape, surface: bool) -> GProp_GProps:
    props = GProp_GProps()
    (BRepGProp.SurfaceProperties_s if surface else BRepGProp.LinearProperties_s)(shape, props)
    return props


def _planar_normal(face):
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Plane:
        return None
    n = surface.Plane().Axis().Direction()
    return n.Reversed() if face.Orientation() == TopAbs_REVERSED else n


def _hole_facts(topology, face=None, edge=None) -> list:
    if topology is None:
        return []
    from forgecad.kernel.occt_features import find_feature
    face_id = topology.face_id(face) if face is not None else None
    edge_id = topology.edge_id(edge) if edge is not None else None
    if face_id is None and edge_id is None:
        return []
    try:
        found = find_feature(topology, face_id=face_id, edge_id=edge_id)
    except Exception:
        return []
    if found is None or found.is_boss:
        return []
    hole = found.info
    rows = [_row("Hole", hole.kind), _row("Hole diameter", hole.diameter, "mm"),
            _row("Hole depth", "through" if hole.through else hole.depth, "" if hole.through else "mm")]
    rows += [_row(f"Hole {s['type']}", f"Ø{_fmt(s['diameter'])}" + (f" at {_fmt(s['angle'])}°" if s["type"] == "countersink"
                                                                    else f" x {_fmt(s['depth'])}")) for s in hole.stages]
    return rows


def _is_fillet(topology, face, surface_type) -> bool:
    if topology is None:
        return False
    explorer = TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        for other in topology.edge_faces(edge):
            if other.IsSame(face) or BRepAdaptor_Surface(other).GetType() == surface_type:
                continue
            if _tangent(edge, face, other):
                return True
        explorer.Next()
    return False


def hole_centre(face):
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Cylinder:
        return None
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    if (u1 - u0) < 2 * math.pi - FULL_TURN_TOL:
        return None
    axis = surface.Cylinder().Axis()
    return axis.Location().Translated(gp_Vec(axis.Direction()).Multiplied((v0 + v1) / 2))


def measure_edge(edge, topology=None) -> dict:
    curve = BRepAdaptor_Curve(edge)
    kind = curve.GetType()
    span = curve.LastParameter() - curve.FirstParameter()
    props = _props(edge, False)
    rows = [_row("Length", props.Mass(), "mm")]
    if kind == GeomAbs_Line:
        title = "Line"
        rows.append(_dir_row("Direction", curve.Line().Direction()))
    elif kind == GeomAbs_Circle:
        circle = curve.Circle()
        full = abs(span - 2 * math.pi) < FULL_TURN_TOL
        title = "Circle" if full else "Arc"
        rows += [_row("Radius", circle.Radius(), "mm"), _row("Diameter", 2 * circle.Radius(), "mm")]
        if not full:
            rows.append(_row("Arc angle", math.degrees(span), "°"))
        rows += [_row("Center", _xyz(circle.Location())), _dir_row("Axis", circle.Axis().Direction())]
        rows += _hole_facts(topology, edge=edge)
    elif kind == GeomAbs_Ellipse:
        title = "Ellipse"
        ellipse = curve.Ellipse()
        rows += [_row("Major radius", ellipse.MajorRadius(), "mm"), _row("Minor radius", ellipse.MinorRadius(), "mm")]
    else:
        title = "Curve"
    return {"kind": "edge", "title": title, "rows": rows}


def measure_face(face, topology=None) -> dict:
    surface = BRepAdaptor_Surface(face)
    kind = surface.GetType()
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    area = _row("Area", _props(face, True).Mass(), "mm²")
    if kind == GeomAbs_Plane:
        title = "Flat face"
        rows = [_row("Width", u1 - u0, "mm"), _row("Height", v1 - v0, "mm"), area,
                _dir_row("Normal", _planar_normal(face))]
    elif kind == GeomAbs_Cylinder:
        cylinder = surface.Cylinder()
        radius = cylinder.Radius()
        partial = (u1 - u0) < 2 * math.pi - FULL_TURN_TOL
        title = "Fillet" if partial and _is_fillet(topology, face, kind) else "Cylinder"
        rows = [_row("Radius", radius, "mm"), _row("Diameter", 2 * radius, "mm"), _row("Length", v1 - v0, "mm"), area]
        if partial:
            rows.append(_row("Sweep", math.degrees(u1 - u0), "°"))
        rows.append(_dir_row("Axis", cylinder.Axis().Direction()))
        centre = hole_centre(face)
        if centre is not None:
            rows.append(_row("Center", _xyz(centre)))
    elif kind == GeomAbs_Cone:
        cone = surface.Cone()
        title = "Cone"
        rows = [_row("Half angle", math.degrees(abs(cone.SemiAngle())), "°"),
                _row("Included angle", 2 * math.degrees(abs(cone.SemiAngle())), "°"),
                _row("Radius at base", cone.RefRadius(), "mm"), area]
    elif kind == GeomAbs_Sphere:
        title = "Sphere"
        rows = [_row("Radius", surface.Sphere().Radius(), "mm"), area]
    elif kind == GeomAbs_Torus:
        torus = surface.Torus()
        title = "Fillet" if _is_fillet(topology, face, kind) else "Torus"
        rows = [_row("Major radius", torus.MajorRadius(), "mm"), _row("Minor radius", torus.MinorRadius(), "mm"), area]
    else:
        title = "Surface"
        rows = [area]
    if kind in (GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone):
        rows += _hole_facts(topology, face=face)
    return {"kind": "face", "title": title, "rows": rows}


def measure_vertex(vertex) -> dict:
    p = BRep_Tool.Pnt_s(vertex)
    return {"kind": "vertex", "title": "Point", "rows": [_row("X", p.X(), "mm"), _row("Y", p.Y(), "mm"), _row("Z", p.Z(), "mm")]}


def _direction(shape):
    if shape.ShapeType() == TopAbs_EDGE:
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(shape))
        return curve.Line().Direction() if curve.GetType() == GeomAbs_Line else None
    if shape.ShapeType() == TopAbs_FACE:
        surface = BRepAdaptor_Surface(TopoDS.Face_s(shape))
        return surface.Plane().Axis().Direction() if surface.GetType() == GeomAbs_Plane else None
    return None


def _midplane_rows(a, b) -> list:
    """Two parallel flat faces: the plane halfway between them (a ForgeCAD addition), as a
    point on it and its normal, plus the offset along X, Y or Z when the normal is an axis."""
    if a.ShapeType() != TopAbs_FACE or b.ShapeType() != TopAbs_FACE:
        return []
    na, nb = _planar_normal(TopoDS.Face_s(a)), _planar_normal(TopoDS.Face_s(b))
    if na is None or nb is None or not na.IsParallel(nb, 1e-9):
        return []
    pa = BRepAdaptor_Surface(TopoDS.Face_s(a)).Plane().Location()
    pb = BRepAdaptor_Surface(TopoDS.Face_s(b)).Plane().Location()
    n = gp_Vec(na)
    gap = gp_Vec(pa, pb).Dot(n)
    if abs(gap) < 1e-9:
        return []
    mid = gp_Vec(pa.XYZ()) + n * (gap / 2.0)
    rows = [_row("Mid-plane point", (mid.X(), mid.Y(), mid.Z()), "mm"),
            _row("Mid-plane normal", (na.X(), na.Y(), na.Z()), "")]
    for name, axis in (("X", (1, 0, 0)), ("Y", (0, 1, 0)), ("Z", (0, 0, 1))):
        if abs(abs(na.X() * axis[0] + na.Y() * axis[1] + na.Z() * axis[2]) - 1.0) < 1e-9:
            rows.append(_row(f"Mid-plane at {name}", mid.X() * axis[0] + mid.Y() * axis[1] + mid.Z() * axis[2], "mm"))
    return rows


def pair_rows(a, b) -> list:
    """Centre distance for two holes or bosses, centre-to-face for a hole and a flat face,
    otherwise the closest distance; the angle when both define a direction."""
    centres = [hole_centre(TopoDS.Face_s(s)) if s.ShapeType() == TopAbs_FACE else None for s in (a, b)]
    if all(c is not None for c in centres):
        return [_row("Center distance", centres[0].Distance(centres[1]), "mm")]
    if any(c is not None for c in centres):
        centre, other = (centres[0], b) if centres[0] is not None else (centres[1], a)
        if other.ShapeType() == TopAbs_FACE:
            normal = _planar_normal(TopoDS.Face_s(other))
            if normal is not None:
                plane = BRepAdaptor_Surface(TopoDS.Face_s(other)).Plane()
                return [_row("Center to face", abs(gp_Vec(plane.Location(), centre).Dot(gp_Vec(normal))), "mm")]
    rows = []
    extrema = BRepExtrema_DistShapeShape(a, b)
    if extrema.IsDone():
        rows.append(_row("Distance", extrema.Value(), "mm"))
    rows += _midplane_rows(a, b)
    da, db = _direction(a), _direction(b)
    if da is not None and db is not None:
        angle = math.degrees(da.Angle(db))
        rows.append(_row("Angle", min(angle, 180 - angle) if a.ShapeType() == TopAbs_EDGE else angle, "°"))
    return rows


def report(items: list, topology=None) -> dict:
    """{"items": [{kind, title, rows}], "summary": [rows]} for picked sub-shapes of one body."""
    if not items:
        raise KernelError("Select something to measure.")
    out = []
    for shape in items:
        kind = shape.ShapeType()
        if kind == TopAbs_FACE:
            out.append(measure_face(TopoDS.Face_s(shape), topology))
        elif kind == TopAbs_EDGE:
            out.append(measure_edge(TopoDS.Edge_s(shape), topology))
        elif kind == TopAbs_VERTEX:
            out.append(measure_vertex(TopoDS.Vertex_s(shape)))
        else:
            raise KernelError("Measure faces, edges or points.")
    summary = []
    if len(out) > 1:
        summary.append(_row("Selected", len(out)))
        for label, unit in (("Length", "mm"), ("Area", "mm²")):
            values = [r["value"] for item in out for r in item["rows"] if r["label"] == label]
            if len(values) == len(out):
                summary.append(_row(f"Total {label.lower()}", sum(values), unit))
    if len(items) == 2:
        summary += pair_rows(items[0], items[1])
    return {"items": out, "summary": summary}


def body_report(shape, density: float | None = None) -> dict:
    """Volume, surface area, centre of mass, bounding box, and mass from a density (kg/m^3)."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    area = _props(shape, True).Mass()
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, True)
    box.SetGap(0.0)
    x0, y0, z0, x1, y1, z1 = box.Get()
    c = props.CentreOfMass()
    rows = [_row("Volume", props.Mass(), "mm³"), _row("Surface area", area, "mm²"),
            _row("Center of mass", [c.X(), c.Y(), c.Z()]),
            _row("Size (X x Y x Z)", f"{_fmt(x1 - x0)} x {_fmt(y1 - y0)} x {_fmt(z1 - z0)}", "mm")]
    if density is not None:
        rows.append(_row("Mass", props.Mass() * density * 1e-6, "g"))
    return {"kind": "body", "title": "Body", "rows": rows}

