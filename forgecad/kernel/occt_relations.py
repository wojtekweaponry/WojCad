# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable, AGPL-3.0-or-later, commit 0b5429c9c7fcf253ef141e92181954dbf2c5dee2:
#   core/src/pliable/relations.py  (find_related and its tests; the edge-chain helpers left out)
#   core/src/pliable/symmetric.py  (mirror candidates, counterpart, symmetric_faces)
# Changes for ForgeCAD: the two modules joined; imports point at occt_features.Topology
# and the stretch shim; symmetric.py's TOLERANCE renamed SYM_TOLERANCE. Listed in
# docs/THIRD_PARTY.md.
"""Faces related to a picked face (coplanar, parallel, equal radius, coaxial,
symmetric about the model's middle) and the mirror counterpart used by symmetric
push/pull."""
from __future__ import annotations

import math

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane  # noqa: F401
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_REVERSED

from forgecad.kernel.occt_features import Topology
from forgecad.kernel.occt_stretch._shim import OperationError, solids_of


def planar_normal(face):
    """Outward normal of a planar face, or None (Pliable opsgeom.py)."""
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Plane:
        return None
    normal = surface.Plane().Axis().Direction()
    if face.Orientation() == TopAbs_REVERSED:
        normal = normal.Reversed()
    return normal


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


LINEAR_TOL = 1e-5
ANGULAR_TOL = 1e-6
BOX_MARGIN = 0.5  # model units added to a solid's bounding box before a point is judged outside it (the box comes from a triangulation)

# id -> label shown on the chip; the order is the order chips appear
RULES = {
    "coplanar": "Coplanar",
    "parallel": "Parallel",
    "equal_radius": "Equal radius",
    "coaxial": "Coaxial",
    "symmetric": "Symmetric",
}


def _plane_key(face):
    """(unit outward normal, offset along it) of a planar face, or None."""
    normal = planar_normal(face)
    if normal is None:
        return None
    origin = BRepAdaptor_Surface(face).Plane().Location()
    n = (normal.X(), normal.Y(), normal.Z())
    return n, n[0] * origin.X() + n[1] * origin.Y() + n[2] * origin.Z()


def _cylinder_key(face):
    """(radius, axis point, unit axis, is boss) of a cylindrical face, or None."""
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Cylinder:
        return None
    cylinder = surface.Cylinder()
    axis = cylinder.Axis()
    d = axis.Direction()
    p = axis.Location()
    return cylinder.Radius(), (p.X(), p.Y(), p.Z()), (d.X(), d.Y(), d.Z()), face.Orientation() != TopAbs_REVERSED


def _same_line(a, b) -> bool:
    """Two axes (point, unit direction) describe the same infinite line."""
    (pa, da), (pb, db) = a, b
    if abs(abs(sum(x * y for x, y in zip(da, db))) - 1) > ANGULAR_TOL:
        return False
    offset = [x - y for x, y in zip(pa, pb)]
    along = sum(o * d for o, d in zip(offset, da))
    return math.dist(offset, [along * d for d in da]) < LINEAR_TOL


def _same_direction(a, b) -> bool:
    return all(abs(x - y) < ANGULAR_TOL for x, y in zip(a, b))


def _face_signature(face) -> tuple[str, float, tuple[float, float, float]]:
    """(surface type, area, center of mass) used to find a face's mirror image."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    c = props.CentreOfMass()
    return str(BRepAdaptor_Surface(face).GetType()), props.Mass(), (c.X(), c.Y(), c.Z())


def _faces_near(topology: Topology, points) -> set[int]:
    """Ids of the faces whose center of mass could lie at one of `points`: the faces outside every solid and those of a solid
    whose bounding box (enlarged for the triangulation it comes from) holds a point. Measuring every face of a model of
    many bodies is slow, and a face far from the points cannot be a mirror image."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS


    held: set[int] = set()
    near: set[int] = set()
    for solid in solids_of(topology.shape):
        ids = []
        explorer = TopExp_Explorer(solid, TopAbs_FACE)
        while explorer.More():
            face_id = topology.face_id(TopoDS.Face(explorer.Current()))
            if face_id is not None:
                ids.append(face_id)
            explorer.Next()
        held.update(ids)
        box = Bnd_Box()
        BRepBndLib.Add_s(solid, box)
        box.Enlarge(BOX_MARGIN)
        if any(not box.IsOut(gp_Pnt(*p)) for p in points):
            near.update(ids)
    near.update(i for i in range(topology.face_count) if i not in held)
    return near


