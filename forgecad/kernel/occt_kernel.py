# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""GeometryKernel implemented with Open CASCADE Technology via the OCP bindings.

This is the only modeling module that imports OCP. (The 3D viewport is the
only other place OCP is imported, for display.)
"""
from __future__ import annotations

import math
import os
import tempfile
from importlib import metadata
from typing import Sequence

import OCP.TopAbs as ta
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeSolid, BRepBuilderAPI_MakeWire,
                                BRepBuilderAPI_Sewing, BRepBuilderAPI_Transform)
from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance
from OCP.ShapeFix import ShapeFix_Shape
from OCP.TopExp import TopExp_Explorer
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane, GeomAbs_Torus
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IGESControl import IGESControl_Controller, IGESControl_Reader, IGESControl_Writer
from OCP.StlAPI import StlAPI_Reader, StlAPI_Writer
from OCP.BRepAlgoAPI import (BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Defeaturing, BRepAlgoAPI_Fuse,
                             BRepAlgoAPI_Section)
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.BRepTools import BRepTools
from OCP.gp import gp_Trsf, gp_Ax1, gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from OCP.GC import GC_MakeArcOfCircle
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape, TopTools_ListOfShape
from OCP.BRepOffsetAPI import (BRepOffsetAPI_DraftAngle, BRepOffsetAPI_MakePipe, BRepOffsetAPI_MakeThickSolid,
                               BRepOffsetAPI_ThruSections)
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from forgecad.core.errors import KernelError
from forgecad.kernel.interface import (GeometryKernel, check_edge_selector, check_hole_changes, check_live_rules, check_round_mode, check_face_selector, face_matches, check_revolve_input, edge_matches,
                                       revolve_volume)
from forgecad.kernel.types import (CircleLoop, PathLoop, Plane, PolyLoop, Pt2, Region, Seg, Shape,
                                   ShapeDiagnosis, ShapeSignature)

# OCCT's integer codes for the "write.step.unit" parameter.
_STEP_UNIT_CODE = {"inch": 1, "mm": 2}

# A built shape may differ from its analytic expectation by at most this
# relative amount before the kernel refuses to return it.
_REL_CHECK = 1e-6


def _pnt(p) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _dir(v) -> gp_Dir:
    return gp_Dir(float(v[0]), float(v[1]), float(v[2]))


class OcctKernel(GeometryKernel):
    name = "OCCT"

    def version(self) -> str:
        try:
            return "OCP " + metadata.version("cadquery-ocp")
        except metadata.PackageNotFoundError:
            return "OCP (version unknown)"

    # --- construction -----------------------------------------------------
    def _wire(self, plane: Plane, loop, *, reverse: bool):
        """Build a wire. Outer wires run CCW about the normal, holes CW."""
        mw = BRepBuilderAPI_MakeWire()
        if isinstance(loop, CircleLoop):
            n = plane.normal
            axis_dir = (-n[0], -n[1], -n[2]) if reverse else n
            ax = gp_Ax2(_pnt(plane.to_3d(loop.cx, loop.cy)), _dir(axis_dir), _dir(plane.x_dir))
            me = BRepBuilderAPI_MakeEdge(gp_Circ(ax, float(loop.r)))
            if not me.IsDone():
                raise KernelError("Could not build a circle edge.")
            mw.Add(me.Edge())
        elif isinstance(loop, PathLoop):
            segs = [seg.reversed() for seg in reversed(loop.segments)] if reverse else list(loop.segments)
            for seg in segs:
                a, b = _pnt(plane.to_3d(*seg.start)), _pnt(plane.to_3d(*seg.end))
                if seg.is_arc:
                    mid = _pnt(plane.to_3d(*seg.point_at(0.5)))
                    maker = GC_MakeArcOfCircle(a, mid, b)
                    if not maker.IsDone():
                        raise KernelError("Could not build an arc edge.")
                    me = BRepBuilderAPI_MakeEdge(maker.Value())
                else:
                    me = BRepBuilderAPI_MakeEdge(a, b)
                if not me.IsDone():
                    raise KernelError("Could not build a profile edge (zero length?).")
                mw.Add(me.Edge())
        elif isinstance(loop, PolyLoop):
            pts = list(reversed(loop.points)) if reverse else list(loop.points)
            for i, a in enumerate(pts):
                b = pts[(i + 1) % len(pts)]
                me = BRepBuilderAPI_MakeEdge(_pnt(plane.to_3d(*a)), _pnt(plane.to_3d(*b)))
                if not me.IsDone():
                    raise KernelError("Could not build a line edge (zero length?).")
                mw.Add(me.Edge())
        else:  # pragma: no cover - guarded by the type system
            raise KernelError(f"Unsupported loop type {type(loop).__name__}.")
        if not mw.IsDone():
            raise KernelError("Could not join profile edges into a closed wire.")
        return mw.Wire()

    def rib(self, shape: Shape, plane: Plane, segments: Sequence, thickness: float) -> Shape:
        from OCP.BRepFeat import BRepFeat_MakeLinearForm
        from OCP.Geom import Geom_Plane
        if not thickness > 0:
            raise KernelError("The rib thickness must be greater than zero.")
        pln = gp_Pln(gp_Ax3(_pnt(plane.origin), _dir(plane.normal), _dir(plane.x_dir)))
        half = thickness / 2.0
        n = plane.normal
        before_volume, before_area = self._volume(shape.native), self._section_area(shape.native, pln)
        # OCCT grows the rib to one side of the line, set by the line's direction: try
        # both and keep the smaller rib, which is the one closing against the near body
        candidates = []
        for segs in (list(segments), [seg.reversed() for seg in reversed(segments)]):
            form = BRepFeat_MakeLinearForm(shape.native, self._open_wire(plane, segs), Geom_Plane(pln),
                                           gp_Vec(n[0] * half, n[1] * half, n[2] * half),
                                           gp_Vec(-n[0] * half, -n[1] * half, -n[2] * half), 1, True)
            try:
                form.Perform()
            except Exception:  # OCCT raises Standard_Failure subclasses; try the other side
                continue
            if not form.IsDone():
                continue
            result = Shape(form.Shape())
            if self.check(result):
                continue
            added = self._volume(result.native) - before_volume
            grown = self._section_area(result.native, pln) - before_area
            if added > 1e-9 and abs(added - thickness * grown) <= 1e-6 * max(1.0, added):
                candidates.append((added, result))
        if not candidates:
            raise KernelError("OCCT could not make the rib: the line's ends must reach the body.")
        return min(candidates, key=lambda c: c[0])[1]

    def _open_wire(self, plane: Plane, segments):
        mw = BRepBuilderAPI_MakeWire()
        for seg in segments:
            a, b = _pnt(plane.to_3d(*seg.start)), _pnt(plane.to_3d(*seg.end))
            if seg.is_arc:
                maker = GC_MakeArcOfCircle(a, _pnt(plane.to_3d(*seg.point_at(0.5))), b)
                me = BRepBuilderAPI_MakeEdge(maker.Value())
            else:
                me = BRepBuilderAPI_MakeEdge(a, b)
            if not me.IsDone():
                raise KernelError("Could not build an edge of the line (zero length?).")
            mw.Add(me.Edge())
        if not mw.IsDone():
            raise KernelError("The lines and arcs do not join into one chain.")
        return mw.Wire()

    def _section_area(self, native, pln) -> float:
        """Area of the body's cut by a plane (the faces lying in it)."""
        big = BRepBuilderAPI_MakeFace(pln, -1e5, 1e5, -1e5, 1e5).Face()
        op = BRepAlgoAPI_Common(native, big)
        if not op.IsDone():
            raise KernelError("OCCT could not cut the body with the sketch plane.")
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(op.Shape(), props)
        return props.Mass()

    def _face(self, plane: Plane, region: Region):
        pln = gp_Pln(gp_Ax3(_pnt(plane.origin), _dir(plane.normal), _dir(plane.x_dir)))
        mf = BRepBuilderAPI_MakeFace(pln, self._wire(plane, region.outer, reverse=False), True)
        for hole in region.holes:
            mf.Add(self._wire(plane, hole, reverse=True))
        if not mf.IsDone():
            raise KernelError("Could not build a planar face from the profile.")
        face = mf.Face()
        if not BRepCheck_Analyzer(face).IsValid():
            raise KernelError("The profile produced an invalid face.")
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        if abs(props.Mass() - region.area) > _REL_CHECK * max(region.area, 1.0):
            raise KernelError(
                f"Profile face area {props.Mass():.6f} mm^2 does not match the sketch "
                f"({region.area:.6f} mm^2); refusing to build a solid from it.")
        return face

    def extrude(self, plane: Plane, regions: Sequence[Region], start: float, length: float) -> Shape:
        if not regions:
            raise KernelError("Nothing to extrude: the profile has no closed regions.")
        if not length > 0.0:
            raise KernelError("Extrusion length must be greater than zero.")
        base = plane.offset(start)
        n = plane.normal
        vec = gp_Vec(n[0] * length, n[1] * length, n[2] * length)
        solids = []
        expected_volume = 0.0
        for region in regions:
            prism = BRepPrimAPI_MakePrism(self._face(base, region), vec)
            prism.Build()
            if not prism.IsDone():
                raise KernelError("OCCT could not sweep the profile into a solid.")
            solids.append(prism.Shape())
            expected_volume += region.area * length
        native = solids[0] if len(solids) == 1 else self._compound_native(solids)
        shape = Shape(native)
        problems = self.check(shape)
        if problems:
            raise KernelError("Extrusion produced invalid geometry: " + "; ".join(problems))
        volume = self._volume(native)
        if abs(volume - expected_volume) > _REL_CHECK * max(expected_volume, 1.0):
            raise KernelError(
                f"Extrusion volume {volume:.6f} mm^3 does not match the expected "
                f"{expected_volume:.6f} mm^3; refusing to return the solid.")
        return shape

    def revolve(self, plane: Plane, regions: Sequence[Region], axis_point: Pt2, axis_dir: Pt2,
                angle_deg: float) -> Shape:
        check_revolve_input(regions, axis_point, axis_dir, angle_deg)
        n = math.hypot(*axis_dir)
        d2 = (axis_dir[0] / n, axis_dir[1] / n)
        o3 = plane.to_3d(*axis_point)
        p3 = plane.to_3d(axis_point[0] + d2[0], axis_point[1] + d2[1])
        axis = gp_Ax1(_pnt(o3), gp_Dir(p3[0] - o3[0], p3[1] - o3[1], p3[2] - o3[2]))
        angle = math.radians(angle_deg)
        solids = []
        for region in regions:
            maker = (BRepPrimAPI_MakeRevol(self._face(plane, region), axis) if angle_deg >= 360.0
                     else BRepPrimAPI_MakeRevol(self._face(plane, region), axis, angle))
            maker.Build()
            if not maker.IsDone():
                raise KernelError("OCCT could not revolve the profile.")
            solids.append(maker.Shape())
        shape = Shape(solids[0] if len(solids) == 1 else self._compound_native(solids))
        problems = self.check(shape)
        if problems:
            raise KernelError("Revolve produced invalid geometry: " + "; ".join(problems))
        expected = revolve_volume(regions, axis_point, d2, angle)
        volume = self._volume(shape.native)
        if abs(volume - expected) > 1e-4 * max(expected, 1.0):     # Pappus' theorem
            raise KernelError(f"Revolve volume {volume:.6f} mm^3 does not match the expected "
                              f"{expected:.6f} mm^3; refusing to return the solid.")
        return shape

    def boolean(self, operation: str, target: Shape, tools: Sequence[Shape]) -> Shape:
        if operation not in ("union", "subtract", "intersect"):
            raise KernelError(f"Unknown Boolean operation '{operation}'.")
        if not tools:
            raise KernelError("A Boolean operation needs at least one tool body.")
        # One tool at a time: OCCT requires the shapes within one argument not to
        # overlap each other, which pattern copies often do. Each step is checked.
        result = target
        for tool in tools:
            result = self._boolean_step(operation, result, tool)
        return result

    def _boolean_step(self, operation: str, target: Shape, tool: Shape) -> Shape:
        va, vt = self._volume(target.native), self._volume(tool.native)
        cls = {"union": BRepAlgoAPI_Fuse, "subtract": BRepAlgoAPI_Cut, "intersect": BRepAlgoAPI_Common}[operation]
        op = cls(target.native, tool.native)
        op.Build()
        if not op.IsDone():
            raise KernelError(f"OCCT could not compute the {operation}.")
        unify = ShapeUpgrade_UnifySameDomain(op.Shape(), True, True, False)   # merge split faces
        unify.Build()
        native = unify.Shape()
        shape = Shape(native)
        problems = self.check(shape)
        if problems:
            raise KernelError(f"The {operation} produced invalid geometry: " + "; ".join(problems))
        v = self._volume(native)
        tol = 1e-6 * max(va, vt, 1.0)
        if self._count(native, ta.TopAbs_SOLID) == 0 or v <= tol:
            raise KernelError(f"The {operation} leaves no material (the bodies may not overlap).")
        # Inclusion-exclusion: union = a + t - common, cut = a - common, with 0 <= common <= min(a, t).
        # Verify the result against an independent intersection volume.
        common = self._common_volume(target.native, tool.native)
        expected = {"union": va + vt - common, "subtract": va - common, "intersect": common}[operation]
        if abs(v - expected) > 1e-6 * max(va, vt, 1.0):
            raise KernelError(f"The {operation} result volume {v:.6f} mm^3 disagrees with the expected "
                              f"{expected:.6f} mm^3; refusing to return it.")
        return shape

    def _common_volume(self, a, b) -> float:
        op = BRepAlgoAPI_Common(a, b)
        op.Build()
        if not op.IsDone():
            raise KernelError("OCCT could not check the Boolean result.")
        return self._volume(op.Shape())

    def fillet(self, shape: Shape, edges: dict, radius: float, chamfer: bool = False,
               size2: float = 0.0, mode: str = "") -> tuple[Shape, int]:
        check_edge_selector(edges)
        check_round_mode(chamfer, mode, radius, size2)
        what = "chamfer" if chamfer else "fillet"
        chosen = self._select_edges(shape, edges)
        if not chosen:
            raise KernelError(f"No edges match the {what} edge selection.")
        maker = BRepFilletAPI_MakeChamfer(shape.native) if chamfer else BRepFilletAPI_MakeFillet(shape.native)
        faces_of = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape.native, ta.TopAbs_EDGE, ta.TopAbs_FACE, faces_of)
        for edge in chosen:
            if mode == "variable":
                maker.Add(float(radius), float(size2), edge)
            elif mode in ("two_distances", "distance_angle"):
                # the first distance is measured on the edge's first face (as OCCT lists them)
                face = TopoDS.Face_s(faces_of.FindFromKey(edge).First())
                if mode == "two_distances":
                    maker.Add(float(radius), float(size2), edge, face)
                else:
                    maker.AddDA(float(radius), math.radians(float(size2)), edge, face)
            else:
                maker.Add(float(radius), edge)
        try:
            maker.Build()
        except Exception as exc:   # OCCT raises Standard_Failure for impossible fillets
            raise KernelError(f"OCCT could not {what} these edges with size {radius:g} mm "
                              f"(too large for the geometry?). ({exc})") from None
        if not maker.IsDone():
            raise KernelError(f"OCCT could not {what} these edges with size {radius:g} mm "
                              "(too large for the geometry?).")
        result = Shape(maker.Shape())
        problems = self.check(result)
        if problems:
            raise KernelError(f"The {what} produced invalid geometry: " + "; ".join(problems))
        if self._count(result.native, ta.TopAbs_SOLID) != self._count(shape.native, ta.TopAbs_SOLID):
            raise KernelError(f"The {what} changed the number of solids; refusing the result.")
        return result, len(chosen)

    def _select_faces(self, shape: Shape, faces: dict):
        check_face_selector(faces)
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape.native, ta.TopAbs_FACE, found)
        chosen = []
        for i in range(1, found.Extent() + 1):
            face = TopoDS.Face_s(found.FindKey(i))
            surf = BRepAdaptor_Surface(face)
            stype = surf.GetType()
            kind, direction, radius = "other", (0.0, 0.0, 0.0), 0.0
            if stype == GeomAbs_Plane:
                d = surf.Plane().Axis().Direction()
                sign = -1.0 if face.Orientation() == ta.TopAbs_REVERSED else 1.0
                kind, direction = "plane", (sign * d.X(), sign * d.Y(), sign * d.Z())
            elif stype == GeomAbs_Cylinder:
                cyl = surf.Cylinder()
                d = cyl.Axis().Direction()
                kind, direction, radius = "cylinder", (d.X(), d.Y(), d.Z()), cyl.Radius()
            angle = 0.0
            if stype == GeomAbs_Cone:
                cone = surf.Cone()
                d = cone.Axis().Direction()
                kind, direction, angle = "cone", (d.X(), d.Y(), d.Z()), abs(math.degrees(cone.SemiAngle()))
            elif stype == GeomAbs_Torus:
                torus = surf.Torus()
                d = torus.Axis().Direction()
                kind, direction, radius = "torus", (d.X(), d.Y(), d.Z()), torus.MinorRadius()
            box = Bnd_Box()
            BRepBndLib.Add_s(face, box)
            box.SetGap(0.0)
            if face_matches(faces, kind, direction, radius, tuple(float(v) for v in box.Get()), angle):
                chosen.append((face, direction))
        if not chosen:
            raise KernelError("No faces match the face selection.")
        return chosen

    def live_faces(self, shape: Shape, faces: dict, rules: Sequence[str]) -> tuple[dict, int]:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_relations as rel
        rules = check_live_rules(rules)
        if not rules:
            check_face_selector(faces)
            return faces, 0
        topo = ff.Topology(shape.native)
        picked = {topo.face_id(face) for face, *_rest in self._select_faces(shape, faces)}
        if not picked:
            raise KernelError("No face matches the face rule.")
        added: set[int] = set()
        from forgecad.kernel.interface import _RELATION
        wanted = {_RELATION[r] for r in rules}
        for face_id in sorted(picked):
            for found in rel.find_related(topo, face_id):
                if found["id"] in wanted:
                    added.update(i for i in found["faces"] if i not in picked)
        if not added:
            return faces, 0
        extra = []
        for i in sorted(added):
            try:
                extra.append(self.selector_for(Shape(topo.face(i)))[1])
            except KernelError:
                continue
        if not extra:
            return faces, 0
        subs = list(faces["any"]) if "any" in faces else [faces]
        return {"any": subs + extra}, len(extra)

    def dimension_value(self, shape: Shape, kind: str, faces: Sequence[dict]) -> tuple[float, float]:
        from forgecad.kernel import occt_relations as rel
        if kind == "distance":
            if len(faces) != 2:
                raise KernelError("A distance needs two faces: the one that moves and the one it is measured from.")
            picked = []
            for rule in faces:
                found = self._select_faces(shape, rule)
                if not found:
                    raise KernelError("A face of the dimension is no longer on the body.")
                face = found[0][0]
                normal = rel.planar_normal(face)
                if normal is None:
                    raise KernelError("Distances are measured between flat faces.")
                point = BRepAdaptor_Surface(face).Plane().Location()
                picked.append((normal, point))
            (na, pa), (nb, pb) = picked
            if abs(abs(na.Dot(nb)) - 1.0) > 1e-9:
                raise KernelError("The two faces are not parallel.")
            signed = (pa.X() - pb.X()) * na.X() + (pa.Y() - pb.Y()) * na.Y() + (pa.Z() - pb.Z()) * na.Z()
            if abs(signed) < 1e-9:
                raise KernelError("The two faces lie in one plane.")
            return abs(signed), (1.0 if signed > 0 else -1.0)
        if kind == "angle":
            if len(faces) != 2:
                raise KernelError("An angle needs two flat faces: the one that turns and the one it is measured from.")
            normals = []
            for rule in faces:
                found = self._select_faces(shape, rule)
                if not found or rel.planar_normal(found[0][0]) is None:
                    raise KernelError("Angles are measured between flat faces.")
                normals.append(self._outward(shape, found[0][0]))
            cos = max(-1.0, min(1.0, sum(a * b for a, b in zip(*normals))))
            between = math.degrees(math.acos(cos))
            if between < 1e-6 or between > 180 - 1e-6:
                raise KernelError("The two faces are parallel: use a distance.")
            return 180.0 - between, 1.0
        if kind == "radius":
            if len(faces) != 1:
                raise KernelError("A radius needs one cylindrical face.")
            found = self._select_faces(shape, faces[0])
            if not found:
                raise KernelError("The face of the dimension is no longer on the body.")
            key = rel._cylinder_key(found[0][0])
            if key is None:
                raise KernelError("A radius is measured on a cylindrical face.")
            return key[0], (1.0 if key[3] else -1.0)
        raise KernelError(f"Unknown dimension kind '{kind}'.")

    def drive_dimension(self, shape: Shape, kind: str, faces: Sequence[dict], value: float,
                        rules: Sequence[str] = ()) -> tuple[Shape, float]:
        from forgecad.kernel import occt_relations as rel
        if not value > 0:
            raise KernelError("The dimension must be greater than zero.")
        if kind == "angle":
            return self._drive_angle(shape, faces, value, rules)
        before, gain = self.dimension_value(shape, kind, faces)
        move = (value - before) * gain
        if abs(move) < 1e-9:
            return shape, before
        face = self._select_faces(shape, faces[0])[0][0]
        moving, _added = self.live_faces(shape, faces[0], rules) if rules else (faces[0], 0)
        result, _n = self.push_pull(shape, moving, move)
        # find the moved face by geometry: the same kind of face, shifted along its
        # normal by `move` (flat) or grown by `move` (cylinder), and measure again
        if kind == "distance":
            n = rel.planar_normal(face)
            box = Bnd_Box()
            BRepBndLib.Add_s(face, box)
            lo, hi = box.CornerMin(), box.CornerMax()
            d = (n.X() * move, n.Y() * move, n.Z() * move)
            grow = abs(move) + 1e-4                 # neighbours may stretch the face sideways
            within = [lo.X() + d[0] - grow, lo.Y() + d[1] - grow, lo.Z() + d[2] - grow,
                      hi.X() + d[0] + grow, hi.Y() + d[1] + grow, hi.Z() + d[2] + grow]
            moved = {"select": "plane", "normal": [n.X(), n.Y(), n.Z()], "within": within}
            centre = BRepAdaptor_Surface(face).Plane().Location()
            target_point = (centre.X() + d[0], centre.Y() + d[1], centre.Z() + d[2])
            candidates = [f for f, *_r in self._select_faces(result, moved)
                          if abs(_plane_offset(f, n) - (n.X() * target_point[0] + n.Y() * target_point[1]
                                                        + n.Z() * target_point[2])) < 1e-7]
        else:
            key = rel._cylinder_key(face)
            radius = key[0] + (move if key[3] else -move)
            candidates = [f for f, *_r in self._select_faces(result, {"select": "cylinder", "radius": radius})
                          if rel._same_line(rel._cylinder_key(f)[1:3], key[1:3])]
        if not candidates:
            raise KernelError("After the change the moved face could not be found again; refusing it.")
        after, _g = self.dimension_value(result, kind, [self.selector_for(Shape(candidates[0]))[1]] + list(faces[1:]))
        if abs(after - value) > 1e-6 * max(1.0, value):
            raise KernelError(f"The dimension came out at {after:.6g} mm instead of {value:g} mm; refusing it.")
        return result, before

    def _outward(self, shape: Shape, face) -> tuple:
        """Unit normal of a flat face pointing out of the material (checked by probing)."""
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN
        from forgecad.kernel import occt_relations as rel
        n = rel.planar_normal(face)
        v = (n.X(), n.Y(), n.Z())
        c = _point_on_face(face)          # not the centre: a ring's centre is in its hole
        probe = gp_Pnt(c.X() + v[0] * 1e-3, c.Y() + v[1] * 1e-3, c.Z() + v[2] * 1e-3)
        if BRepClass3d_SolidClassifier(shape.native, probe, 1e-7).State() == TopAbs_IN:
            v = (-v[0], -v[1], -v[2])
        return v

    def _drive_angle(self, shape: Shape, faces: Sequence[dict], value: float, rules) -> tuple[Shape, float]:
        """Turn the first face (with its coplanar mates if the rule is on) about the line
        where it meets the second, until the angle inside the material reads `value`."""
        if not 0 < value < 180:
            raise KernelError("An angle between faces is more than 0 and less than 180 degrees.")
        before, _g = self.dimension_value(shape, "angle", faces)
        delta = value - before
        if abs(delta) < 1e-9:
            return shape, before
        face_a = self._select_faces(shape, faces[0])[0][0]
        face_b = self._select_faces(shape, faces[1])[0][0]
        na, nb = self._outward(shape, face_a), self._outward(shape, face_b)
        axis = (na[1] * nb[2] - na[2] * nb[1], na[2] * nb[0] - na[0] * nb[2], na[0] * nb[1] - na[1] * nb[0])
        length = math.sqrt(sum(v * v for v in axis))
        axis = tuple(v / length for v in axis)
        which = [i for i in range(3) if abs(abs(axis[i]) - 1.0) < 1e-9]
        if not which:
            raise KernelError("Angle dimensions turn a face about an X, Y or Z line for now; "
                              "these faces meet along a slanted line.")
        # the hinge: where the two planes meet (a point on that line)
        pa = BRepAdaptor_Surface(face_a).Plane().Location()
        pb = BRepAdaptor_Surface(face_b).Plane().Location()
        da = sum(n * p for n, p in zip(na, (pa.X(), pa.Y(), pa.Z())))
        db = sum(n * p for n, p in zip(nb, (pb.X(), pb.Y(), pb.Z())))
        # point = (da (nb x u) + db (u x na)) / |u|^2 with u = na x nb (unnormalised)
        u = tuple(v * length for v in axis)
        nbxu = (nb[1] * u[2] - nb[2] * u[1], nb[2] * u[0] - nb[0] * u[2], nb[0] * u[1] - nb[1] * u[0])
        uxna = (u[1] * na[2] - u[2] * na[1], u[2] * na[0] - u[0] * na[2], u[0] * na[1] - u[1] * na[0])
        hinge = tuple((da * a + db * b) / (length * length) for a, b in zip(nbxu, uxna))
        moving, _added = self.live_faces(shape, faces[0], [r for r in rules if r == "coplanar"]) if rules \
            else (faces[0], 0)
        key = ("rx", "ry", "rz")[which[0]]
        last_error = None
        for sign in (1.0, -1.0):
            turn = sign * delta * (1.0 if axis[which[0]] > 0 else -1.0)
            for method in ("replace", "stretch"):
                try:
                    if method == "replace":
                        result = self._tilt_by_replacing(shape, face_a, na, hinge, which[0], turn)
                    else:
                        result = self.stretch(shape, moving, {key: turn, "pivot": hinge})
                except KernelError as exc:
                    last_error = exc
                    continue
                got = self._angle_after(result, face_b, na, turn, which[0], faces[1])
                if got is not None and abs(got - value) < 1e-6:
                    return result, before
        raise KernelError(f"The face could not be turned to {value:g} degrees"
                          + (f" ({last_error})." if last_error else "."))

    def _tilt_by_replacing(self, shape: Shape, face, na, hinge, axis_index: int, turn: float) -> Shape:
        """A flat face turned about a hinge line, its flat neighbours re-meeting it: the
        face is removed (the neighbours extend and close the corner), then the corner is
        cut back along the turned plane, within the reach of the face's neighbours."""
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeHalfSpace
        a = math.radians(turn)
        c, s_ = math.cos(a), math.sin(a)
        i, j = {0: (1, 2), 1: (2, 0), 2: (0, 1)}[axis_index]
        n = list(na)
        n[i], n[j] = c * na[i] - s_ * na[j], s_ * na[i] + c * na[j]
        algo = BRepAlgoAPI_Defeaturing()
        algo.SetShape(shape.native)
        algo.AddFaceToRemove(face)
        algo.SetRunParallel(False)
        algo.Build()
        if not algo.IsDone():
            raise KernelError("The face could not be taken out to turn it.")
        filled = algo.Shape()
        if not BRepCheck_Analyzer(filled).IsValid():
            raise KernelError("Taking the face out left invalid geometry.")
        # the cut reaches only as far as the face and its neighbours did
        box = Bnd_Box()
        neighbours = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape.native, ta.TopAbs_EDGE, ta.TopAbs_FACE, neighbours)
        explorer = TopExp_Explorer(face, ta.TopAbs_EDGE)
        while explorer.More():
            for other in neighbours.FindFromKey(explorer.Current()):
                BRepBndLib.Add_s(other, box)
            explorer.Next()
        BRepBndLib.Add_s(face, box)
        x0, y0, z0, x1, y1, z1 = box.Get()
        pad = 1e-3
        reach = BRepPrimAPI_MakeBox(gp_Pnt(x0 - pad, y0 - pad, z0 - pad), gp_Pnt(x1 + pad, y1 + pad, z1 + pad)).Shape()
        pln = gp_Pln(_pnt(hinge), _dir(n))
        plane_face = BRepBuilderAPI_MakeFace(pln, -1e5, 1e5, -1e5, 1e5).Face()
        outside = gp_Pnt(hinge[0] + n[0], hinge[1] + n[1], hinge[2] + n[2])
        half = BRepPrimAPI_MakeHalfSpace(plane_face, outside).Solid()
        tool = BRepAlgoAPI_Common(reach, half).Shape()
        result = BRepAlgoAPI_Cut(filled, tool).Shape()
        unify = ShapeUpgrade_UnifySameDomain(result, True, True, True)
        unify.Build()
        result = Shape(unify.Shape())
        if self.check(result):
            raise KernelError("Turning the face gave invalid geometry.")
        return result

    def _angle_after(self, result: Shape, face_b, na, turn: float, axis_index: int, rule_b) -> float | None:
        """The angle after turning: the turned face is found by its new normal."""
        a = math.radians(turn)
        c, s = math.cos(a), math.sin(a)
        i, j = {0: (1, 2), 1: (2, 0), 2: (0, 1)}[axis_index]
        n = list(na)
        n[i], n[j] = c * na[i] - s * na[j], s * na[i] + c * na[j]
        candidates = [f for f, *_r in self._select_faces(result, {"select": "plane", "normal": n})]
        nb = None
        found_b = self._select_faces(result, rule_b)
        if not candidates or not found_b:
            return None
        nb = self._outward(result, found_b[0][0])
        na2 = self._outward(result, candidates[0])
        cos = max(-1.0, min(1.0, sum(x * y for x, y in zip(na2, nb))))
        return 180.0 - math.degrees(math.acos(cos))

    def relate_faces(self, shape: Shape, kind: str, face: dict, to: dict, value: float = 0.0) -> Shape:
        from forgecad.kernel import occt_relations as rel
        if kind == "offset":
            if not value > 0:
                raise KernelError("An offset relationship needs a distance greater than zero (use coplanar for 0).")
            return self.drive_dimension(shape, "distance", [face, to], value)[0]
        if kind == "coplanar":
            fa, fb = self._select_faces(shape, face), self._select_faces(shape, to)
            if len(fa) != 1 or len(fb) != 1:
                raise KernelError("Coplanar relates one flat face to one other flat face.")
            if rel.planar_normal(fa[0][0]) is None or rel.planar_normal(fb[0][0]) is None:
                raise KernelError("Coplanar works on flat faces.")
            na, nb = self._outward(shape, fa[0][0]), self._outward(shape, fb[0][0])
            if sum(x * y for x, y in zip(na, nb)) < 1 - 1e-9:
                raise KernelError("Coplanar faces must be parallel and face the same way.")
            pa = BRepAdaptor_Surface(fa[0][0]).Plane().Location()
            pb = BRepAdaptor_Surface(fb[0][0]).Plane().Location()
            move = sum(n * (b - a) for n, a, b in zip(na, (pa.X(), pa.Y(), pa.Z()), (pb.X(), pb.Y(), pb.Z())))
            if abs(move) < 1e-9:
                return shape
            result, _n = self.push_pull(shape, face, move)
            target = sum(n * b for n, b in zip(na, (pb.X(), pb.Y(), pb.Z())))
            planes = [f for f, *_r in self._select_faces(result, {"select": "plane", "normal": list(na)})
                      if abs(_plane_offset(f, gp_Dir(*na)) - target) < 1e-7]
            if not planes:
                raise KernelError("The face could not be brought into the other face's plane; refusing it.")
            return result
        if kind == "coaxial":
            return self._move_hole_onto(shape, face, to)
        raise KernelError(f"Unknown relationship '{kind}' (coplanar, offset or coaxial).")

    def _move_hole_onto(self, shape: Shape, face: dict, to: dict) -> Shape:
        """Fill the hole exactly, then cut it again moved onto the other face's axis."""
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_pliable as pl
        from forgecad.kernel import occt_relations as rel
        chosen, other = self._select_faces(shape, face), self._select_faces(shape, to)
        if len(chosen) != 1 or len(other) != 1:
            raise KernelError("Coaxial relates one hole wall to one other round face.")
        key_a, key_b = rel._cylinder_key(chosen[0][0]), rel._cylinder_key(other[0][0])
        if key_a is None or key_b is None:
            raise KernelError("Coaxial works on round faces (holes, bosses, rounded ends).")
        (pa, da), (pb, db) = key_a[1:3], key_b[1:3]
        pa, da, pb, db = (np_tuple(v) for v in (pa, da, pb, db))
        if abs(abs(sum(x * y for x, y in zip(da, db))) - 1.0) > 1e-9:
            raise KernelError("The two round faces' axes are not parallel.")
        diff = tuple(b - a for a, b in zip(pa, pb))
        along = sum(x * y for x, y in zip(diff, da))
        shift = tuple(x - along * d for x, d in zip(diff, da))       # move across the axis only
        if math.sqrt(sum(c * c for c in shift)) < 1e-9:
            return shape
        topology = ff.Topology(shape.native)
        found = ff.require_feature(topology, face_id=topology.face_id(chosen[0][0]))
        if found.is_boss:
            raise KernelError("Coaxial moves holes for now; that face belongs to a boss.")
        filler, cut = ff.rebuild_cutters(shape.native, found.info)
        before, fill_volume = pl.volume_of(shape.native), pl.volume_of(filler)
        filled = self.boolean("union", shape, [Shape(filler)])
        if abs(pl.volume_of(filled.native) - before - fill_volume) > 1e-6 * max(1.0, before):
            raise KernelError("This hole does not match its own description closely enough to move it.")
        trsf = gp_Trsf()
        trsf.SetTranslation(gp_Vec(*shift))
        moved_cut = BRepBuilderAPI_Transform(cut, trsf, True).Shape()
        result = self.boolean("subtract", filled, [Shape(moved_cut)])
        holes = [f for f, *_r in self._select_faces(result, {"select": "cylinder", "radius": key_a[0]})
                 if rel._same_line(rel._cylinder_key(f)[1:3], key_b[1:3])]
        if not holes:
            raise KernelError("The hole did not land on the other face's axis; refusing it.")
        return result

    def mate_geometry(self, shape: Shape, faces: dict) -> dict:
        from forgecad.kernel import occt_relations as rel
        if faces.get("entity") == "edge":
            rule = {k: v for k, v in faces.items() if k not in ("entity", "curve")}
            edges = [e for e in self._select_edges(shape, rule)
                     if faces.get("curve") in (None, self._edge_desc(e)["kind"])]
            if len(edges) != 1:
                raise KernelError(f"A mate holds one edge (the rule matches {len(edges)}).")
            d = self._edge_desc(edges[0])
            if d["kind"] == "line":
                return {"kind": "line", "point": d["point"], "dir": d["dir"], "end": d["end"]}
            return {"kind": "axis", "point": d["centre"], "dir": d["normal"], "radius": d["radius"],
                    "centre": d["centre"]}
        chosen = self._select_faces(shape, faces)
        if len(chosen) != 1:
            raise KernelError(f"A mate holds one face (the rule matches {len(chosen)}).")
        face = chosen[0][0]
        if rel.planar_normal(face) is not None:
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            c = props.CentreOfMass()
            return {"kind": "plane", "point": (c.X(), c.Y(), c.Z()), "normal": self._outward(shape, face)}
        key = rel._cylinder_key(face)
        if key is not None:
            p, d = np_tuple(key[1]), np_tuple(key[2])
            return {"kind": "axis", "point": p, "dir": d, "radius": key[0]}
        raise KernelError("Mates hold flat faces and round faces (holes, pins, bosses).")

    def true_geometry(self, shape: Shape, tolerance: float = 1e-3) -> tuple[Shape, dict]:
        from forgecad.kernel import occt_analytic
        result, report = occt_analytic.convert(shape.native, tolerance)
        if result is None:
            return shape, report
        out = Shape(result)
        if self.check(out):
            return shape, {**report, "reason": "the converted shape failed the kernel's own check"}
        return out, report

    def edge_geometry(self, sub: Shape) -> dict:
        if sub.native.ShapeType() != ta.TopAbs_EDGE:
            raise KernelError("That is not an edge.")
        return self._edge_desc(TopoDS.Edge_s(sub.native))

    def _edge_desc(self, edge) -> dict:
        curve = BRepAdaptor_Curve(edge)
        kind = curve.GetType()
        if kind == GeomAbs_Line:
            a, b = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
            d = curve.Line().Direction()
            return {"kind": "line", "point": (a.X(), a.Y(), a.Z()), "end": (b.X(), b.Y(), b.Z()),
                    "dir": (d.X(), d.Y(), d.Z())}
        if kind == GeomAbs_Circle:
            c = curve.Circle()
            p, n = c.Location(), c.Axis().Direction()
            return {"kind": "circle", "centre": (p.X(), p.Y(), p.Z()), "normal": (n.X(), n.Y(), n.Z()),
                    "radius": c.Radius()}
        raise KernelError("Mates hold straight and circular edges.")

    def common_volume(self, a: Shape, b: Shape) -> float:
        op = BRepAlgoAPI_Common(a.native, b.native)
        if not op.IsDone():
            raise KernelError("OCCT could not check the two parts against each other.")
        return max(0.0, self._volume(op.Shape()))

    def count_faces(self, shape: Shape, faces: dict) -> int:
        check_face_selector(faces)
        try:
            return len(self._select_faces(shape, faces))
        except KernelError:              # the selection reports "nothing matches" by raising
            return 0

    def _describe_face(self, shape: Shape, face) -> dict | None:
        from forgecad.kernel import occt_relations as rel
        surf = BRepAdaptor_Surface(face)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        c = props.CentreOfMass()
        hint = {"centre": [c.X(), c.Y(), c.Z()], "area": props.Mass()}
        kind = surf.GetType()
        if kind == GeomAbs_Plane:
            hint.update(kind="plane", normal=list(self._outward(shape, face)))
        elif kind == GeomAbs_Cylinder:
            key = rel._cylinder_key(face)
            d = surf.Cylinder().Axis().Direction()
            hint.update(kind="cylinder", radius=key[0], axis=[d.X(), d.Y(), d.Z()], hole=not key[3])
        else:
            return None
        return hint

    def face_hint(self, shape: Shape, faces: dict) -> dict | None:
        try:
            found = self._select_faces(shape, faces)
        except KernelError:
            return None
        return self._describe_face(shape, found[0][0]) if found else None

    def refind_face(self, shape: Shape, hint: dict) -> dict:
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape.native, ta.TopAbs_FACE, found)
        best, best_score = None, None
        for i in range(1, found.Extent() + 1):
            face = TopoDS.Face_s(found.FindKey(i))
            desc = self._describe_face(shape, face)
            if desc is None or desc["kind"] != hint.get("kind"):
                continue
            if desc["kind"] == "plane":
                if sum(a * b for a, b in zip(desc["normal"], hint["normal"])) < 1 - 1e-9:
                    continue                          # it must still face the same way
            else:
                if desc["hole"] != hint["hole"] or abs(abs(sum(a * b for a, b in zip(desc["axis"], hint["axis"]))) - 1) > 1e-9:
                    continue
            # nearest centre; a radius change counts as distance too
            score = math.dist(desc["centre"], hint["centre"])
            if desc["kind"] == "cylinder":
                score += abs(desc["radius"] - hint["radius"])
            if best_score is None or score < best_score - 1e-9:
                best, best_score = face, score
            elif best_score is not None and abs(score - best_score) <= 1e-9:
                best = None if best is not None and not best.IsSame(face) else best   # a tie: not sure which
        if best is None:
            raise KernelError("The face this edit was made on is gone, and no face like it was found.")
        return self.selector_for(Shape(best))[1]

    def equal_holes(self, shape: Shape, face: dict) -> list[dict]:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_relations as rel
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError("Pick exactly one wall of the hole.")
        topo = ff.Topology(shape.native)
        face_id = topo.face_id(chosen[0][0])
        key = rel._cylinder_key(topo.face(face_id))
        if key is None or key[3]:                 # key[3]: a boss, not a hole
            raise KernelError("Pick the round wall of a hole.")
        rules, axes = [face], [key[1:3]]
        for found in rel.find_related(topo, face_id):
            if found["id"] != "equal_radius":
                continue
            for i in found["faces"]:
                other = rel._cylinder_key(topo.face(i))
                if any(rel._same_line(other[1:3], a) for a in axes):
                    continue                      # another face of a hole already listed
                axes.append(other[1:3])
                rules.append(self.selector_for(Shape(topo.face(i)))[1])
        return rules

    def holes(self, shape: Shape) -> list[dict]:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_relations as rel
        topo = ff.Topology(shape.native)
        out, seen = [], []
        for face_id in range(topo.face_count):
            key = rel._cylinder_key(topo.face(face_id))
            # (the face orientation flag is not a reliable hole/boss test on cut tool walls:
            # the hole finder decides)
            if key is None or any(rel._same_line(key[1:3], s) for s in seen):
                continue
            try:
                found = ff.find_feature(topo, face_id=face_id)
            except Exception:                      # unusual geometry: not a hole we can vouch for
                found = None
            if found is None or found.is_boss or found.info is None:
                continue
            seen.append(key[1:3])
            i = found.info
            main = next((f for f in found.faces
                         if (k := rel._cylinder_key(topo.face(f))) is not None and abs(2 * k[0] - i.diameter) < 1e-6),
                        face_id)
            out.append({"diameter": i.diameter, "entry": (i.entry.X(), i.entry.Y(), i.entry.Z()),
                        "direction": (i.direction.X(), i.direction.Y(), i.direction.Z()), "depth": i.depth,
                        "through": i.through, "kind": i.kind, "stages": [dict(s) for s in i.stages],
                        "face": self.selector_for(Shape(topo.face(main)))[1]})
        return out

    def edit_hole_pattern(self, shape: Shape, face: dict, changes: dict) -> tuple[Shape, dict]:
        from forgecad.core import hole_patterns as hp
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_pliable as pl
        from forgecad.kernel import occt_relations as rel
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one wall of a hole in the pattern (the rule matches {len(chosen)} faces).")
        key = rel._cylinder_key(chosen[0][0])
        if key is None:
            raise KernelError("Pick the round wall of a hole.")
        holes = self.holes(shape)
        topo = ff.Topology(shape.native)
        mine = next((n for n, h in enumerate(holes)
                     if rel._same_line(key[1:3], (h["entry"], h["direction"]))), None)
        if mine is None:
            raise KernelError("That hole is not one ForgeCAD can rebuild.")
        pattern = next(p for p in hp.find_patterns(holes) if mine in p["holes"])
        moving = {k: v for k, v in changes.items() if k in ("radius", "rotate", "spacing", "spacing2")}
        try:
            moves = hp.moved_positions(holes, pattern, moving) if moving else {i: (0.0, 0.0, 0.0) for i in pattern["holes"]}
        except ValueError as exc:
            raise KernelError(str(exc)) from None
        diameter = changes.get("diameter")
        if diameter is not None and diameter <= 0:
            raise KernelError("The hole diameter must be more than zero.")
        fillers, cuts = [], []
        for i in pattern["holes"]:
            wall = self._select_faces(shape, holes[i]["face"])
            found = ff.require_feature(topo, face_id=topo.face_id(wall[0][0]))
            info = found.info
            kw = check_hole_changes(info.diameter, info.depth, info.through, info.pass_length,
                                    {"diameter": diameter} if diameter is not None else {})
            filler, cut = ff.rebuild_cutters(shape.native, info, **kw)
            trsf = gp_Trsf()
            trsf.SetTranslation(gp_Vec(*moves[i]))
            fillers.append(Shape(filler))
            cuts.append(Shape(BRepBuilderAPI_Transform(cut, trsf, True).Shape()))
        before = pl.volume_of(shape.native)
        filled = self.boolean("union", shape, fillers)
        if abs(pl.volume_of(filled.native) - before - sum(pl.volume_of(f.native) for f in fillers)) > 1e-6 * max(1.0, before):
            raise KernelError("These holes do not match their own description closely enough to rebuild; "
                              "refusing to change them.")
        result = self.boolean("subtract", filled, cuts)
        # check: the same number of holes, now in the pattern asked for
        after = self.holes(result)
        want_d = diameter if diameter is not None else pattern["diameter"]
        moved_entries = [tuple(a + b for a, b in zip(holes[i]["entry"], moves[i])) for i in pattern["holes"]]
        got = []
        for e in moved_entries:
            hit = [n for n, h in enumerate(after) if abs(h["diameter"] - want_d) < 1e-6 and
                   rel._same_line((e, holes[pattern["holes"][0]]["direction"]), (h["entry"], h["direction"]))]
            if not hit:
                raise KernelError("A hole did not come out where the pattern puts it; refusing the change.")
            got.append(hit[0])
        new = next((p for p in hp.find_patterns(after) if set(got) <= set(p["holes"])), None)
        if new is None:
            raise KernelError("The holes no longer form one pattern after the change; refusing it.")
        if "radius" in changes and abs(new.get("radius", -1.0) - changes["radius"]) > 1e-4:
            raise KernelError(f"The bolt circle came out {2 * new.get('radius', 0):.4g} mm, not "
                              f"{2 * changes['radius']:.4g}; refusing it.")
        if pattern["pattern"] in ("row", "grid") and moving:
            want = sorted([changes.get("spacing", pattern["spacing"])] +
                          ([changes.get("spacing2", pattern["spacing2"])] if pattern["pattern"] == "grid" else []))
            got_s = sorted([new.get("spacing", 0.0)] + ([new.get("spacing2", 0.0)] if new["pattern"] == "grid" else []))
            if new["pattern"] != pattern["pattern"] or any(abs(a - b) > 1e-4 for a, b in zip(want, got_s)):
                raise KernelError("The holes did not come out at the spacing asked for; refusing the change.")
        return result, new

    def push_pull(self, shape: Shape, faces: dict, distance: float) -> tuple[Shape, int]:
        if not distance or not math.isfinite(distance):
            raise KernelError("The push/pull distance must be a non-zero number.")
        from forgecad.kernel import occt_pliable as pl
        chosen = self._select_faces(shape, faces)
        tools = []
        for face, n in chosen:
            if pl.is_flat(face):
                vec = gp_Vec(n[0] * distance, n[1] * distance, n[2] * distance)
                prism = BRepPrimAPI_MakePrism(face, vec)
                prism.Build()
                if not prism.IsDone():
                    raise KernelError("OCCT could not extrude a selected face.")
                tools.append(Shape(prism.Shape()))
                continue
            # Curved face (cylinder, cone, sphere...): a slab along the surface normal (ported from Pliable).
            slab = pl.curved_slab(face, distance)
            lo, hi = pl.expected_slab_volume(face, distance)
            if self.check(Shape(slab)) or not lo <= pl.volume_of(slab) <= hi:
                raise KernelError("Pushing or pulling this curved face by that distance does not give a clean "
                                  "offset (too far for its curvature?); refusing it.")
            tools.append(Shape(slab))
        op = "union" if distance > 0 else "subtract"
        return self.boolean(op, shape, tools), len(chosen)

    def push_pull_up_to(self, shape: Shape, faces: dict, target: dict) -> tuple[Shape, int]:
        from forgecad.kernel import occt_pliable as pl
        chosen = self._select_faces(shape, faces)
        targets = self._select_faces(shape, target)
        if len(targets) != 1:
            raise KernelError(f"The target rule matches {len(targets)} faces; it must pick exactly one.")
        goal = targets[0][0]
        if any(f.IsSame(goal) for f, _n in chosen):
            raise KernelError("The target is one of the faces being moved; pick another face.")
        if not all(pl.is_flat(f) for f, _n in chosen):
            raise KernelError("Push/pull up to a face moves flat faces only.")
        flat = pl.is_flat(goal)
        roles, tools = set(), []
        for face, n in chosen:
            if flat:
                role, solid, lo, hi = pl.to_flat_target(face, n, goal)
            else:
                role, solid, lo, hi = pl.to_curved_target(shape.native, face, n, goal)
            vol = pl.volume_of(solid)
            tol = 1e-6 * max(1.0, hi)
            if self.check(Shape(solid)) or not lo - tol <= vol <= hi + tol:
                raise KernelError("The push/pull to the target face came out wrong; refusing it.")
            roles.add(role)
            tools.append(Shape(solid))
        if len(roles) > 1:
            raise KernelError("Some faces would grow and others shrink to reach the target; move them separately.")
        op = "union" if roles == {"add"} else "subtract"
        return self.boolean(op, shape, tools), len(chosen)

    def remove_faces(self, shape: Shape, faces: dict) -> tuple[Shape, int]:
        chosen = self._select_faces(shape, faces)
        algo = BRepAlgoAPI_Defeaturing()
        algo.SetShape(shape.native)
        for face, _n in chosen:
            algo.AddFaceToRemove(face)
        algo.SetRunParallel(False)
        algo.Build()
        if not algo.IsDone():
            raise KernelError("These faces could not be removed (the surrounding faces cannot close "
                              "the gap). Try a smaller selection.")
        result = Shape(algo.Shape())
        problems = self.check(result)
        if problems:
            raise KernelError("Removing the faces produced invalid geometry: " + "; ".join(problems))
        if self._count(result.native, ta.TopAbs_SOLID) != self._count(shape.native, ta.TopAbs_SOLID):
            raise KernelError("Removing the faces changed the number of solids; refusing the result.")
        return result, len(chosen)

    def shell(self, shape: Shape, faces: dict, thickness: float) -> tuple[Shape, int]:
        if not thickness > 0:
            raise KernelError("The wall thickness must be greater than zero.")
        chosen = self._select_faces(shape, faces)
        removed = TopTools_ListOfShape()
        for face, _n in chosen:
            removed.Append(face)
        maker = BRepOffsetAPI_MakeThickSolid()
        try:
            maker.MakeThickSolidByJoin(shape.native, removed, -float(thickness), 1e-3)
            maker.Build()
        except Exception as exc:
            raise KernelError(f"OCCT could not shell the body with {thickness:g} mm walls ({exc}).") from None
        if not maker.IsDone():
            raise KernelError(f"OCCT could not shell the body with {thickness:g} mm walls "
                              "(too thick for the geometry?).")
        result = Shape(maker.Shape())
        problems = self.check(result)
        if problems:
            raise KernelError("The shell produced invalid geometry: " + "; ".join(problems))
        before, after = self._volume(shape.native), self._volume(result.native)
        if not 0 < after < before:
            raise KernelError("The shell result has an impossible volume; refusing it.")
        return result, len(chosen)

    def loft(self, sections, ruled: bool) -> Shape:
        if len(sections) < 2:
            raise KernelError("A loft needs at least two profiles.")
        maker = BRepOffsetAPI_ThruSections(True, bool(ruled), 1e-6)
        for plane, loop in sections:
            maker.AddWire(self._wire(plane, loop, reverse=False))
        try:
            maker.Build()
        except Exception as exc:
            raise KernelError(f"OCCT could not loft these profiles ({exc}).") from None
        if not maker.IsDone():
            raise KernelError("OCCT could not loft these profiles.")
        result = Shape(maker.Shape())
        problems = self.check(result)
        if problems:
            raise KernelError("The loft produced invalid geometry: " + "; ".join(problems))
        return result

    def subshapes(self, shape: Shape, kind: str) -> list[Shape]:
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape.native, ta.TopAbs_FACE if kind == "face" else ta.TopAbs_EDGE, found)
        return [Shape(found.FindKey(i)) for i in range(1, found.Extent() + 1)]

    def measure_report(self, items: Sequence[Shape], body: Shape | None = None) -> dict:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_measure as mm
        topology = ff.Topology(body.native) if body is not None else None
        return mm.report([i.native for i in items], topology)

    def body_report(self, shape: Shape, density: float | None = None) -> dict:
        from forgecad.kernel import occt_measure as mm
        return mm.body_report(shape.native, density)

    def helical_sweep(self, plane: Plane, regions: Sequence[Region], axis_point: tuple, axis_dir: tuple,
                      pitch: float, turns: float, left: bool = False, taper: float = 0.0) -> Shape:
        from forgecad.kernel import occt_threads as th
        if not (math.isfinite(taper) and -60.0 <= taper <= 60.0):
            raise KernelError("The taper is an angle between -60 and 60 degrees.")
        if not regions:
            raise KernelError("Nothing to sweep: the profile has no closed regions.")
        if not (math.isfinite(pitch) and pitch > 0 and math.isfinite(turns) and 0 < turns <= 500):
            raise KernelError("The pitch must be above 0 and the turns between 0 and 500.")
        if math.hypot(*axis_dir) < 1e-9:
            raise KernelError("The axis needs a direction.")
        axis = gp_Ax1(gp_Pnt(*axis_point), gp_Dir(*axis_dir))
        n = plane.normal
        d = [c / math.hypot(*axis_dir) for c in axis_dir]
        if abs(sum(a * b for a, b in zip(n, d))) > 1e-9:
            raise KernelError("The sketch plane must contain the axis direction (e.g. an XZ sketch for a Z axis).")
        result, expected = None, 0.0
        for region in regions:
            face = self._face(plane, region)
            if abs(taper) > 1e-9:
                # Pappus with the centroid's mean radius over the turns (exact for a linear change)
                _c, _f, _d, radial = th.frame(face, axis)
                r0 = radial.Magnitude()
                mean = r0 + 0.5 * pitch * turns * math.tan(math.radians(taper))
                expected += th.pappus_volume(face, axis, turns) * mean / r0
                pieces = th.tapered_coil(face, axis, pitch, turns, taper, left)
            else:
                expected += th.pappus_volume(face, axis, turns)
                pieces = th.coil(face, axis, pitch, turns, left)
            for piece in pieces:
                result = piece if result is None else th.apply(result, piece, True)
        shape = Shape(result)
        problems = self.check(shape)
        if problems:
            raise KernelError("The coil is not a valid solid: " + "; ".join(problems[:3]))
        got = self.signature(shape).volume
        tol = 2e-2 if abs(taper) > 1e-9 else 1e-4        # a swept profile on a cone tilts slightly
        if abs(got - expected) > tol * max(1.0, expected):
            raise KernelError(f"The coil's volume ({got:.4f} mm^3) differs from the exact value ({expected:.4f}); "
                              "the turns probably overlap - use a larger pitch.")
        return shape

    def thread_hole(self, shape: Shape, face: dict, pitch: float, depth: float = 0.0, length: float = 0.0,
                    left: bool = False) -> Shape:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_threads as th
        if not (math.isfinite(pitch) and pitch > 0):
            raise KernelError("The thread pitch must be greater than zero.")
        if depth < 0 or length < 0:
            raise KernelError("Depth and length cannot be negative.")
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one face of the hole (the rule matches {len(chosen)} faces).")
        topology = ff.Topology(shape.native)
        found = ff.require_feature(topology, face_id=topology.face_id(chosen[0][0]), reach=False)
        if found.is_boss:
            raise KernelError("That is a boss, not a hole.")
        info = found.info
        wall = None
        for i in info.faces:
            f = topology.face(i)
            surf = BRepAdaptor_Surface(f)
            if surf.GetType() == GeomAbs_Cylinder and abs(surf.Cylinder().Radius() - info.diameter / 2) < 1e-6:
                u0, u1, _v0, _v1 = BRepTools.UVBounds_s(f)
                if u1 - u0 >= th.FULL_TURN:
                    wall = f
                    break
        if wall is None:
            raise KernelError("This hole's bore is not one whole round wall, so it cannot be threaded.")
        axis_dir = BRepAdaptor_Surface(wall).Cylinder().Axis().Direction()
        if info.through:
            open_low = open_high = True
        else:
            open_low = info.direction.Dot(axis_dir) > 0
            open_high = not open_low
        pieces = th.thread_groove(wall, pitch, depth if depth > 1e-9 else th.DEPTH_RATIO * pitch, length, left,
                                  open_low, open_high)
        before = self.signature(shape).volume
        result = shape.native
        for piece in pieces:
            result = th.apply(result, piece, False)
        out = Shape(result)
        problems = self.check(out)
        if problems:
            raise KernelError("The threaded solid is not valid: " + "; ".join(problems[:3]))
        removed = before - self.signature(out).volume
        if not 0 < removed <= sum(abs(th._volume(p)) for p in pieces) + 1e-6:
            raise KernelError("The thread did not cut the hole as expected; check the pitch and length.")
        return out

    def thread_shaft(self, shape: Shape, face: dict, pitch: float, depth: float = 0.0, length: float = 0.0,
                     left: bool = False) -> Shape:
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_OUT
        from forgecad.core.threads import EXTERNAL_DEPTH
        from forgecad.kernel import occt_threads as th
        if not (math.isfinite(pitch) and pitch > 0):
            raise KernelError("The thread pitch must be greater than zero.")
        if depth < 0 or length < 0:
            raise KernelError("Depth and length cannot be negative.")
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one round face of the shaft (the rule matches {len(chosen)} faces).")
        wall = chosen[0][0]
        surf = BRepAdaptor_Surface(wall)
        if surf.GetType() != GeomAbs_Cylinder:
            raise KernelError("Pick the round outside face of a shaft.")
        cyl = surf.Cylinder()
        r, axis = cyl.Radius(), cyl.Axis()
        u0, u1, v0, v1 = BRepTools.UVBounds_s(wall)
        if u1 - u0 < th.FULL_TURN:
            raise KernelError("Pick the whole round face of the shaft (this face is only part of it).")
        d = axis.Direction()
        base = axis.Location()

        def outside(v: float) -> bool:      # is the solid open beyond this end of the face?
            p = base.Translated(gp_Vec(d).Multiplied(v)).Translated(
                gp_Vec(d.Crossed(gp_Dir(1, 0, 0)) if abs(d.X()) < 0.9 else d.Crossed(gp_Dir(0, 1, 0))).Multiplied(0.99 * r))
            c = BRepClass3d_SolidClassifier(shape.native, p, 1e-7)
            return c.State() == TopAbs_OUT
        span = v1 - v0
        # probe just past each end, near the wall: a chamfered tip still counts as a free end
        step = min(0.05 * r, 0.25 * span)
        open_low, open_high = outside(v0 - step), outside(v1 + step)
        if not (open_low or open_high):
            raise KernelError("That round face has no free end: an external thread starts at the end of a shaft.")
        # inside? a hole wall faces in: refuse (Thread Hole is for holes)
        probe = base.Translated(gp_Vec(d).Multiplied((v0 + v1) / 2))
        if BRepClass3d_SolidClassifier(shape.native, probe, 1e-7).State() == TopAbs_OUT:
            raise KernelError("That is a hole wall: use Thread Hole for internal threads.")
        pieces = th.thread_groove(wall, pitch, depth if depth > 1e-9 else EXTERNAL_DEPTH * pitch, length, left,
                                  open_low and not open_high or open_low, open_high, external=True,
                                  from_high=open_high and not open_low)
        before = self.signature(shape).volume
        result = shape.native
        for piece in pieces:
            result = th.apply(result, piece, False)
        out = Shape(result)
        problems = self.check(out)
        if problems:
            raise KernelError("The threaded solid is not valid: " + "; ".join(problems[:3]))
        removed = before - self.signature(out).volume
        if not 0 < removed <= sum(abs(th._volume(p)) for p in pieces) + 1e-6:
            raise KernelError("The thread did not cut the shaft as expected; check the pitch and length.")
        return out

    def _rules_for(self, topology, ids) -> dict:
        rules = [self.selector_for(Shape(topology.face(i)))[1] for i in ids]
        return rules[0] if len(rules) == 1 else {"any": rules}

    def related_faces(self, shape: Shape, face: dict) -> list[dict]:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_relations as rel
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one face (the rule matches {len(chosen)} faces).")
        topology = ff.Topology(shape.native)
        picked = topology.face_id(chosen[0][0])
        out = []
        for rule in rel.find_related(topology, picked):
            out.append({"id": rule["id"], "label": rule["label"], "count": len(rule["faces"]),
                        "faces": self._rules_for(topology, [picked, *rule["faces"]])})
        return out

    def symmetric_faces(self, shape: Shape, face: dict) -> dict:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_relations as rel
        chosen = [f for f, _n in self._select_faces(shape, face)]
        topology = ff.Topology(shape.native)
        faces = rel.symmetric_faces(topology, chosen, [])
        return self._rules_for(topology, [topology.face_id(f) for f in faces])

    def edit_cut(self, shape: Shape, face: dict, changes: dict) -> Shape:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_pliable as pl
        from forgecad.kernel import occt_voids as vv
        unknown = set(changes) - {"dx", "dy", "dz", "grow", "grow_length", "grow_width", "depth"}
        if unknown:
            raise KernelError(f"Unknown cut change(s): {', '.join(sorted(unknown))}.")
        values = {k: float(changes.get(k, 0.0)) for k in ("dx", "dy", "dz", "grow", "grow_length", "grow_width", "depth")}
        if not all(math.isfinite(v) for v in values.values()) or values["depth"] < 0:
            raise KernelError("The cut changes must be finite numbers (depth 0 or more).")
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one wall or the floor of the cut (the rule matches {len(chosen)} faces).")
        topology = ff.Topology(shape.native)
        face_id = topology.face_id(chosen[0][0])
        if ff.find_feature(topology, face_id=face_id, reach=False) is not None:
            raise KernelError("That is a round hole or boss; use Edit Hole for holes.")
        info = vv.find_void(topology, face_id)
        move = gp_Vec(values["dx"], values["dy"], values["dz"])
        depth = values["depth"] if values["depth"] > 1e-4 else None
        stretch = []
        for name, side in (("grow_length", 0), ("grow_width", 1)):
            if abs(values[name]) < 1e-4:
                continue
            axes = vv.profile_axes(info)
            if axes is None:
                raise KernelError("Length and width changes need a cut that runs along X, Y or Z.")
            index, low, high = axes[side]
            if values[name] < 0 and 2 * -values[name] >= high - low - 1e-4:
                raise KernelError("That change would close the cut; use a smaller one.")
            stretch.append((index, values[name]))
        if move.Magnitude() < 1e-4 and abs(values["grow"]) < 1e-4 and depth is None and not stretch:
            raise KernelError("Nothing to change: give a move, a resize or a depth.")
        filler, cut = vv.void_cutters(shape.native, info, move if move.Magnitude() >= 1e-4 else None,
                                      values["grow"] if abs(values["grow"]) >= 1e-4 else 0.0, depth, tuple(stretch))
        before, fill_volume = pl.volume_of(shape.native), pl.volume_of(filler)
        filled = self.boolean("union", shape, [Shape(filler)])
        if abs(pl.volume_of(filled.native) - before - fill_volume) > 1e-6 * max(1.0, before):
            raise KernelError("This cut does not match its own description closely enough to rebuild; refusing it.")
        return self.boolean("subtract", filled, [Shape(cut)])

    def resize_round(self, shape: Shape, face: dict, size: float, chamfer: bool = False,
                     second: float = 0.0, end_size: float = 0.0) -> Shape:
        from forgecad.kernel import occt_rounds
        for v in (size, second, end_size):
            if not math.isfinite(v) or v < 0:
                raise KernelError("Sizes must be zero or positive numbers.")
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one face of the fillet or chamfer (the rule matches {len(chosen)} faces).")
        result = Shape(occt_rounds.resize(shape.native, chosen[0][0], size, chamfer,
                                          second if second > 0 else None, end_size))
        problems = self.check(result)
        if problems:
            raise KernelError("The resized solid is not valid: " + "; ".join(problems[:3]))
        return result

    def offset_contour(self, entities: list, distance: float, join: str = "round") -> list:
        from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
        from OCP.GC import GC_MakeArcOfCircle
        from OCP.GeomAbs import GeomAbs_Arc, GeomAbs_Intersection
        from forgecad.cam.profile import _sweep, is_closed, to_segments
        if join not in ("round", "sharp"):
            raise KernelError("The offset corners must be round or sharp.")
        if not math.isfinite(distance) or abs(distance) < 1e-9:
            raise KernelError("The offset distance must be a non-zero number.")
        paths = to_segments(entities)
        if len(paths) != 1 or not is_closed(paths[0]):
            raise KernelError("Offset needs exactly one closed outline.")
        wire = BRepBuilderAPI_MakeWire()
        for seg in paths[0]:
            if seg[0] == "L":
                edge = BRepBuilderAPI_MakeEdge(gp_Pnt(*seg[1], 0.0), gp_Pnt(*seg[2], 0.0)).Edge()
            else:
                (cx, cy), r, p, q, ccw = seg[1:]
                a0 = math.atan2(p[1] - cy, p[0] - cx)
                am = a0 + (_sweep(seg) / 2) * (1 if ccw else -1)
                mid = gp_Pnt(cx + r * math.cos(am), cy + r * math.sin(am), 0.0)
                edge = BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(gp_Pnt(*p, 0.0), mid, gp_Pnt(*q, 0.0)).Value()).Edge()
            wire.Add(edge)
        if not wire.IsDone():
            raise KernelError("The outline could not be joined into one loop.")
        face = BRepBuilderAPI_MakeFace(wire.Wire(), True)
        if not face.IsDone():
            raise KernelError("The outline does not enclose a flat region.")
        maker = BRepOffsetAPI_MakeOffset(face.Face(), GeomAbs_Arc if join == "round" else GeomAbs_Intersection)
        try:
            maker.Perform(distance)
        except Exception:
            raise KernelError("OCCT could not offset this outline by that distance.") from None
        if not maker.IsDone():
            raise KernelError("OCCT could not offset this outline by that distance.")
        flat = Plane((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        out = self._edges_to_2d(maker.Shape(), flat) if not maker.Shape().IsNull() else []
        _check_offset(paths[0], out, abs(distance), join)
        return out

    def stretch(self, shape: Shape, faces: dict, move: dict, band: float = 0.0, continuity: str = "G1") -> Shape:
        from forgecad.kernel.occt_stretch.falloff import CURVATURE, TANGENT
        from forgecad.kernel.occt_stretch.frame import WORLD_AXES, pivot_point, rigid_move
        from forgecad.kernel.occt_stretch.solve import stretch as run_stretch
        values = {k: float(move.get(k, 0.0)) for k in ("dx", "dy", "dz", "rx", "ry", "rz")}
        if "pivot" in move:     # tilt about a given point instead of the moved faces' centre
            values.update(pivot=1, px=float(move["pivot"][0]), py=float(move["pivot"][1]), pz=float(move["pivot"][2]))
        if not all(math.isfinite(v) for v in values.values()) or not math.isfinite(band) or band < 0:
            raise KernelError("The stretch values must be finite numbers (band 0 or more).")
        shift = math.hypot(values["dx"], values["dy"], values["dz"])
        tilted = any(abs(values[k]) > 1e-9 for k in ("rx", "ry", "rz"))
        if shift < 1e-4 and not tilted:
            raise KernelError("Give a distance or an angle to stretch by.")
        if continuity not in ("G1", "G2"):
            raise KernelError("Continuity must be G1 (tangent) or G2 (curvature).")
        if shape.native.ShapeType() != ta.TopAbs_SOLID:
            # Booleans hand back a compound holding the solid: unwrap one solid
            solids = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(shape.native, ta.TopAbs_SOLID, solids)
            if solids.Extent() != 1:
                raise KernelError("Stretch works on one solid body.")
            shape = Shape(TopoDS.Solid_s(solids.FindKey(1)))
        chosen = [f for f, _n in self._select_faces(shape, faces)]
        try:
            done = run_stretch(shape.native, chosen, [], [],
                               lambda made: rigid_move(values, WORLD_AXES, pivot_point(values, made.centre)),
                               band, CURVATURE if continuity == "G2" else TANGENT, True)
            result = Shape(done.solid)
        except KernelError:
            # Pliable's fallback: one flat end moved straight along its normal is extruded or cut instead.
            if len(chosen) != 1 or tilted or BRepAdaptor_Surface(chosen[0]).GetType() != GeomAbs_Plane:
                raise
            n = self._select_faces(shape, faces)[0][1]
            along = values["dx"] * n[0] + values["dy"] * n[1] + values["dz"] * n[2]
            if abs(abs(along) - shift) > 1e-6:
                raise
            return self.push_pull(shape, faces, along)[0]
        problems = self.check(result)
        if problems:
            raise KernelError("The stretched solid is not valid: " + "; ".join(problems[:3]))
        return result

    def edit_hole(self, shape: Shape, face: dict, changes: dict) -> Shape:
        from forgecad.kernel import occt_features as ff
        from forgecad.kernel import occt_pliable as pl
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one face of the hole (the rule matches {len(chosen)} faces).")
        topology = ff.Topology(shape.native)
        found = ff.require_feature(topology, face_id=topology.face_id(chosen[0][0]))
        if found.is_boss:
            raise KernelError("That is a boss, not a hole.")
        info = found.info
        kw = check_hole_changes(info.diameter, info.depth, info.through, info.pass_length, changes)
        filler, new_cut = ff.rebuild_cutters(shape.native, info, **kw)
        before, fill_volume = pl.volume_of(shape.native), pl.volume_of(filler)
        filled = self.boolean("union", shape, [Shape(filler)])
        if abs(pl.volume_of(filled.native) - before - fill_volume) > 1e-6 * max(1.0, before):
            raise KernelError("This hole does not match its own description closely enough to rebuild "
                              "(a thread or an unusual shape?); refusing to change it.")
        return self.boolean("subtract", filled, [Shape(new_cut)])

    def flat_pattern(self, shape: Shape, face: dict, k_factor: float) -> dict:
        from forgecad.kernel import occt_sheet
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one face of the sheet (the rule matches {len(chosen)} faces).")
        return occt_sheet.flat_pattern(shape.native, chosen[0][0], float(k_factor))

    def find_feature(self, shape: Shape, face: dict) -> dict:
        from forgecad.kernel import occt_features as ff
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError(f"Pick one face of the hole or boss (the rule matches {len(chosen)} faces).")
        topology = ff.Topology(shape.native)
        face_id = topology.face_id(chosen[0][0])
        try:
            found = ff.require_feature(topology, face_id=face_id)
        except KernelError:
            raise
        except Exception as exc:     # unexpected geometry: fail closed with a plain message
            raise KernelError("That face is not part of a hole or round boss ForgeCAD can recognise.") from exc
        rules = [self.selector_for(Shape(topology.face(i)))[1] for i in found.faces]
        result = {"kind": found.kind, "count": len(rules),
                  "faces": rules[0] if len(rules) == 1 else {"any": rules}, "info": {}}
        if found.info is not None:
            i = found.info
            result["info"] = {
                "kind": i.kind, "diameter": i.diameter, "depth": i.depth, "through": i.through,
                "bottom": i.bottom, "tip_angle": i.tip_angle,
                "stages": [dict(s) for s in i.stages], "end_stages": [dict(s) for s in i.end_stages],
                "entry": (i.entry.X(), i.entry.Y(), i.entry.Z()),
                "direction": (i.direction.X(), i.direction.Y(), i.direction.Z())}
        elif found.wall is not None:
            cyl = BRepAdaptor_Surface(topology.face(found.picked)).Cylinder()
            result["info"] = {"diameter": 2 * cyl.Radius()}
        return result

    def selector_for(self, sub: Shape) -> tuple[str, dict]:
        native = sub.native
        box = Bnd_Box()
        BRepBndLib.Add_s(native, box)
        box.SetGap(0.0)
        b = [float(v) for v in box.Get()]
        within = [b[0] - 1e-4, b[1] - 1e-4, b[2] - 1e-4, b[3] + 1e-4, b[4] + 1e-4, b[5] + 1e-4]
        if native.ShapeType() == ta.TopAbs_FACE:
            face = TopoDS.Face_s(native)
            surf = BRepAdaptor_Surface(face)
            if surf.GetType() == GeomAbs_Plane:
                d = surf.Plane().Axis().Direction()
                vec = [d.X(), d.Y(), d.Z()]
                for i, axis in enumerate("XYZ"):
                    if abs(abs(vec[i]) - 1.0) < 1e-9:
                        return "face", {"select": "plane", "normal": axis, "value": round((b[i] + b[i + 3]) / 2, 9),
                                        "within": within}
                return "face", {"select": "plane", "normal": vec, "within": within}
            if surf.GetType() == GeomAbs_Cylinder:
                return "face", {"select": "cylinder", "radius": surf.Cylinder().Radius(), "within": within}
            if surf.GetType() == GeomAbs_Cone:
                return "face", {"select": "cone", "angle": abs(math.degrees(surf.Cone().SemiAngle())), "within": within}
            if surf.GetType() == GeomAbs_Torus:
                return "face", {"select": "torus", "radius": surf.Torus().MinorRadius(), "within": within}
            raise KernelError("That kind of face cannot be selected for editing yet "
                              "(flat, cylindrical, conical and toroidal faces can).")
        if native.ShapeType() == ta.TopAbs_EDGE:
            return "edge", {"select": "all", "within": within}
        raise KernelError("Pick a face or an edge.")

    def measure(self, items) -> dict:
        if not items or len(items) > 2:
            raise KernelError("Measure one or two items.")
        out: dict = {}
        dirs = []
        for n, item in enumerate(items, 1):
            native = item.native
            props = GProp_GProps()
            if native.ShapeType() == ta.TopAbs_FACE:
                BRepGProp.SurfaceProperties_s(native, props)
                out[f"area_{n}"] = props.Mass()
                surf = BRepAdaptor_Surface(TopoDS.Face_s(native))
                if surf.GetType() == GeomAbs_Plane:
                    d = surf.Plane().Axis().Direction()
                    dirs.append((d.X(), d.Y(), d.Z()))
                elif surf.GetType() == GeomAbs_Cylinder:
                    out[f"radius_{n}"] = surf.Cylinder().Radius()
            elif native.ShapeType() == ta.TopAbs_EDGE:
                BRepGProp.LinearProperties_s(native, props)
                out[f"length_{n}"] = props.Mass()
                curve = BRepAdaptor_Curve(TopoDS.Edge_s(native))
                if curve.GetType() == GeomAbs_Circle:
                    out[f"radius_{n}"] = curve.Circle().Radius()
                elif curve.GetType() == GeomAbs_Line:
                    d = curve.Line().Direction()
                    dirs.append((d.X(), d.Y(), d.Z()))
            elif native.ShapeType() == ta.TopAbs_VERTEX:
                p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(native))
                out[f"point_{n}"] = (p.X(), p.Y(), p.Z())
        if len(items) == 2:
            dist = BRepExtrema_DistShapeShape(items[0].native, items[1].native)
            dist.Perform()
            if dist.IsDone():
                out["distance"] = dist.Value()
            if len(dirs) == 2:
                dot = abs(sum(a * b for a, b in zip(*dirs)))
                out["angle_deg"] = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
        return out

    def draft(self, shape: Shape, faces: dict, angle_deg: float, pull: str, neutral: float) -> tuple[Shape, int]:
        if not (isinstance(angle_deg, (int, float)) and 0 < abs(angle_deg) < 45):
            raise KernelError("The draft angle must be between 0 and 45 degrees.")
        if pull not in ("X", "Y", "Z"):
            raise KernelError("The pull direction must be X, Y or Z.")
        chosen = self._select_faces(shape, faces)
        axis = {"X": gp_Dir(1, 0, 0), "Y": gp_Dir(0, 1, 0), "Z": gp_Dir(0, 0, 1)}[pull]
        origin = [0.0, 0.0, 0.0]
        origin["XYZ".index(pull)] = float(neutral)
        plane = gp_Pln(gp_Pnt(*origin), axis)
        v0 = self._volume(shape.native)

        def attempt(angle):
            maker = BRepOffsetAPI_DraftAngle(shape.native)
            for face, _n in chosen:
                maker.Add(face, axis, math.radians(angle), plane)
                if not maker.AddDone():
                    raise KernelError("A selected face cannot be drafted (is it parallel to the pull "
                                      "direction?).")
            maker.Build()
            if not maker.IsDone():
                raise KernelError("OCCT could not apply the draft.")
            result = Shape(maker.Shape())
            problems = self.check(result)
            if problems:
                raise KernelError("The draft produced invalid geometry: " + "; ".join(problems))
            return result

        result = attempt(angle_deg)
        # Keep the documented sign convention whatever OCCT's face orientation implies:
        # a positive angle must not make a part above the neutral plane wider.
        v = self._volume(result.native)
        if (angle_deg > 0 and v > v0 + 1e-9) or (angle_deg < 0 and v < v0 - 1e-9):
            result = attempt(-angle_deg)
        return result, len(chosen)

    def export_step_named(self, parts, path: str, unit: str, colours=None) -> None:
        from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
        from OCP.XCAFDoc import XCAFDoc_ColorSurf
        if unit not in _STEP_UNIT_CODE:
            raise KernelError(f"STEP export does not support the unit '{unit}'.")
        app = XCAFApp_Application.GetApplication_s()
        doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
        app.InitDocument(doc)
        tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        paint = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
        colours = list(colours) if colours else [None] * len(parts)
        for (name, shape), colour in zip(parts, colours):
            label = tool.AddShape(shape.native, False)
            TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
            if colour is not None:
                r, g, b = (float(c) for c in colour)
                paint.SetColor(label, Quantity_Color(r, g, b, Quantity_TOC_RGB), XCAFDoc_ColorSurf)
        writer = STEPCAFControl_Writer()
        writer.SetNameMode(True)
        writer.SetColorMode(True)
        if not Interface_Static.SetIVal_s("write.step.unit", _STEP_UNIT_CODE[unit]):
            raise KernelError("Could not set the STEP output unit.")
        Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
        if not writer.Transfer(doc, STEPControl_AsIs):
            raise KernelError("OCCT could not translate the bodies to STEP.")
        if writer.Write(path) != IFSelect_RetDone:
            raise KernelError(f"OCCT could not write the STEP file '{path}'.")

    def sweep(self, profile_plane: Plane, region: Region, path_plane: Plane, path) -> Shape:
        if not path:
            raise KernelError("The sweep path is empty.")
        mw = BRepBuilderAPI_MakeWire()
        length = 0.0
        for seg in path:
            a, b = _pnt(path_plane.to_3d(*seg.start)), _pnt(path_plane.to_3d(*seg.end))
            if seg.is_arc:
                maker = GC_MakeArcOfCircle(a, _pnt(path_plane.to_3d(*seg.point_at(0.5))), b)
                if not maker.IsDone():
                    raise KernelError("Could not build a path arc.")
                me = BRepBuilderAPI_MakeEdge(maker.Value())
                length += abs(seg.sweep) * seg.radius
            else:
                me = BRepBuilderAPI_MakeEdge(a, b)
                length += math.dist(seg.start, seg.end)
            if not me.IsDone():
                raise KernelError("Could not build a path edge.")
            mw.Add(me.Edge())
        if not mw.IsDone():
            raise KernelError("The sweep path pieces do not join into one wire.")
        pipe = BRepOffsetAPI_MakePipe(mw.Wire(), self._face(profile_plane, region))
        pipe.Build()
        if not pipe.IsDone():
            raise KernelError("OCCT could not sweep the profile along the path.")
        result = Shape(pipe.Shape())
        problems = self.check(result)
        if problems:
            raise KernelError("The sweep produced invalid geometry (does the path bend tighter than "
                              "the profile?): " + "; ".join(problems))
        # When the profile is centred on the path start and square to it, the volume
        # must equal area x path length (Pappus-Guldinus); check it.
        c = profile_plane.to_3d(*region.centroid)
        p0 = path_plane.to_3d(*path[0].start)
        p1 = path_plane.to_3d(*path[0].point_at(1e-6))
        tangent = [b - a for a, b in zip(p0, p1)]
        tl = math.sqrt(sum(t * t for t in tangent))
        n = profile_plane.normal
        square = tl > 0 and abs(abs(sum(t * k for t, k in zip(tangent, n))) / tl - 1.0) < 1e-9
        if square and math.dist(c, p0) < 1e-6:
            expected = region.area * length
            volume = self._volume(result.native)
            if abs(volume - expected) > 1e-4 * max(expected, 1.0):
                raise KernelError(f"Sweep volume {volume:.6f} mm^3 does not match area x path length "
                                  f"{expected:.6f} mm^3; refusing it.")
        return result

    @staticmethod
    def _edges_to_2d(native, plane: Plane) -> list[tuple]:
        o, x, y = plane.origin, plane.x_dir, plane.y_dir

        def uv(p):
            d = (p.X() - o[0], p.Y() - o[1], p.Z() - o[2])
            return (d[0] * x[0] + d[1] * x[1] + d[2] * x[2], d[0] * y[0] + d[1] * y[1] + d[2] * y[2])

        out = []
        explorer = TopExp_Explorer(native, ta.TopAbs_EDGE)
        while explorer.More():
            edge = TopoDS.Edge_s(explorer.Current())
            explorer.Next()
            curve = BRepAdaptor_Curve(edge)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            ctype = curve.GetType()
            if ctype == GeomAbs_Line:
                a, b = uv(curve.Value(t0)), uv(curve.Value(t1))
                if math.dist(a, b) > 1e-9:
                    out.append(("line", a, b))
            elif ctype == GeomAbs_Circle:
                c = uv(curve.Circle().Location())
                r = curve.Circle().Radius()
                if abs((t1 - t0) - 2 * math.pi) < 1e-9:
                    out.append(("circle", c, r))
                    continue
                a, m, b = uv(curve.Value(t0)), uv(curve.Value((t0 + t1) / 2)), uv(curve.Value(t1))
                ccw = (a[0] - c[0]) * (m[1] - c[1]) - (a[1] - c[1]) * (m[0] - c[0]) > 0
                start, end = (a, b) if ccw else (b, a)
                out.append(("arc", c, r, math.degrees(math.atan2(start[1] - c[1], start[0] - c[0])) % 360.0,
                            math.degrees(math.atan2(end[1] - c[1], end[0] - c[0])) % 360.0))
            else:
                n = 64
                out.append(("poly", [uv(curve.Value(t0 + (t1 - t0) * i / n)) for i in range(n + 1)]))
        return out

    def section_curves(self, shape: Shape, plane: Plane) -> list[tuple]:
        pln = gp_Pln(gp_Ax3(_pnt(plane.origin), _dir(plane.normal), _dir(plane.x_dir)))
        section = BRepAlgoAPI_Section(shape.native, pln, False)
        section.Approximation(False)
        section.Build()
        if not section.IsDone():
            raise KernelError("OCCT could not cut the body with that plane.")
        curves = self._edges_to_2d(section.Shape(), plane)
        if not curves:
            raise KernelError("That plane does not cut the body.")
        return curves

    from forgecad.kernel.interface import DRAWING_VIEWS as _VIEWS   # toward the viewer, view x-axis

    def projected_view(self, shapes: list[Shape], view: str) -> tuple[list[tuple], list[tuple]]:
        from OCP.BRepLib import BRepLib
        from OCP.HLRAlgo import HLRAlgo_Projector
        from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
        if isinstance(view, str):
            if view not in self._VIEWS:
                raise KernelError(f"Unknown drawing view '{view}'.")
            d, xd = self._VIEWS[view]
        else:                                        # (toward the viewer, view x axis)
            d, xd = view
        if not shapes:
            raise KernelError("There is no body to draw.")
        algo = HLRBRep_Algo()
        for shape in shapes:
            algo.Add(shape.native)
        algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*d), gp_Dir(*xd))))
        algo.Update()
        algo.Hide()
        hlr = HLRBRep_HLRToShape(algo)
        flat = Plane((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))

        def collect(parts) -> list[tuple]:
            out = []
            for part in parts:
                if part is None or part.IsNull():
                    continue
                BRepLib.BuildCurves3d_s(part)
                out += self._edges_to_2d(part, flat)
            return out

        visible = collect([hlr.VCompound(), hlr.OutLineVCompound()])
        hidden = collect([hlr.HCompound(), hlr.OutLineHCompound()])
        if not visible:
            raise KernelError(f"The {view} view came out empty.")
        return visible, hidden

    def section_view(self, shapes: list[Shape], toward, xdir, origin, steps=None) -> tuple[list, list, list]:
        """Cut the shapes by the plane through `origin` facing `toward`, keep what lies
        behind it, and project that: (visible, hidden, loops) where loops are the cut
        faces' boundaries as 2D polygons (to hatch), in the same view coordinates."""
        import numpy as np
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeHalfSpace
        from OCP.BRepTools import BRepTools_WireExplorer
        n = np.array(toward, float)
        n /= np.linalg.norm(n)
        x = np.array(xdir, float)
        x = x - (x @ n) * n
        x /= np.linalg.norm(x)
        y = np.cross(n, x)
        o = np.array(origin, float)
        kept = []
        depths = [0.0]
        if steps:
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
            from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
            from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
            big = 1e5
            depths = [float(d) for d, _lo, _hi in steps]
            for shape in shapes:
                pieces = []
                for d, lo, hi in steps:
                    lo = -big if lo is None else float(lo)
                    hi = big if hi is None else float(hi)
                    corner = o + lo * x - big * y - big * n
                    box = BRepPrimAPI_MakeBox(gp_Ax2(gp_Pnt(*corner), gp_Dir(*n), gp_Dir(*x)),
                                              hi - lo, 2 * big, big + d).Solid()
                    op = BRepAlgoAPI_Common(shape.native, box)
                    if not op.IsDone():
                        raise KernelError("OCCT could not cut the part for the section.")
                    if self._volume(op.Shape()) > 1e-9:
                        pieces.append(Shape(op.Shape()))
                if not pieces:
                    continue
                joined = pieces[0] if len(pieces) == 1 else self.boolean("union", pieces[0], pieces[1:])
                unify = ShapeUpgrade_UnifySameDomain(BRepBuilderAPI_Copy(joined.native).Shape(), True, True, True)
                unify.Build()
                kept.append(Shape(unify.Shape()))
        else:
            face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(*o), gp_Dir(*n))).Face()
            behind = gp_Pnt(*(o - n))
            for shape in shapes:
                half = BRepPrimAPI_MakeHalfSpace(face, behind).Solid()
                op = BRepAlgoAPI_Common(shape.native, half)
                if not op.IsDone():
                    raise KernelError("OCCT could not cut the part for the section.")
                result = op.Shape()
                if self._volume(result) > 1e-9:
                    kept.append(Shape(result))
        if not kept:
            raise KernelError("The section line misses the part.")
        visible, hidden = self.projected_view(kept, (tuple(n), tuple(x)))
        loops = []
        for shape in kept:
            ex = TopExp_Explorer(shape.native, ta.TopAbs_FACE)
            while ex.More():
                f = TopoDS.Face_s(ex.Current())
                ex.Next()
                surf = BRepAdaptor_Surface(f)
                if surf.GetType() != GeomAbs_Plane:
                    continue
                pn = surf.Plane().Axis().Direction()
                if abs(abs(pn.X() * n[0] + pn.Y() * n[1] + pn.Z() * n[2]) - 1) > 1e-7:
                    continue
                q = surf.Plane().Location()
                if min(abs((q.X() - o[0]) * n[0] + (q.Y() - o[1]) * n[1] + (q.Z() - o[2]) * n[2] - d)
                       for d in depths) > 1e-6:
                    continue
                loops += self._face_loops(f, x, y)
        return visible, hidden, loops

    @staticmethod
    def _face_loops(f, x, y) -> list:
        """The wires of a planar face as 2D polygons (curves faceted) in the view axes x, y."""
        import numpy as np
        from OCP.BRepTools import BRepTools_WireExplorer
        loops = []
        wx = TopExp_Explorer(f, ta.TopAbs_WIRE)
        while wx.More():
            poly = []
            we = BRepTools_WireExplorer(TopoDS.Wire_s(wx.Current()), f)
            while we.More():
                e = we.Current()
                c = BRepAdaptor_Curve(e)
                t0, t1 = c.FirstParameter(), c.LastParameter()
                k = 1 if c.GetType() == GeomAbs_Line else 24
                ts = [t0 + (t1 - t0) * i / k for i in range(k + 1)]
                if e.Orientation() == ta.TopAbs_REVERSED:
                    ts.reverse()
                for t in ts[:-1]:
                    p = c.Value(t)
                    v = np.array([p.X(), p.Y(), p.Z()])
                    poly.append((float(v @ x), float(v @ y)))
                we.Next()
            if len(poly) >= 3:
                loops.append(poly)
            wx.Next()
        return loops

    def breakout_view(self, shapes: list[Shape], toward, xdir, cuts) -> tuple[list, list, list]:
        """A view with broken-out sections: inside each boundary (a closed 2D polygon in
        the view's coordinates) the material in front of the plane `depth` mm along
        `toward` from the origin is cut away. (visible, hidden, loops): loops are the
        outlines of the cut faces at those depths, to hatch."""
        import numpy as np
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
        from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        n = np.array(toward, float)
        n /= np.linalg.norm(n)
        x = np.array(xdir, float)
        x = x - (x @ n) * n
        x /= np.linalg.norm(x)
        y = np.cross(n, x)
        if not shapes:
            raise KernelError("There is no body to draw.")
        if not cuts:
            raise KernelError("A break-out needs an area and a depth.")
        box = Bnd_Box()
        for shape in shapes:
            BRepBndLib.Add_s(shape.native, box)
        x0, y0, z0, x1, y1, z1 = box.Get()
        corners = [np.array([a, b, c]) for a in (x0, x1) for b in (y0, y1) for c in (z0, z1)]
        front = max(float(c @ n) for c in corners)        # the nearest the part comes to the viewer
        back = min(float(c @ n) for c in corners)
        work = [[s.native, []] for s in shapes]           # each body with its cut faces so far
        removed = 0.0
        for boundary, depth in cuts:
            depth = float(depth)
            pts = [np.array([float(q[0]), float(q[1])]) for q in boundary]
            area = 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))
            if len(pts) < 3 or abs(area) < 1e-9:
                raise KernelError("The break-out area needs at least three corners that enclose some area.")
            if front - depth < 1e-6:
                raise KernelError("The break-out depth is in front of the part: nothing to cut away.")
            if depth - back < 1e-6:
                raise KernelError("The break-out depth is behind the part: it would cut right through. "
                                  "Pick a depth inside the part.")
            if area < 0:
                pts.reverse()
            after = []
            for native, faces in work:
                poly = BRepBuilderAPI_MakePolygon()
                for q in pts:
                    poly.Add(gp_Pnt(*(q[0] * x + q[1] * y + depth * n)))
                poly.Close()
                if not poly.IsDone():
                    raise KernelError("The break-out area could not be built from those corners.")
                cap = BRepBuilderAPI_MakeFace(poly.Wire(), True).Face()
                if not BRepCheck_Analyzer(cap).IsValid():
                    raise KernelError("The break-out outline crosses itself.")
                prism = BRepPrimAPI_MakePrism(cap, gp_Vec(*(n * (front - depth + 1.0)))).Shape()
                before = self._volume(native)
                op = BRepAlgoAPI_Cut(native, prism)
                if not op.IsDone():
                    raise KernelError("OCCT could not cut the part for the break-out.")
                result = op.Shape()
                left = self._volume(result)
                if before - left < 1e-9:                  # this body is not touched
                    after.append([native, faces])
                    continue
                if not BRepCheck_Analyzer(result).IsValid():
                    raise KernelError("The break-out left an invalid shape; try a simpler outline.")
                common = BRepAlgoAPI_Common(native, prism)
                if not common.IsDone():
                    raise KernelError("OCCT could not check the break-out.")
                gone = self._volume(common.Shape())
                if abs(before - left - gone) > 1e-6 * max(1.0, before):
                    raise KernelError("The break-out failed its volume check (kept + removed does not equal "
                                      "the part).")
                removed += gone
                present = TopTools_IndexedMapOfShape()
                TopExp.MapShapes_s(result, ta.TopAbs_FACE, present)
                tracked = []
                for f in faces + [cap]:
                    if op.IsDeleted(f):
                        continue
                    pieces = [TopoDS.Face_s(q) for q in op.Modified(f)] or [f]
                    tracked += [q for q in pieces if present.Contains(q)]
                if left > 1e-9:
                    after.append([result, tracked])
            work = after
        if removed < 1e-9:
            raise KernelError("The break-out cuts nothing away: draw it over the part and pick a depth inside it.")
        if not work:
            raise KernelError("The break-out removes the whole part.")
        visible, hidden = self.projected_view([Shape(w) for w, _f in work], (tuple(n), tuple(x)))
        loops = []
        for _w, faces in work:
            for f in faces:
                loops += self._face_loops(f, x, y)
        return visible, hidden, loops

    def _select_edges(self, shape: Shape, edges: dict) -> list:
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape.native, ta.TopAbs_EDGE, found)
        chosen = []
        for i in range(1, found.Extent() + 1):
            edge = TopoDS.Edge_s(found.FindKey(i))
            curve = BRepAdaptor_Curve(edge)
            ctype = curve.GetType()
            kind, direction = "other", (0.0, 0.0, 0.0)
            if ctype == GeomAbs_Line:
                d = curve.Line().Direction()
                kind, direction = "line", (d.X(), d.Y(), d.Z())
            elif ctype == GeomAbs_Circle:
                kind = "circle"
            box = Bnd_Box()
            BRepBndLib.Add_s(edge, box)
            box.SetGap(0.0)
            bbox = tuple(float(v) for v in box.Get())
            if edge_matches(edges, kind, direction, bbox):
                chosen.append(edge)
        return chosen

    def face_frame(self, shape: Shape, face: dict) -> Plane:
        chosen = self._select_faces(shape, face)
        if len(chosen) != 1:
            raise KernelError("Pick exactly one flat face to sketch on.")
        native = chosen[0][0]
        surf = BRepAdaptor_Surface(native)
        if surf.GetType() != GeomAbs_Plane:
            raise KernelError("Sketches go on flat faces.")
        d = surf.Plane().Axis().Direction()
        n = (d.X(), d.Y(), d.Z())
        if native.Orientation() == ta.TopAbs_REVERSED:
            n = (-n[0], -n[1], -n[2])
        # x along the face's longest straight edge, so a sloped face's sketch is square to it
        x, best = None, -1.0
        explorer = TopExp_Explorer(native, ta.TopAbs_EDGE)
        while explorer.More():
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(explorer.Current()))
            explorer.Next()
            if curve.GetType() != GeomAbs_Line:
                continue
            length = curve.Value(curve.FirstParameter()).Distance(curve.Value(curve.LastParameter()))
            if length > best + 1e-9:
                ld = curve.Line().Direction()
                x, best = (ld.X(), ld.Y(), ld.Z()), length
        if x is None:
            xd = surf.Plane().Position().XDirection()
            x = (xd.X(), xd.Y(), xd.Z())
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(native, props)
        c = props.CentreOfMass()
        # make sure the normal points out of the material: a point just ahead of the
        # face must be outside the body (face orientation flags can mislead)
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN
        step = 1e-3
        on = _point_on_face(native)
        probe = gp_Pnt(on.X() + n[0] * step, on.Y() + n[1] * step, on.Z() + n[2] * step)
        if BRepClass3d_SolidClassifier(shape.native, probe, 1e-7).State() == TopAbs_IN:
            n = (-n[0], -n[1], -n[2])
        return _frame(Plane((c.X(), c.Y(), c.Z()), x, n))

    def reference_plane(self, shape: Shape | None, kind: str, params: dict) -> Plane:
        from forgecad.kernel import occt_relations as rel

        def need(name):
            if name not in params:
                raise KernelError(f"A {kind} plane needs '{name}'.")
            return params[name]

        def unit(v):
            length = math.sqrt(sum(c * c for c in v))
            if length < 1e-12:
                raise KernelError("Those points or faces do not fix a plane.")
            return tuple(c / length for c in v)

        def cross(a, b):
            return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

        if kind == "points":
            p1, p2, p3 = (tuple(float(c) for c in need(k)) for k in ("p1", "p2", "p3"))
            u = tuple(b - a for a, b in zip(p1, p2))
            w = tuple(b - a for a, b in zip(p1, p3))
            n = unit(cross(u, w))
            return _frame(Plane(p1, unit(u), n))
        if shape is None:
            raise KernelError(f"A {kind} plane is made from a body's faces or edges.")
        if kind == "offset":
            base = self.face_frame(shape, need("face"))
            return base.offset(float(params.get("distance", 0.0)))
        if kind == "mid":
            a = self.face_frame(shape, need("face"))
            b = self.face_frame(shape, need("face2"))
            if abs(abs(sum(x * y for x, y in zip(a.normal, b.normal))) - 1.0) > 1e-9:
                raise KernelError("A midplane needs two parallel flat faces.")
            gap = sum(n * (q - p) for n, p, q in zip(a.normal, a.origin, b.origin))
            if abs(gap) < 1e-9:
                raise KernelError("The two faces lie in one plane.")
            origin = tuple(p + n * gap / 2 for p, n in zip(a.origin, a.normal))
            return _frame(Plane(origin, a.x_dir, a.normal))
        if kind == "angle":
            edges = self._select_edges(shape, need("edge"))
            lines = [e for e in edges if BRepAdaptor_Curve(e).GetType() == GeomAbs_Line]
            if len(lines) != 1:
                raise KernelError("Pick one straight edge for the plane to turn about.")
            curve = BRepAdaptor_Curve(lines[0])
            d = curve.Line().Direction()
            axis = (d.X(), d.Y(), d.Z())
            m = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
            base = self.face_frame(shape, need("face"))
            if abs(sum(a * b for a, b in zip(axis, base.normal))) > 1e-9:
                raise KernelError("The edge must lie in the face the angle is measured from.")
            a = math.radians(float(need("angle")))
            # turn the face's normal about the edge by the angle
            n0 = base.normal
            k = axis
            kxn = cross(k, n0)
            n = tuple(c * math.cos(a) + x * math.sin(a) for c, x in zip(n0, kxn))
            return _frame(Plane((m.X(), m.Y(), m.Z()), axis, unit(n)))
        if kind == "tangent":
            chosen = self._select_faces(shape, need("face"))
            if len(chosen) != 1:
                raise KernelError("Pick one cylindrical face for the tangent plane.")
            key = rel._cylinder_key(chosen[0][0])
            if key is None:
                raise KernelError("A tangent plane touches a cylindrical face.")
            surf = BRepAdaptor_Surface(chosen[0][0]).Cylinder()
            ax = surf.Axis()
            a_dir = (ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z())
            if a_dir[max(range(3), key=lambda i: abs(a_dir[i]))] < 0:
                a_dir = tuple(-c for c in a_dir)      # angles count anticlockwise seen from +axis
            ref = (0.0, 1.0, 0.0) if abs(a_dir[0]) > 0.9 else (1.0, 0.0, 0.0)
            dot = sum(x * y for x, y in zip(ref, a_dir))
            u = unit(tuple(r - dot * d for r, d in zip(ref, a_dir)))
            v = cross(a_dir, u)
            ang = math.radians(float(params.get("angle", 0.0)))
            radial = tuple(math.cos(ang) * x + math.sin(ang) * y for x, y in zip(u, v))
            box = Bnd_Box()
            BRepBndLib.Add_s(chosen[0][0], box)
            x0, y0, z0, x1, y1, z1 = box.Get()
            mid = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
            loc = ax.Location()
            base = (loc.X(), loc.Y(), loc.Z())
            t = sum((m - b) * d for m, b, d in zip(mid, base, a_dir))
            r = surf.Radius()
            origin = tuple(b + t * d + r * q for b, d, q in zip(base, a_dir, radial))
            return _frame(Plane(origin, a_dir, radial))
        raise KernelError(f"Unknown reference plane kind '{kind}'.")

    def point_of(self, sub: Shape) -> tuple[float, float, float]:
        native = sub.native
        if native.ShapeType() == ta.TopAbs_VERTEX:
            p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(native))
            return (p.X(), p.Y(), p.Z())
        props = GProp_GProps()
        if native.ShapeType() == ta.TopAbs_EDGE:
            BRepGProp.LinearProperties_s(native, props)
        else:
            BRepGProp.SurfaceProperties_s(native, props)
        c = props.CentreOfMass()
        return (c.X(), c.Y(), c.Z())

    def project_edges(self, shape: Shape, rules: Sequence[dict], plane: Plane) -> list[tuple]:
        edges = []
        for rule in rules:
            if "face" in rule:
                for face, *_r in self._select_faces(shape, rule["face"]):
                    explorer = TopExp_Explorer(face, ta.TopAbs_EDGE)
                    while explorer.More():
                        edges.append(TopoDS.Edge_s(explorer.Current()))
                        explorer.Next()
            elif "edge" in rule:
                check_edge_selector(rule["edge"])
                edges += self._select_edges(shape, rule["edge"])
            else:
                raise KernelError("Project faces ({\"face\": rule}) or edges ({\"edge\": rule}).")
        if not edges:
            raise KernelError("Nothing to project: no face or edge matches.")
        o, x, y, nrm = plane.origin, plane.x_dir, plane.y_dir, plane.normal

        def uv(p):
            d = (p.X() - o[0], p.Y() - o[1], p.Z() - o[2])
            return (d[0] * x[0] + d[1] * x[1] + d[2] * x[2], d[0] * y[0] + d[1] * y[1] + d[2] * y[2])

        out, seen = [], set()
        for edge in edges:
            curve = BRepAdaptor_Curve(edge)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            ctype = curve.GetType()
            key = (round(t0, 9), round(t1, 9), tuple(round(v, 6) for v in uv(curve.Value(t0))),
                   tuple(round(v, 6) for v in uv(curve.Value(t1))))
            if key in seen:
                continue                    # the same edge reached from two faces
            seen.add(key)
            if ctype == GeomAbs_Line:
                a, b = uv(curve.Value(t0)), uv(curve.Value(t1))
                if math.dist(a, b) > 1e-9:  # edges along the view direction project to points
                    out.append(("line", a, b))
                continue
            if ctype == GeomAbs_Circle:
                ax = curve.Circle().Axis().Direction()
                if abs(abs(ax.X() * nrm[0] + ax.Y() * nrm[1] + ax.Z() * nrm[2]) - 1.0) < 1e-9:
                    c, r = uv(curve.Circle().Location()), curve.Circle().Radius()
                    if abs((t1 - t0) - 2 * math.pi) < 1e-9:
                        out.append(("circle", c, r))
                        continue
                    a, m, b = uv(curve.Value(t0)), uv(curve.Value((t0 + t1) / 2)), uv(curve.Value(t1))
                    ccw = (a[0] - c[0]) * (m[1] - c[1]) - (a[1] - c[1]) * (m[0] - c[0]) > 0
                    start, end = (a, b) if ccw else (b, a)
                    out.append(("arc", c, r, math.degrees(math.atan2(start[1] - c[1], start[0] - c[0])) % 360.0,
                                math.degrees(math.atan2(end[1] - c[1], end[0] - c[0])) % 360.0))
                    continue
            pts = [uv(curve.Value(t0 + (t1 - t0) * i / 64)) for i in range(65)]
            pts = [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 1e-9]
            if len(pts) > 1:
                out.append(("poly", pts))
        return out

    def face_profile(self, face: Shape) -> tuple[Plane, list[tuple]]:
        native = face.native
        if native.ShapeType() != ta.TopAbs_FACE:
            raise KernelError("Pick a flat face.")
        surf = BRepAdaptor_Surface(TopoDS.Face_s(native))
        if surf.GetType() != GeomAbs_Plane:
            raise KernelError("Only flat faces can be exported as a 2D profile.")
        pos = surf.Plane().Position()
        loc, xd, nd = pos.Location(), pos.XDirection(), pos.Direction()
        n = (nd.X(), nd.Y(), nd.Z())
        if native.Orientation() == ta.TopAbs_REVERSED:
            n = (-n[0], -n[1], -n[2])        # view from outside the part
        plane = Plane((loc.X(), loc.Y(), loc.Z()), (xd.X(), xd.Y(), xd.Z()), n)
        return plane, self._edges_to_2d(native, plane)

    def transform(self, shape: Shape, kind: str, params: dict) -> Shape:
        trsf = gp_Trsf()
        axes = {"X": gp_Dir(1, 0, 0), "Y": gp_Dir(0, 1, 0), "Z": gp_Dir(0, 0, 1)}
        if kind == "translate":
            trsf.SetTranslation(gp_Vec(float(params["dx"]), float(params["dy"]), float(params["dz"])))
        elif kind == "rotate":
            trsf.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), axes[params["axis"]]), math.radians(float(params["angle"])))
        elif kind == "mirror":
            normal = {"XY": axes["Z"], "XZ": axes["Y"], "YZ": axes["X"]}[params["plane"]]
            off = float(params.get("offset", 0.0))
            trsf.SetMirror(gp_Ax2(gp_Pnt(normal.X() * off, normal.Y() * off, normal.Z() * off), normal))
        elif kind == "rigid":
            # turn about an axis through a point, then move: a copy placed along a path
            p, a = params["point"], params["axis"]
            trsf.SetRotation(gp_Ax1(_pnt(p), _dir(a)), math.radians(float(params["angle"])))
            move = gp_Trsf()
            move.SetTranslation(gp_Vec(float(params["dx"]), float(params["dy"]), float(params["dz"])))
            trsf = move.Multiplied(trsf)
        elif kind == "matrix":
            r = [[float(v) for v in row] for row in params["rows"]]
            trsf.SetValues(r[0][0], r[0][1], r[0][2], r[0][3], r[1][0], r[1][1], r[1][2], r[1][3],
                           r[2][0], r[2][1], r[2][2], r[2][3])
        elif kind == "scale":
            factor = float(params["factor"])
            if not 1e-6 < factor < 1e6:
                raise KernelError("The scale factor must be greater than zero.")
            trsf.SetScale(gp_Pnt(0, 0, 0), factor)
        else:
            raise KernelError(f"Unknown transform '{kind}'.")
        maker = BRepBuilderAPI_Transform(shape.native, trsf, True)
        if not maker.IsDone():
            raise KernelError("OCCT could not transform the body.")
        result = Shape(maker.Shape())
        if self.check(result):
            raise KernelError("The transformed body is not valid.")
        expected = self._volume(shape.native) * (float(params["factor"]) ** 3 if kind == "scale" else 1.0)
        if abs(self._volume(result.native) - expected) > 1e-7 * max(1.0, abs(expected)):
            raise KernelError("The transformed body has the wrong volume; refusing it.")
        return result

    def plane_cut(self, shape: Shape, plane: str, offset: float, keep: str) -> Shape:
        """Cut a body with the plane XY / XZ / YZ moved `offset` along its normal and keep
        the part "above" (on the + side) or "below"."""
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeHalfSpace
        if plane not in ("XY", "XZ", "YZ") or keep not in ("above", "below"):
            raise KernelError("Cut with a plane needs XY, XZ or YZ and a side: above or below.")
        n = {"XY": (0, 0, 1), "XZ": (0, 1, 0), "YZ": (1, 0, 0)}[plane]
        o = float(offset)
        face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(n[0] * o, n[1] * o, n[2] * o), gp_Dir(*n))).Face()
        sign = 1 if keep == "above" else -1
        ref = gp_Pnt(n[0] * (o + sign), n[1] * (o + sign), n[2] * (o + sign))
        other = gp_Pnt(n[0] * (o - sign), n[1] * (o - sign), n[2] * (o - sign))
        halves = []
        for point in (ref, other):
            space = BRepPrimAPI_MakeHalfSpace(face, point).Solid()
            op = BRepAlgoAPI_Common(shape.native, space)
            halves.append(op.Shape() if op.IsDone() else None)
        kept, rest = halves
        if kept is None or rest is None:
            raise KernelError("OCCT could not cut the body with this plane.")
        total, v_kept, v_rest = self._volume(shape.native), self._volume(kept), self._volume(rest)
        if v_kept < 1e-9 * max(total, 1.0) or self._count(kept, ta.TopAbs_SOLID) == 0:
            raise KernelError("Nothing of the body is on that side of the plane.")
        if v_rest < 1e-9 * max(total, 1.0):
            raise KernelError("The plane does not cut the body: all of it is on the kept side.")
        if abs(v_kept + v_rest - total) > 1e-6 * max(total, 1.0):
            raise KernelError("The two sides of the cut do not add up to the body; refusing it.")
        result = Shape(kept)
        problems = self.check(result)
        if problems:
            raise KernelError("The cut produced invalid geometry: " + "; ".join(problems))
        return result

    def wireframe(self, plane: Plane, segments: Sequence[tuple[Pt2, Pt2]],
                  circles: Sequence[tuple[float, float, float]],
                  arcs: Sequence[tuple[Pt2, Pt2, Pt2]] = ()) -> Shape | None:
        edges = []
        for centre, start, end in arcs:
            mid = Seg(start, end, centre, True).point_at(0.5)
            maker = GC_MakeArcOfCircle(_pnt(plane.to_3d(*start)), _pnt(plane.to_3d(*mid)),
                                       _pnt(plane.to_3d(*end)))
            if maker.IsDone():
                me = BRepBuilderAPI_MakeEdge(maker.Value())
                if me.IsDone():
                    edges.append(me.Edge())
        for a, b in segments:
            me = BRepBuilderAPI_MakeEdge(_pnt(plane.to_3d(*a)), _pnt(plane.to_3d(*b)))
            if me.IsDone():
                edges.append(me.Edge())
        for cx, cy, r in circles:
            ax = gp_Ax2(_pnt(plane.to_3d(cx, cy)), _dir(plane.normal), _dir(plane.x_dir))
            me = BRepBuilderAPI_MakeEdge(gp_Circ(ax, float(r)))
            if me.IsDone():
                edges.append(me.Edge())
        return Shape(self._compound_native(edges)) if edges else None

    @staticmethod
    def _compound_native(natives):
        builder = BRep_Builder()
        comp = TopoDS_Compound()
        builder.MakeCompound(comp)
        for s in natives:
            builder.Add(comp, s)
        return comp

    def compound(self, shapes: Sequence[Shape]) -> Shape:
        if not shapes:
            raise KernelError("Cannot make a compound of nothing.")
        if len(shapes) == 1:
            return shapes[0]
        return Shape(self._compound_native([s.native for s in shapes]))

    # --- interrogation ----------------------------------------------------
    @staticmethod
    def _volume(native) -> float:
        props = GProp_GProps()
        from forgecad.kernel.occt_analytic import spline_faces
        if spline_faces(native):                 # the default rule is off by up to ~1 % on spline faces
            BRepGProp.VolumeProperties_s(native, props, 1e-7)
        else:
            BRepGProp.VolumeProperties_s(native, props)
        return props.Mass()

    @staticmethod
    def _count(native, kind) -> int:
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(native, kind, found)
        return found.Extent()

    def check(self, shape: Shape) -> list[str]:
        native = shape.native
        if native is None or native.IsNull():
            return ["the shape is empty"]
        problems = []
        if not BRepCheck_Analyzer(native).IsValid():
            problems.append("OCCT shape check (BRepCheck_Analyzer) reports invalid topology or geometry")
        if self._count(native, ta.TopAbs_SOLID) > 0 and self._volume(native) <= 0.0:
            problems.append("a solid has zero or negative volume")
        return problems

    def signature(self, shape: Shape) -> ShapeSignature:
        native = shape.native
        surf = GProp_GProps()
        BRepGProp.SurfaceProperties_s(native, surf)
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(native, box, False, False)
        bbox = tuple(float(v) for v in box.Get()) if not box.IsVoid() else (0.0,) * 6
        return ShapeSignature(
            volume=float(self._volume(native)), area=float(surf.Mass()), bbox=bbox,
            solids=self._count(native, ta.TopAbs_SOLID), faces=self._count(native, ta.TopAbs_FACE),
            edges=self._count(native, ta.TopAbs_EDGE), vertices=self._count(native, ta.TopAbs_VERTEX))

    def diagnose(self, shape: Shape) -> ShapeDiagnosis:
        native = shape.native
        if native is None or native.IsNull():
            return ShapeDiagnosis(False, 0, 0, 0, 0, 0, 0.0)
        shells = open_shells = 0
        explorer = TopExp_Explorer(native, ta.TopAbs_SHELL, ta.TopAbs_SOLID)
        while explorer.More():
            shells += 1
            if not BRep_Tool.IsClosed_s(explorer.Current()):
                open_shells += 1
            explorer.Next()
        free_faces = 0
        explorer = TopExp_Explorer(native, ta.TopAbs_FACE, ta.TopAbs_SHELL)
        while explorer.More():
            free_faces += 1
            explorer.Next()
        tolerance = ShapeAnalysis_ShapeTolerance().Tolerance(native, 1)  # 1 = maximum
        return ShapeDiagnosis(
            valid=bool(BRepCheck_Analyzer(native).IsValid()),
            solids=self._count(native, ta.TopAbs_SOLID), shells=shells, open_shells=open_shells,
            free_faces=free_faces, faces=self._count(native, ta.TopAbs_FACE),
            max_tolerance=float(tolerance))

    def heal(self, shape: Shape, tolerance: float) -> Shape:
        native = shape.native
        fixer = ShapeFix_Shape(native)
        fixer.SetPrecision(float(tolerance) / 10.0)
        fixer.SetMaxTolerance(float(tolerance))
        fixer.Perform()
        native = fixer.Shape()

        before = self.diagnose(Shape(native))
        if before.shells or before.free_faces:
            sewing = BRepBuilderAPI_Sewing(float(tolerance))
            sewing.Add(native)
            sewing.Perform()
            sewn = sewing.SewedShape()
            if not sewn.IsNull():
                native = sewn
            # Turn closed shells that are not yet solids into solids.
            builder = BRep_Builder()
            out = TopoDS_Compound()
            builder.MakeCompound(out)
            explorer = TopExp_Explorer(native, ta.TopAbs_SOLID)
            while explorer.More():
                builder.Add(out, explorer.Current())
                explorer.Next()
            explorer = TopExp_Explorer(native, ta.TopAbs_SHELL, ta.TopAbs_SOLID)
            while explorer.More():
                current = explorer.Current()
                if BRep_Tool.IsClosed_s(current):
                    maker = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(current))
                    builder.Add(out, maker.Solid() if maker.IsDone() else current)
                else:
                    builder.Add(out, current)
                explorer.Next()
            explorer = TopExp_Explorer(native, ta.TopAbs_FACE, ta.TopAbs_SHELL)
            while explorer.More():
                builder.Add(out, explorer.Current())
                explorer.Next()
            # A second pass orients new solids outward and fixes what sewing left.
            fixer = ShapeFix_Shape(out)
            fixer.SetPrecision(float(tolerance) / 10.0)
            fixer.SetMaxTolerance(float(tolerance))
            fixer.Perform()
            native = fixer.Shape()
        return Shape(native)

    # --- persistence and exchange ----------------------------------------
    def serialize(self, shape: Shape) -> str:
        fd, tmp = tempfile.mkstemp(suffix=".brep")
        os.close(fd)
        try:
            if not BRepTools.Write_s(shape.native, tmp):
                raise KernelError("Could not serialize the shape to BREP.")
            with open(tmp, "r", encoding="ascii") as fh:
                return fh.read()
        finally:
            os.unlink(tmp)

    def deserialize(self, data: str) -> Shape:
        fd, tmp = tempfile.mkstemp(suffix=".brep")
        try:
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(data)
            native = TopoDS_Shape()
            if not BRepTools.Read_s(native, tmp, BRep_Builder()) or native.IsNull():
                raise KernelError("Stored BREP geometry could not be read back.")
            return Shape(native)
        finally:
            os.unlink(tmp)

    def export_step(self, shape: Shape, path: str, unit: str) -> None:
        if unit not in _STEP_UNIT_CODE:
            raise KernelError(f"STEP export does not support the unit '{unit}'.")
        writer = STEPControl_Writer()  # constructing it registers the STEP parameters
        # These parameters are process-global in OCCT, so set them on every export.
        if not Interface_Static.SetIVal_s("write.step.unit", _STEP_UNIT_CODE[unit]):
            raise KernelError("Could not set the STEP output unit.")
        Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
        if writer.Transfer(shape.native, STEPControl_AsIs) != IFSelect_RetDone:
            raise KernelError("OCCT could not translate the shape to STEP.")
        if writer.Write(path) != IFSelect_RetDone:
            raise KernelError(f"OCCT could not write the STEP file '{path}'.")

    def mesh_to_features(self, shape: Shape, tolerance: float = 0.01) -> tuple[Shape, list[str], list[str]]:
        from forgecad.kernel import occt_meshfeat as mf
        if not tolerance > 0:
            raise KernelError("The fitting tolerance must be greater than zero.")
        result, done, skipped = mf.recognise(shape.native, tolerance)
        if done and not BRepCheck_Analyzer(result).IsValid():
            raise KernelError("Rebuilding features from the mesh gave an invalid shape.")
        return (Shape(result) if done else shape), done, skipped

    def merge_faces(self, shape: Shape) -> tuple[Shape, int]:
        from forgecad.kernel import occt_samesurface as ss
        native = shape.native
        before_faces = _count(native, ta.TopAbs_FACE)
        if before_faces == 0:
            return shape, 0
        before = ss._measures(native)
        work = native
        try:
            unify = ShapeUpgrade_UnifySameDomain(native, True, True, True)
            unify.Build()
            candidate = unify.Shape()
            if not candidate.IsNull() and ss.is_valid(candidate) and _same_measures(ss._measures(candidate), before):
                work = candidate
        except Exception:  # an optional clean-up: the shape stays as it was
            work = native
        try:
            merged = ss.merge_same_surface(work)
        except Exception:
            merged = None
        if merged is not None and ss.is_valid(merged.shape) and _same_measures(ss._measures(merged.shape), before):
            work = merged.shape
        removed = before_faces - _count(work, ta.TopAbs_FACE)
        if removed <= 0:
            return shape, 0
        if not BRepCheck_Analyzer(work).IsValid():
            raise KernelError("Joining split faces gave an invalid shape.")
        return Shape(work), removed

    def import_3dm(self, path: str) -> tuple[Shape, str]:
        from forgecad.kernel import occt_3dm
        shape, count, skipped, unit = occt_3dm.read_3dm(path)
        note = f"Rhino model in {unit.lower()}: {count} surface or solid object{'s' if count != 1 else ''} read"
        if skipped:
            note += f", {skipped} other object{'s' if skipped != 1 else ''} (meshes, curves, points) skipped"
        return Shape(shape), note + "."

    def step_appearance(self, path: str) -> list[tuple[str, tuple | None]]:
        from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
        from OCP.STEPCAFControl import STEPCAFControl_Reader
        from OCP.TDF import TDF_LabelSequence
        from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf
        if not os.path.isfile(path):
            raise KernelError(f"File not found: {path}")
        app = XCAFApp_Application.GetApplication_s()
        doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
        app.InitDocument(doc)
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        reader.SetColorMode(True)
        if reader.ReadFile(path) != IFSelect_RetDone or not reader.Transfer(doc):
            raise KernelError(f"'{os.path.basename(path)}' could not be read as a STEP file.")
        tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        paint = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
        labels = TDF_LabelSequence()
        tool.GetFreeShapes(labels)
        out = []
        for i in range(1, labels.Length() + 1):
            label = labels.Value(i)
            name_attr = TDataStd_Name()
            name = name_attr.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), name_attr) else ""
            colour = None
            found = Quantity_Color()
            for kind in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
                if paint.GetColor(tool.GetShape_s(label), kind, found):
                    r, g, b = found.Values(Quantity_TOC_RGB)
                    colour = (r, g, b)
                    break
            out.append((name, colour))
        return out

    def step_parts(self, path: str) -> list[tuple[str, tuple | None, tuple]]:
        from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
        from OCP.STEPCAFControl import STEPCAFControl_Reader
        from OCP.TDF import TDF_Label, TDF_LabelSequence
        from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf
        if not os.path.isfile(path):
            raise KernelError(f"File not found: {path}")
        Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")
        app = XCAFApp_Application.GetApplication_s()
        doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
        app.InitDocument(doc)
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        reader.SetColorMode(True)
        if reader.ReadFile(path) != IFSelect_RetDone or not reader.Transfer(doc):
            raise KernelError(f"'{os.path.basename(path)}' could not be read as a STEP file.")
        tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        paint = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
        out = []

        def name_of(label):
            attr = TDataStd_Name()
            return attr.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attr) else ""

        def colour_of(*labels):
            found = Quantity_Color()
            for label in labels:
                for kind in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
                    if paint.GetColor(tool.GetShape_s(label), kind, found):
                        return tuple(found.Values(Quantity_TOC_RGB))
            return None

        def visit(label, loc_shape, name, colour):
            if tool.IsAssembly_s(label):
                comps = TDF_LabelSequence()
                tool.GetComponents_s(label, comps)
                for i in range(1, comps.Length() + 1):
                    comp = comps.Value(i)
                    ref = TDF_Label()
                    target = ref if tool.GetReferredShape_s(comp, ref) else comp
                    visit(target, tool.GetShape_s(comp), name_of(comp) or name_of(target),
                          colour_of(comp, target) or colour)
                return
            for k, solid in enumerate(self.solids(Shape(loc_shape))):
                box = Bnd_Box()
                BRepBndLib.Add_s(solid.native, box)
                x0, y0, z0, x1, y1, z1 = box.Get()
                out.append((name or "Part", colour, ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)))
        labels = TDF_LabelSequence()
        tool.GetFreeShapes(labels)
        for i in range(1, labels.Length() + 1):
            label = labels.Value(i)
            visit(label, tool.GetShape_s(label), name_of(label), colour_of(label))
        return out

    def solids(self, shape: Shape) -> list[Shape]:
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape.native, ta.TopAbs_SOLID, found)
        return [Shape(found.FindKey(i)) for i in range(1, found.Extent() + 1)]

    def import_step(self, path: str) -> Shape:
        return self._read_xstep(STEPControl_Reader(), path, "STEP")

    @staticmethod
    def _read_xstep(reader, path: str, kind: str) -> Shape:
        if not os.path.isfile(path):
            raise KernelError(f"File not found: {path}")
        Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")  # always read into mm
        if reader.ReadFile(path) != IFSelect_RetDone:
            raise KernelError(f"'{os.path.basename(path)}' could not be read as a {kind} file.")
        reader.TransferRoots()
        if reader.NbShapes() < 1:
            raise KernelError(f"'{os.path.basename(path)}' contains no geometry.")
        native = reader.OneShape()
        if native.IsNull():
            raise KernelError(f"'{os.path.basename(path)}' contains no geometry.")
        return Shape(native)

    def export_iges(self, shape: Shape, path: str, unit: str) -> None:
        codes = {"mm": "MM", "inch": "IN"}
        if unit not in codes:
            raise KernelError(f"IGES export does not support the unit '{unit}'.")
        IGESControl_Controller.Init_s()
        writer = IGESControl_Writer(codes[unit], 1)   # 1 = B-rep (solid) mode
        if not writer.AddShape(shape.native):
            raise KernelError("OCCT could not translate the shape to IGES.")
        writer.ComputeModel()
        if not writer.Write(path):
            raise KernelError(f"OCCT could not write the IGES file '{path}'.")

    def import_stl(self, path: str) -> Shape:
        if not os.path.isfile(path):
            raise KernelError(f"File not found: {path}")
        reader = StlAPI_Reader()
        mesh = TopoDS_Shape()
        if not reader.Read(mesh, path) or mesh.IsNull():
            raise KernelError(f"'{os.path.basename(path)}' could not be read as an STL file.")
        sewing = BRepBuilderAPI_Sewing(1e-6)
        sewing.Add(mesh)
        sewing.Perform()
        native = sewing.SewedShape()
        builder = BRep_Builder()
        out = TopoDS_Compound()
        builder.MakeCompound(out)
        explorer = TopExp_Explorer(native, ta.TopAbs_SHELL)
        found = False
        while explorer.More():
            found = True
            shell = explorer.Current()
            if BRep_Tool.IsClosed_s(shell):
                maker = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell))
                builder.Add(out, maker.Solid() if maker.IsDone() else shell)
            else:
                builder.Add(out, shell)
            explorer.Next()
        if not found:
            raise KernelError(f"'{os.path.basename(path)}' contains no usable triangles.")
        fixer = ShapeFix_Shape(out)       # orients solids outward
        fixer.Perform()
        unify = ShapeUpgrade_UnifySameDomain(fixer.Shape(), True, True, False)
        unify.Build()
        return Shape(unify.Shape())

    def import_iges(self, path: str) -> Shape:
        IGESControl_Controller.Init_s()
        return self._read_xstep(IGESControl_Reader(), path, "IGES")

    def export_stl(self, shape: Shape, path: str, linear_deflection: float,
                   angular_deflection: float) -> None:
        if not (linear_deflection > 0 and angular_deflection > 0):
            raise KernelError("Mesh tolerances must be greater than zero.")
        mesh = BRepMesh_IncrementalMesh(shape.native, float(linear_deflection), False,
                                        float(angular_deflection), True)
        mesh.Perform()
        if not mesh.IsDone():
            raise KernelError("OCCT could not triangulate the model.")
        writer = StlAPI_Writer()
        writer.ASCIIMode = False
        if not writer.Write(shape.native, path):
            raise KernelError(f"OCCT could not write the STL file '{path}'.")


