# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable, AGPL-3.0-or-later, commit 0b5429c9c7fcf253ef141e92181954dbf2c5dee2:
#   core/src/pliable/shared/helix.py       (helix_wire)
#   core/src/pliable/tools/helical_sweep.py (_crosses_axis, _apply, _frame, _turn, _coil)
#   core/src/pliable/tools/thread_hole.py  (SIZES, COARSE, DEPTH_RATIO, the groove profile and its extent)
#   core/src/pliable/hole_bore.py          (bore_wall)
# Changes for ForgeCAD: tool classes turned into plain functions; Pliable's _combine and
# face_handle_point replaced by OCCT Booleans and the face's centre of mass; KernelError.
# Listed in docs/THIRD_PARTY.md.
"""Helical sweeps (springs, coils, grooves) and modeled threads in round holes."""
from __future__ import annotations

import math

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon,
                                BRepBuilderAPI_MakeWire, BRepBuilderAPI_Transform)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_CylindricalSurface
from OCP.Geom2d import Geom2d_Line
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Trsf, gp_Vec

from forgecad.core.errors import KernelError

SIZES = ("M3", "M4", "M5", "M6", "M8", "M10", "M12", "M14", "M16", "M20")
COARSE = (0.5, 0.7, 0.8, 1.0, 1.25, 1.5, 1.75, 2.0, 2.0, 2.5)          # ISO metric coarse pitch (mm)
FULL_TURN = 2 * math.pi - 1e-6
DEPTH_RATIO = 0.5413     # thread depth as a fraction of the pitch (ISO internal thread, 5/8 of the sharp-V height)


def _volume(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def _centre(face) -> gp_Pnt:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    return props.CentreOfMass()


def helix_wire(foot, direction, start, radius, pitch, turns, left=False):
    if radius < 1e-9 or abs(pitch) < 1e-9 or turns < 1e-9:
        raise KernelError("A helix needs a radius, a pitch and a number of turns greater than zero.")
    surface = Geom_CylindricalSurface(gp_Ax3(foot, direction, gp_Dir(start)), radius)
    line = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(2 * math.pi * (-1 if left else 1), pitch))
    edge = BRepBuilderAPI_MakeEdge(line, surface, 0, turns * math.hypot(2 * math.pi, pitch)).Edge()
    BRepLib.BuildCurves3d_s(edge)
    return BRepBuilderAPI_MakeWire(edge).Wire()


def conical_helix_wire(foot, direction, start, radius, pitch, turns, taper_deg, left=False):
    """A helix on a cone: the radius changes by pitch x tan(taper) per turn."""
    from OCP.Geom import Geom_ConicalSurface
    a = math.radians(taper_deg)
    surface = Geom_ConicalSurface(gp_Ax3(foot, direction, gp_Dir(start)), a, radius)
    rise = pitch / math.cos(a)                      # along the cone's slant per turn
    line = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(2 * math.pi * (-1 if left else 1), rise))
    edge = BRepBuilderAPI_MakeEdge(line, surface, 0, turns * math.hypot(2 * math.pi, rise)).Edge()
    BRepLib.BuildCurves3d_s(edge)
    return BRepBuilderAPI_MakeWire(edge).Wire()


def tapered_coil(face, axis: gp_Ax1, pitch: float, turns: float, taper_deg: float, left: bool = False) -> list:
    """A conical coil in one piece (turns differ in size, so they cannot be copies)."""
    _c, foot, direction, radial = frame(face, axis)
    radius = radial.Magnitude()
    if radius < 1e-6:
        raise KernelError("The profile's middle lies on the axis; move the profile away from the axis.")
    if _crosses_axis(face, foot, direction, radial):
        raise KernelError("The profile crosses the axis; keep it on one side of the axis.")
    end_radius = radius + pitch * turns * math.tan(math.radians(taper_deg))
    if end_radius <= 0:
        raise KernelError("The taper would shrink the coil through its axis before the last turn.")
    spine = conical_helix_wire(foot, direction, radial, radius, pitch, turns, taper_deg, left)
    shell = BRepOffsetAPI_MakePipeShell(spine)
    shell.SetMode(direction)
    shell.Add(TopoDS.Wire_s(TopExp_Explorer(face, TopAbs_WIRE).Current()))
    try:
        shell.Build()
        if shell.IsDone():
            shell.MakeSolid()
    except Exception:
        raise KernelError("The profile cannot be wound along that tapered helix.") from None
    if not shell.IsDone() or shell.Shape().IsNull() or abs(_volume(shell.Shape())) < 1e-9:
        raise KernelError("The profile cannot be wound along that tapered helix.")
    return [shell.Shape()]


