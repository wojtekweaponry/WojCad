# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable, AGPL-3.0-or-later, commit 0b5429c9c7fcf253ef141e92181954dbf2c5dee2:
#   core/src/pliable/shared/roundchain.py  (_round_radius, _tangent_neighbours, round_chain, rebuild_chain)
#   core/src/pliable/shared/faces.py       (_rebuild_round)
#   core/src/pliable/tools/resize_chamfer.py (_sides)
# Changes for ForgeCAD: one function for single fillets, chains and chamfers; Pliable's
# Topology replaced by occt_features.Topology; finish() replaced by the caller's
# validity check; KernelError. Listed in docs/THIRD_PARTY.md.
"""Resizing fillets and chamfers on a solid with no history: the round is removed
(its neighbours extend back to a sharp edge) and that edge is rounded again."""
from __future__ import annotations

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from forgecad.core.errors import KernelError
from forgecad.kernel.occt_features import Topology
from forgecad.kernel.occt_stretch._shim import _follow, _tangent

MIN_SIZE = 1e-4


def _face_edges(face) -> list:
    out, ex = [], TopExp_Explorer(face, TopAbs_EDGE)
    while ex.More():
        e = TopoDS.Edge_s(ex.Current())
        if not any(e.IsSame(o) for o in out):
            out.append(e)
        ex.Next()
    return out


def round_radius(face) -> float | None:
    surface = BRepAdaptor_Surface(face)
    kind = surface.GetType()
    if kind == GeomAbs_Cylinder:
        return surface.Cylinder().Radius()
    if kind == GeomAbs_Sphere:
        return surface.Sphere().Radius()
    if kind == GeomAbs_Torus:
        return surface.Torus().MinorRadius()
    return None


def _tangent_neighbours(topology, face) -> list:
    found = []
    for edge in _face_edges(face):
        for other in topology.edge_faces(edge):
            if not other.IsSame(face) and _tangent(edge, face, other) and not any(other.IsSame(n) for n in found):
                found.append(other)
    return found


def round_chain(topology, face):
    """The fillet faces tangent-connected to `face` with its radius, and the pairs of faces each strip rolls between."""
    radius = round_radius(face)
    chain = [face]
    if radius is not None:
        todo = [face]
        while todo:
            for other in _tangent_neighbours(topology, todo.pop()):
                r = round_radius(other)
                if r is not None and abs(r - radius) < 1e-6 and not any(other.IsSame(c) for c in chain):
                    chain.append(other)
                    todo.append(other)
    pairs = []
    for member in chain:
        outside = [n for n in _tangent_neighbours(topology, member) if not any(n.IsSame(c) for c in chain)]
        if len(outside) == 2:
            pairs.append((outside[0], outside[1]))
    return chain, pairs


def chamfer_sides(topology, face) -> list:
    """A simple chamfer's two long edges with the face across each: [(edge, neighbour), (edge, neighbour)]."""
    if BRepAdaptor_Surface(face).GetType() != GeomAbs_Plane:
        raise KernelError("Pick the flat face of a chamfer.")
    edges = _face_edges(face)
    if len(edges) != 4:
        raise KernelError("That face is not a simple chamfer (it should have four edges).")

    def length(edge) -> float:
        props = GProp_GProps()
        BRepGProp.LinearProperties_s(edge, props)
        return props.Mass()
    sides = []
    for edge in sorted(edges, key=length, reverse=True)[:2]:
        others = [f for f in topology.edge_faces(edge) if not f.IsSame(face)]
        if len(others) != 1:
            raise KernelError("That face is not a simple chamfer.")
        sides.append((edge, others[0]))
    return sides


def resize(shape, face, size: float, chamfer: bool, second: float | None = None, end_size: float = 0.0):
    """The shape with the fillet (or chamfer) that `face` belongs to rounded again at `size`."""
    topology = Topology(shape)
    if chamfer:
        sides = chamfer_sides(topology, face)
        chain, pairs = [face], [(sides[0][1], sides[1][1])]
    else:
        if round_radius(face) is None and BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane:
            raise KernelError("That face is flat; pick the round face of a fillet.")
        chain, pairs = round_chain(topology, face)
        if len(chain) == 1:
            neighbours = _tangent_neighbours(topology, face)
            if len(neighbours) != 2:
                raise KernelError("That face is not a fillet between two faces.")
            pairs = [(neighbours[0], neighbours[1])]
        elif end_size > MIN_SIZE:
            raise KernelError("A variable radius can only be set on a fillet between two faces.")
        if not pairs:
            raise KernelError("Could not find the faces this fillet rolls between.")
    remover = BRepAlgoAPI_Defeaturing()
    remover.SetShape(shape)
    for member in chain:
        remover.AddFaceToRemove(member)
    remover.SetRunParallel(True)
    remover.Build()
    if not remover.IsDone() or remover.Shape().IsNull():
        raise KernelError("Could not remove this round to resize it.")
    sharp = remover.Shape()
    if size < MIN_SIZE and (second is None or second < MIN_SIZE):
        return sharp
    if size < MIN_SIZE or (second is not None and second < MIN_SIZE):
        raise KernelError("Both chamfer distances must be positive (both 0 leaves the sharp edge).")
    rebuilt = Topology(sharp)
    edges = []
    first_faces = []
    for a, b in pairs:
        fa, fb = _follow(remover.History(), [a]), _follow(remover.History(), [b])
        if len(fa) != 1 or len(fb) != 1:
            raise KernelError("Could not find the sharp edge left by this round.")
        found = []
        ex = TopExp_Explorer(sharp, TopAbs_EDGE)
        while ex.More():
            e = TopoDS.Edge_s(ex.Current())
            ex.Next()
            faces = rebuilt.edge_faces(e)
            if any(f.IsSame(fa[0]) for f in faces) and any(f.IsSame(fb[0]) for f in faces) \
                    and not any(e.IsSame(x) for x in found + edges):
                found.append(e)
        if not found:
            raise KernelError("Could not find the sharp edge left by this round.")
        edges += found
        first_faces += [TopoDS.Face_s(fa[0])] * len(found)
    try:
        if chamfer:
            maker = BRepFilletAPI_MakeChamfer(sharp)
            for e, f in zip(edges, first_faces):
                if second is not None and abs(second - size) > MIN_SIZE:
                    maker.Add(size, second, e, f)
                else:
                    maker.Add(size, e)
        else:
            maker = BRepFilletAPI_MakeFillet(sharp)
            for e in edges:
                if end_size > MIN_SIZE:
                    maker.Add(size, end_size, e)
                else:
                    maker.Add(size, e)
        maker.Build()
    except Exception:
        raise KernelError("OCCT could not round these edges at this size (too big for the faces beside them?).") from None
    if not maker.IsDone() or maker.Shape().IsNull():
        raise KernelError("OCCT could not round these edges at this size.")
    return maker.Shape()