def _check_offset(path, result: list, distance: float, join: str) -> None:
    """Every sampled point of the offset must lie `distance` from the original
    outline (round corners), or at least that far (sharp corners)."""
    from forgecad.cam.profile import _sweep

    def seg_distance(seg, pt):
        if seg[0] == "L":
            (ax, ay), (bx, by) = seg[1], seg[2]
            dx, dy = bx - ax, by - ay
            k = max(0.0, min(1.0, ((pt[0] - ax) * dx + (pt[1] - ay) * dy) / (dx * dx + dy * dy)))
            return math.hypot(pt[0] - ax - k * dx, pt[1] - ay - k * dy)
        (cx, cy), r, p, q, ccw = seg[1:]
        ang = math.atan2(pt[1] - cy, pt[0] - cx)
        a0 = math.atan2(p[1] - cy, p[0] - cx)
        rel = (ang - a0) % (2 * math.pi) if ccw else (a0 - ang) % (2 * math.pi)
        if rel <= _sweep(seg) + 1e-12:
            return abs(math.hypot(pt[0] - cx, pt[1] - cy) - r)
        return min(math.dist(pt, p), math.dist(pt, q))

    points = []
    for e in result:
        if e[0] == "line":
            points += [(e[1][0] + (e[2][0] - e[1][0]) * k / 8, e[1][1] + (e[2][1] - e[1][1]) * k / 8) for k in range(9)]
        elif e[0] == "circle":
            (cx, cy), r = e[1], e[2]
            points += [(cx + r * math.cos(k * math.pi / 8), cy + r * math.sin(k * math.pi / 8)) for k in range(16)]
        elif e[0] == "arc":
            (cx, cy), r = e[1], e[2]
            a0, a1 = math.radians(e[3]), math.radians(e[4])
            sw = (a1 - a0) % (2 * math.pi) or 2 * math.pi
            points += [(cx + r * math.cos(a0 + sw * k / 8), cy + r * math.sin(a0 + sw * k / 8)) for k in range(9)]
        else:
            points += list(e[1])
    for pt in points:
        d = min(seg_distance(seg, pt) for seg in path)
        if d < distance - 1e-6 or (join == "round" and d > distance + 1e-6):
            raise KernelError("The offset outline is not the requested distance from the original; refusing it.")