def _crosses_axis(face, foot, direction, radial) -> bool:
    side = radial.Normalized()
    axis = gp_Vec(direction)
    explorer = TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(explorer.Current()))
        first, last = curve.FirstParameter(), curve.LastParameter()
        for k in range(9):
            offset = gp_Vec(foot, curve.Value(first + (last - first) * k / 8))
            offset = offset.Subtracted(axis.Multiplied(offset.Dot(axis)))
            if offset.Dot(side) < -1e-6:
                return True
        explorer.Next()
    return False


def apply(shape, piece, fuse: bool):
    """One Boolean step; turns of a coil touch end to end, which now and then gives an invalid
    result, fixed by a small fuzzy value (as in Pliable)."""
    for fuzzy in (0.0, 1e-6, 1e-5, 1e-4):
        op = (BRepAlgoAPI_Fuse if fuse else BRepAlgoAPI_Cut)(shape, piece) if fuzzy == 0.0 else None
        if op is None:
            op = BRepAlgoAPI_Fuse() if fuse else BRepAlgoAPI_Cut()
            from OCP.TopTools import TopTools_ListOfShape
            args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
            args.Append(shape)
            tools.Append(piece)
            op.SetArguments(args)
            op.SetTools(tools)
            op.SetFuzzyValue(fuzzy)
            op.Build()
        if op.IsDone() and not op.Shape().IsNull() and BRepCheck_Analyzer(op.Shape()).IsValid():
            return op.Shape()
    raise KernelError("The coil could not be joined to the body cleanly.")


def frame(face, axis: gp_Ax1):
    centre = _centre(face)
    direction, origin = axis.Direction(), axis.Location()
    along = gp_Vec(origin, centre).Dot(gp_Vec(direction))
    foot = origin.Translated(gp_Vec(direction).Multiplied(along))
    return centre, foot, direction, gp_Vec(foot, centre)


def _turn(face, foot, direction, radial, radius, pitch, turns, left):
    spine = helix_wire(foot, direction, radial, radius, pitch, turns, left)
    shell = BRepOffsetAPI_MakePipeShell(spine)
    shell.SetMode(direction)                       # the profile keeps its angle to the axis, as in a screw thread
    shell.Add(TopoDS.Wire_s(TopExp_Explorer(face, TopAbs_WIRE).Current()))
    try:
        shell.Build()
        if shell.IsDone():
            shell.MakeSolid()
    except Exception:
        raise KernelError("The profile cannot be wound along that helix.") from None
    if not shell.IsDone() or shell.Shape().IsNull() or abs(_volume(shell.Shape())) < 1e-9:
        raise KernelError("The profile cannot be wound along that helix (it should lie in a plane through the "
                          "axis and not cross it).")
    return shell.Shape()