def _symmetric_faces(topology: Topology, face_id: int) -> list[int]:
    """Faces that are the mirror image of the face across a mid-plane of the model's bounding box (one of the
    three planes through the box center), of the same surface type and area. A face on the plane is its own mirror."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.Add_s(topology.shape, box)
    lo, hi = box.CornerMin(), box.CornerMax()
    middle = ((lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2)
    kind, area, centre = _face_signature(topology.face(face_id))
    mirrors = [tuple(2 * middle[a] - centre[a] if a == axis else centre[a] for a in range(3)) for axis in range(3)]
    possible = _faces_near(topology, mirrors)
    found = set()
    for other_id, other in topology.faces():
        if other_id == face_id or other_id not in possible:
            continue
        other_kind, other_area, other_centre = _face_signature(other)
        if other_kind != kind or abs(other_area - area) > 1e-4 * max(area, 1.0):
            continue
        for axis in range(3):
            mirrored = list(centre)
            mirrored[axis] = 2 * middle[axis] - centre[axis]
            if abs(mirrored[axis] - centre[axis]) > LINEAR_TOL * 10 and math.dist(mirrored, other_centre) < 1e-4:
                found.add(other_id)
    return sorted(found)


def find_related(topology: Topology, face_id: int) -> list[dict]:
    """Rules with at least one matching face: [{"id", "label", "faces": [face ids]}] (the face itself excluded)."""
    face = topology.face(face_id)
    found: dict[str, list[int]] = {}
    plane = _plane_key(face)
    cylinder = _cylinder_key(face)
    for other_id, other in topology.faces():
        if other_id == face_id:
            continue
        if plane is not None:
            key = _plane_key(other)
            if key is not None and all(abs(a - b) < ANGULAR_TOL for a, b in zip(plane[0], key[0])) and abs(plane[1] - key[1]) < LINEAR_TOL:
                found.setdefault("coplanar", []).append(other_id)
            elif key is not None and _same_direction(plane[0], key[0]):
                found.setdefault("parallel", []).append(other_id)
        if cylinder is not None:
            key = _cylinder_key(other)
            if key is None:
                continue
            if abs(cylinder[0] - key[0]) < LINEAR_TOL and cylinder[3] == key[3]:
                found.setdefault("equal_radius", []).append(other_id)
            if abs(cylinder[0] - key[0]) >= LINEAR_TOL and _same_line(cylinder[1:3], key[1:3]):
                found.setdefault("coaxial", []).append(other_id)
    mirrors = _symmetric_faces(topology, face_id)
    if mirrors:
        found["symmetric"] = mirrors
    return [{"id": rule, "label": RULES[rule], "faces": found[rule]} for rule in RULES if rule in found]


# ---- symmetric.py ----
SYM_TOLERANCE = 1e-3
ORIGIN_PLANES = (
    {"name": "XY origin plane", "origin": (0.0, 0.0, 0.0), "normal": (0.0, 0.0, 1.0)},
    {"name": "XZ origin plane", "origin": (0.0, 0.0, 0.0), "normal": (0.0, 1.0, 0.0)},
    {"name": "YZ origin plane", "origin": (0.0, 0.0, 0.0), "normal": (1.0, 0.0, 0.0)},
)


def centre_and_area(face) -> tuple[tuple[float, float, float], float]:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    c = props.CentreOfMass()
    return (c.X(), c.Y(), c.Z()), props.Mass()


def mirror_candidates(face, datums) -> list[dict]:
    """The planes parallel to a planar face that it does not lie in, nearest first: the origin planes and the datum
    planes (each `{name, origin, normal, distance}`, `distance` being the face's signed distance from the plane)."""
    normal = planar_normal(face)
    if normal is None:
        return []
    n = (normal.X(), normal.Y(), normal.Z())
    centre, _ = centre_and_area(face)
    planes = [dict(p) for p in ORIGIN_PLANES]
    planes += [{"name": d["name"], "origin": tuple(d["plane"]["origin"]), "normal": tuple(d["plane"]["normal"])} for d in datums]
    found = []
    for plane in planes:
        length = math.sqrt(_dot(plane["normal"], plane["normal"])) or 1.0
        pn = tuple(c / length for c in plane["normal"])
        if abs(_dot(pn, n)) < 1 - 1e-6:
            continue
        distance = _dot(tuple(c - o for c, o in zip(centre, plane["origin"])), pn)
        if abs(distance) < SYM_TOLERANCE:
            continue
        found.append({**plane, "normal": pn, "distance": distance})
    return sorted(found, key=lambda p: abs(p["distance"]))


def counterpart(topology, face, plane: dict):
    """The face of the model that mirrors `face` in `plane`, or None."""
    normal = planar_normal(face)
    n = (normal.X(), normal.Y(), normal.Z())
    centre, area = centre_and_area(face)
    mirrored = tuple(c - 2 * plane["distance"] * k for c, k in zip(centre, plane["normal"]))
    scale = max(1.0, area**0.5)
    for _, other in topology.faces():
        if other.IsSame(face):
            continue
        other_normal = planar_normal(other)
        if other_normal is None or _dot((other_normal.X(), other_normal.Y(), other_normal.Z()), n) > -1 + 1e-6:
            continue
        other_centre, other_area = centre_and_area(other)
        if abs(other_area - area) > SYM_TOLERANCE * max(1.0, area):
            continue
        if math.dist(other_centre, mirrored) <= SYM_TOLERANCE * scale:
            return other
    return None


def symmetric_faces(topology, faces: list, datums) -> list:
    """The faces that move together for a symmetric push/pull of `faces` (a selection of solid faces)."""
    if any(planar_normal(f) is None for f in faces):
        raise OperationError("Symmetric push/pull works on flat faces only")
    if len(faces) == 2:
        a, b = (planar_normal(f) for f in faces)
        if not a.IsOpposite(b, 1e-6):
            raise OperationError("Symmetric push/pull of two faces needs two parallel faces that face away from each other")
        return list(faces)
    if len(faces) != 1:
        raise OperationError("Symmetric push/pull needs one face, two parallel faces, or a sketch face")
    candidates = mirror_candidates(faces[0], datums)
    if not candidates:
        raise OperationError("No origin plane or datum plane is parallel to this face; add a datum plane to push/pull about")
    for plane in candidates:
        other = counterpart(topology, faces[0], plane)
        if other is not None:
            return [faces[0], other]
    raise OperationError(f"The model has no matching face on the other side of the {candidates[0]['name']}; add a datum plane to push/pull about")
