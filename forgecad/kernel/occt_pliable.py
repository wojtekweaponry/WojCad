# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable, AGPL-3.0-or-later, commit 0b5429c9c7fcf253ef141e92181954dbf2c5dee2:
#   core/src/pliable/pushpull_upto.py   (_target_plane, _boundary_points, _reach, _clip, pull_up_to_face)
#   core/src/pliable/pushpull_curved.py (profile_samples, reach_distances, pad_to_curved_face)
#   core/src/pliable/pushpull.py        (_curved_prism -> curved_slab)
# Changes for ForgeCAD: adapted from OCCT 8.0 to OCCT 7.9 (cadquery-ocp) static-method
# spellings; plain (x, y, z) direction tuples instead of Pliable's ops helpers;
# raises ForgeCAD's KernelError; adds the reverse case (pushing a face back to a
# target inside the body, which removes material); tighter volume checks for
# flat targets. Listed in docs/THIRD_PARTY.md.
"""Push/pull up to a face: a flat face of a body is extruded along its normal
until it ends exactly on a chosen target face, flat or curved.

Each function returns the "pad" solid (material to add) or "cutter" (material
to remove) and the bounds its volume must fall within; the caller fuses or
cuts it through the kernel's checked Boolean.
"""
from __future__ import annotations

import math

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepFeat import BRepFeat_MakePrism
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeHalfSpace, BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.TopAbs import TopAbs_EDGE, TopAbs_IN
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax3, gp_Dir, gp_Lin, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Vec

from forgecad.core.errors import KernelError

MIN_DISTANCE = 1e-6      # a target closer than this along the pull is "not ahead"
SAMPLES = 24             # points per boundary edge when measuring how far the target plane is
GRID = 11                # sample points per direction across a profile for curved targets
VOLUME_SLACK = 0.1       # curved targets: pad volume within area x sampled reach (+/- 10 %)


def area_of(shape) -> float:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    return props.Mass()


def volume_of(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def is_flat(face) -> bool:
    return BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane


def _boundary_points(face) -> list:
    points = []
    explorer = TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(explorer.Current()))
        explorer.Next()
        first, last = curve.FirstParameter(), curve.LastParameter()
        points.extend(curve.Value(first + (last - first) * k / SAMPLES) for k in range(SAMPLES + 1))
    return points


def _target_plane(target):
    plane = BRepAdaptor_Surface(target).Plane()
    return plane.Location(), plane.Axis().Direction()


def _reach(face, pull: tuple, origin, normal) -> tuple[float, float]:
    """(nearest, farthest) distance along `pull` from the face's boundary to the target plane."""
    slope = normal.X() * pull[0] + normal.Y() * pull[1] + normal.Z() * pull[2]
    if abs(slope) < 1e-6:
        raise KernelError("The target face is parallel to the push/pull direction, so it is never reached.")
    steps = [((origin.X() - p.X()) * normal.X() + (origin.Y() - p.Y()) * normal.Y()
              + (origin.Z() - p.Z()) * normal.Z()) / slope for p in _boundary_points(face)]
    return min(steps), max(steps)


def _prism(face, pull: tuple, distance: float):
    maker = BRepPrimAPI_MakePrism(face, gp_Vec(pull[0] * distance, pull[1] * distance, pull[2] * distance))
    maker.Build()
    if not maker.IsDone():
        raise KernelError("OCCT could not extrude a selected face.")
    return maker.Shape()


def _clip(prism, face, origin, normal):
    """The part of `prism` on the profile's side of the target plane."""
    size = 1e5
    sheet = BRepBuilderAPI_MakeFace(gp_Pln(gp_Ax3(origin, gp_Dir(normal.X(), normal.Y(), normal.Z()))),
                                    -size, size, -size, size).Face()
    inside = _boundary_points(face)[0]
    half = BRepPrimAPI_MakeHalfSpace(sheet, gp_Pnt(inside.X(), inside.Y(), inside.Z())).Solid()
    common = BRepAlgoAPI_Common(prism, half)
    if not common.IsDone() or common.Shape().IsNull():
        raise KernelError("Could not end the push/pull on the target face.")
    return common.Shape()


def to_flat_target(face, outward: tuple, target) -> tuple[str, object, float, float]:
    """Pad or cutter that takes the flat `face` to the flat `target` plane.

    Returns (role, solid, min volume, max volume), role "add" when the target is
    ahead of the face (outside the body) or "remove" when it is behind it."""
    origin, normal = _target_plane(target)
    area = area_of(face)
    for role, pull in (("add", outward), ("remove", tuple(-v for v in outward))):
        near, far = _reach(face, pull, origin, normal)
        if near > MIN_DISTANCE:
            solid = _prism(face, pull, far)
            if far - near > 1e-6 * max(1.0, far):          # tilted target: end flush on the plane
                solid = _clip(solid, face, origin, normal)
            return role, solid, area * near, area * far
        if far > MIN_DISTANCE:
            break                                          # the plane cuts through the face itself
    raise KernelError("The target face cuts through the face being moved, or lies in its plane; "
                      "pick a target that is wholly ahead of or behind it.")