def coil(face, axis: gp_Ax1, pitch: float, turns: float, left: bool = False) -> list:
    """The coil as pieces applied one after another: whole turns are copies of one turn moved
    by the pitch, plus a part turn."""
    _centre_pt, foot, direction, radial = frame(face, axis)
    radius = radial.Magnitude()
    if radius < 1e-6:
        raise KernelError("The profile's middle lies on the axis; move the profile away from the axis.")
    if _crosses_axis(face, foot, direction, radial):
        raise KernelError("The profile crosses the axis; keep it on one side of the axis.")
    whole, part = divmod(turns, 1.0)
    if turns - round(turns) == 0 or part > 1 - 1e-9:
        whole, part = round(turns), 0.0
    pieces = []
    if whole:
        one = _turn(face, foot, direction, radial, radius, pitch, 1.0, left)
        for k in range(int(whole)):
            move = gp_Trsf()
            move.SetTranslation(gp_Vec(direction).Multiplied(pitch * k))
            pieces.append(BRepBuilderAPI_Transform(one, move, True).Shape())
    if part > 1e-6:
        rest = _turn(face, foot, direction, radial, radius, pitch, part, left)
        move = gp_Trsf()
        move.SetTranslation(gp_Vec(direction).Multiplied(pitch * whole))
        pieces.append(BRepBuilderAPI_Transform(rest, move, True).Shape())
    return pieces


def pappus_volume(face, axis: gp_Ax1, turns: float) -> float:
    """Exact volume of a helical sweep of a profile lying in a plane through the axis:
    area x 2 pi x (centroid distance from the axis) x turns."""
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    _c, _foot, _d, radial = frame(face, axis)
    return props.Mass() * 2 * math.pi * radial.Magnitude() * turns


def thread_groove(wall, pitch: float, depth: float, length: float, left: bool, open_low: bool, open_high: bool,
                  external: bool = False, from_high: bool = False):
    """The coil pieces that cut a thread into a round hole wall (Pliable's Thread hole), or,
    `external`, into the outside of a round shaft (wide at the crest, narrow at the root).
    A `length` shorter than the wall is measured from the low end, or from the high end
    with `from_high` (a screw's thread starts at its tip)."""
    surface = BRepAdaptor_Surface(wall)
    if surface.GetType() != GeomAbs_Cylinder:
        raise KernelError("Pick a whole round face (a hole wall or a shaft).")
    cylinder = surface.Cylinder()
    radius, axis = cylinder.Radius(), cylinder.Axis()
    u0, u1, v0, v1 = BRepTools.UVBounds_s(wall)
    if u1 - u0 < FULL_TURN:
        raise KernelError("Pick the whole round wall of the hole (this face is only part of it).")
    room = (v1 - v0) if length <= 1e-9 else min(length, v1 - v0)
    if room < 1.5 * pitch:
        raise KernelError("The round face is too short for even one turn of this pitch.")
    full = room >= v1 - v0 - 1e-9
    if from_high and not full:                       # the thread runs from the high end down
        start = (v1 - v0) - room + 0.5 * pitch
        stop = (v1 - v0) - 0.5 * pitch + (pitch if open_high else 0)
    else:
        start = (0.5 - (1 if open_low else 0)) * pitch
        stop = room - 0.5 * pitch + (pitch if open_high and full else 0)
    turns = (stop - start) / pitch
    direction = axis.Direction()
    across = direction.Crossed(gp_Dir(1, 0, 0)) if abs(direction.X()) < 0.9 else \
        direction.Crossed(gp_Dir(0, 1, 0))          # (OCCT 7.9 has no gp_Dir copy constructor)

    def at(along: float, out: float) -> gp_Pnt:
        return axis.Location().Translated(gp_Vec(direction).Multiplied(v0 + along)).Translated(
            gp_Vec(across).Multiplied(out))
    inside = 0.1 * depth
    if external:                                     # from just outside the shaft in to the root
        polygon = BRepBuilderAPI_MakePolygon(at(start - 0.4375 * pitch, radius + inside),
                                             at(start + 0.4375 * pitch, radius + inside),
                                             at(start + 0.125 * pitch, radius - depth),
                                             at(start - 0.125 * pitch, radius - depth), True)
    else:
        polygon = BRepBuilderAPI_MakePolygon(at(start - 0.375 * pitch, radius - inside),
                                             at(start + 0.375 * pitch, radius - inside),
                                             at(start + 0.0625 * pitch, radius + depth),
                                             at(start - 0.0625 * pitch, radius + depth), True)
    profile = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return coil(profile, gp_Ax1(axis.Location(), direction), pitch, turns, left)