def _count(shape, kind) -> int:
    seen = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, seen)
    return seen.Extent()


def _same_measures(after, before, rel: float = 1e-6) -> bool:
    """Volume and area of a joined shape against the original (the kernel's integrals of
    fused shapes are only about 1e-7 exact)."""
    return (abs(after[0] - before[0]) <= rel * max(abs(before[0]), 1e-9)
            and abs(after[1] - before[1]) <= rel * max(before[1], 1e-9))


def _plane_offset(face, normal) -> float:
    """Signed offset of a flat face's plane along `normal`."""
    p = BRepAdaptor_Surface(face).Plane().Location()
    return normal.X() * p.X() + normal.Y() * p.Y() + normal.Z() * p.Z()


def _frame(plane: Plane) -> Plane:
    """The plane with unit, square axes: x made perpendicular to the normal."""
    n = plane.normal
    ln = math.sqrt(sum(v * v for v in n))
    n = tuple(v / ln for v in n)
    x = plane.x_dir
    dot = sum(a * b for a, b in zip(x, n))
    x = tuple(a - dot * b for a, b in zip(x, n))
    lx = math.sqrt(sum(v * v for v in x))
    if lx < 1e-12:
        raise KernelError("The sketch plane's X direction lies along its normal.")
    return Plane(tuple(plane.origin), tuple(v / lx for v in x), n)


def np_tuple(v) -> tuple:
    """A point or direction (numpy array or OCCT gp type) as a plain tuple."""
    if hasattr(v, "X"):
        return (v.X(), v.Y(), v.Z())
    return tuple(float(c) for c in v)


def _point_on_face(face) -> "gp_Pnt":
    """A point lying on the face itself (inside its boundary)."""
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_IN
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    surface = BRepAdaptor_Surface(face)
    for i in range(1, 8):
        for j in range(1, 8):
            u = umin + (umax - umin) * ((i * 0.618034) % 1.0)
            v = vmin + (vmax - vmin) * ((j * 0.381966 + i * 0.1) % 1.0)
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-7).State() == TopAbs_IN:
                return surface.Value(u, v)
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    return props.CentreOfMass()