def _profile_samples(face) -> list:
    adaptor = BRepAdaptor_Surface(face)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    points = []
    for i in range(GRID):
        for j in range(GRID):
            u = u0 + (u1 - u0) * (i + 0.5) / GRID
            v = v0 + (v1 - v0) * (j + 0.5) / GRID
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-7).State() == TopAbs_IN:
                points.append(adaptor.Value(u, v))
    return points


def _reach_distances(face, pull: tuple, target) -> list:
    finder = IntCurvesFace_ShapeIntersector()
    finder.Load(target, 1e-6)
    out = []
    for point in _profile_samples(face):
        finder.PerformNearest(gp_Lin(point, gp_Dir(*pull)), MIN_DISTANCE, 1e9)
        out.append(finder.WParameter(1) if finder.NbPnt() > 0 else None)
    return out


def to_curved_target(shape, face, outward: tuple, target) -> tuple[str, object, float, float]:
    """Pad that takes the flat `face` outward until it ends on the curved `target`.
    The result is trusted only when rays from sample points of the face all reach
    the target and the pad's volume agrees with those distances."""
    reaches = _reach_distances(face, outward, target)
    if not reaches:
        raise KernelError("Could not sample the face being moved.")
    if any(r is None for r in reaches):
        raise KernelError("The target face does not cover the whole face being moved, or lies behind it "
                          "(curved targets can only be reached by adding material).")
    area = area_of(face)
    base = BRepAdaptor_Surface(face).Plane()
    base_plane = BRepBuilderAPI_MakeFace(gp_Pln(base.Location(), gp_Dir(*outward)), -1e5, 1e5, -1e5, 1e5).Face()
    feature = BRepFeat_MakePrism()
    feature.Init(shape, face, base_plane, gp_Dir(*outward), 1, False)
    try:
        feature.Perform(target)
    except Exception:
        raise KernelError("Could not end the push/pull on the curved target face.") from None
    if not feature.IsDone() or feature.Shape().IsNull():
        raise KernelError("Could not end the push/pull on the curved target face.")
    cut = BRepAlgoAPI_Cut(feature.Shape(), shape)
    pad = cut.Shape() if cut.IsDone() else None
    if pad is None or pad.IsNull():
        raise KernelError("Could not end the push/pull on the curved target face.")
    lo, hi = area * min(reaches) * (1 - VOLUME_SLACK), area * max(reaches) * (1 + VOLUME_SLACK)
    if not lo <= volume_of(pad) <= hi:
        raise KernelError("The push/pull to the curved face came out with an unexpected volume; refusing it.")
    return "add", pad, lo, hi


def direction_ok(v: tuple) -> bool:
    return all(math.isfinite(c) for c in v) and abs(math.hypot(*v) - 1.0) < 1e-6


# Ported from Pliable core/src/pliable/pushpull.py (_curved_prism), same commit.
def curved_slab(face, distance: float):
    """A solid slab between a curved face and its copy moved `distance` along the
    surface normal (outward from the body when positive), for growing or
    shrinking a patch of a cylinder, cone, sphere or similar surface."""
    from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Skin
    from OCP.GeomAbs import GeomAbs_Arc
    from OCP.TopAbs import TopAbs_SOLID
    try:
        offset = BRepOffset_MakeOffset(face, distance, 1e-4, BRepOffset_Skin, False, False, GeomAbs_Arc, True, False)
    except Exception:
        raise KernelError("This curved face cannot be pushed or pulled (the offset failed).") from None
    if not offset.IsDone() or offset.Shape().IsNull() or offset.Shape().ShapeType() != TopAbs_SOLID:
        raise KernelError("This curved face cannot be pushed or pulled by that distance (the offset failed).")
    return offset.Shape()


def expected_slab_volume(face, distance: float) -> tuple[float, float]:
    """Bounds for the slab volume. Exact (up to 1e-6) for full or partial
    cylinders; otherwise area x distance with slack for the curvature."""
    from OCP.GeomAbs import GeomAbs_Cylinder
    adaptor = BRepAdaptor_Surface(face)
    area, d = area_of(face), abs(distance)
    if adaptor.GetType() == GeomAbs_Cylinder:
        r = adaptor.Cylinder().Radius()
        # Area = r * angle * h; slab = angle * h * |(r +/- d)^2 - r^2| / 2. The sign depends on
        # whether the slab grows outward or inward from the axis, which both cases bound.
        grow = area / r * ((r + d) ** 2 - r * r) / 2
        shrink = area / r * (r * r - max(r - d, 0.0) ** 2) / 2
        return min(grow, shrink) * (1 - 1e-6), max(grow, shrink) * (1 + 1e-6)
    return area * d * 0.5, area * d * 1.5
