# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# The few helpers from the rest of Pliable that the stretch modules use, ported from
# Pliable (AGPL-3.0-or-later, commit 0b5429c): validity.py (is_valid), opserrors.py
# (MIN_DISTANCE), ops.py (_follow, solids_of), volume.py (volume_of), measure.py
# (_normal_at, _tangent, TANGENT_TOL). OperationError is ForgeCAD's KernelError.
"""Pliable helpers the stretch package needs."""
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopoDS import TopoDS_Iterator

from forgecad.core.errors import KernelError as OperationError  # noqa: F401  (re-exported)

MIN_DISTANCE = 1e-4
TANGENT_TOL = 1e-6


def is_valid(shape) -> bool:
    return BRepCheck_Analyzer(shape, True, True).IsValid()


def _follow(history_op, shapes):
    is_deleted = getattr(history_op, "IsDeleted", None) or history_op.IsRemoved
    result = []
    for shape in shapes:
        modified = history_op.Modified(shape)
        if modified.Size() > 0:
            result.extend(modified)
        elif not is_deleted(shape):
            result.append(shape)
    return result


def solids_of(shape):
    if shape.IsNull():
        return []
    kind = shape.ShapeType()
    if kind in (TopAbs_SOLID, TopAbs_COMPSOLID, TopAbs_SHELL):
        return [shape]
    out = []
    if kind == TopAbs_COMPOUND:
        it = TopoDS_Iterator(shape)
        while it.More():
            out.extend(solids_of(it.Value()))
            it.Next()
    return out


def _volume(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def _normal_at(face, point):
    surface = BRep_Tool.Surface_s(face)
    projection = GeomAPI_ProjectPointOnSurf(point, surface)
    u, v = projection.LowerDistanceParameters()
    props = GeomLProp_SLProps(surface, u, v, 1, 1e-6)
    return props.Normal()


def _tangent(edge, face_a, face_b) -> bool:
    curve = BRepAdaptor_Curve(edge)
    point = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
    return abs(_normal_at(face_a, point).Dot(_normal_at(face_b, point))) > 1 - TANGENT_TOL
