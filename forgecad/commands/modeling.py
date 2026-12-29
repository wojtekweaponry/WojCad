# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""The Milestone 1 command set."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Any

from forgecad.commands.base import Command, command_from_dict, register_command
from forgecad.core.errors import CommandError, ForgeCadError
from forgecad.features.base import create_feature
from forgecad.features.builtin import SketchFeature
from forgecad.kernel.types import STANDARD_PLANES


def _sketch(document, sketch_id: str) -> SketchFeature:
    feature = document.find(sketch_id)
    if not isinstance(feature, SketchFeature):
        raise CommandError(f"'{sketch_id}' is not a sketch in this document.")
    return feature


@register_command
@dataclass
class CreateSketch(Command):
    """Sketch on XY, XZ or YZ, optionally moved `offset` mm along the plane normal
    (e.g. offset 10 on XY sketches on the top of a 10 mm plate)."""

    name = "create_sketch"
    label = "Create sketch"
    plane: str = "XY"
    offset: float = 0.0

    def validate(self, document) -> None:
        if self.plane not in STANDARD_PLANES:
            raise CommandError(f"Unknown plane '{self.plane}'. Use one of {', '.join(STANDARD_PLANES)} "
                               "(create_sketch_on_face sketches on any flat face).")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("sketch", document.new_feature_id(),
                                 document.unique_name("Sketch"), {"plane": self.plane, "offset": self.offset})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateRelation(Command):
    """Keep `face` coplanar with, offset `value` mm from, or coaxial with `to` (face moves)."""

    name = "create_relation"
    label = "Relationship"
    target: str = ""
    kind: str = "coplanar"
    face: dict = field(default_factory=dict)
    to: dict = field(default_factory=dict)
    value: float = 0.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("relation", document.new_feature_id(),
                                 document.unique_name(self.kind.capitalize()),
                                 {"target": self.target, "kind": self.kind, "face": self.face, "to": self.to,
                                  "value": self.value})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateReferencePlane(Command):
    """A construction plane. kind "offset" {face, distance}, "angle" {edge, face, angle},
    "tangent" {face, angle}, "mid" {face, face2} on body `target`, or "points" {p1, p2, p3}."""

    name = "create_ref_plane"
    label = "Reference plane"
    kind: str = "offset"
    target: str = ""
    params: dict = field(default_factory=dict)

    def validate(self, document) -> None:
        if self.target and self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("ref_plane", document.new_feature_id(), document.unique_name("Plane"),
                                 {"kind": self.kind, "target": self.target, **self.params})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateSketchOnPlane(Command):
    """Start a sketch on a reference plane; the sketch follows the plane when it moves."""

    name = "create_sketch_on_plane"
    label = "Sketch on plane"
    plane_id: str = ""

    def validate(self, document) -> None:
        found = document.find(self.plane_id)
        if found is None or found.type_name != "ref_plane":
            raise CommandError(f"'{self.plane_id}' is not a reference plane in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("sketch", document.new_feature_id(), document.unique_name("Sketch"),
                                 {"plane": "custom", "ref": self.plane_id, "offset": 0.0})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateSketchOnFace(Command):
    """Sketch on a flat face of a body, at any slope: the plane is taken from the face
    (normal out of the part, X along its longest straight edge). With `outline`, the
    face's edges are projected in as construction geometry to draw against."""

    name = "create_sketch_on_face"
    label = "Sketch on face"
    target: str = ""
    face: dict = field(default_factory=dict)
    outline: bool = True

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.features.builtin import _frame_dict
        body = document.find(self.target)
        plane = kernel.face_frame(body.result, self.face)
        feature = create_feature("sketch", document.new_feature_id(), document.unique_name("Sketch"),
                                 {"plane": "custom", "frame": _frame_dict(plane), "offset": 0.0})
        if self.outline:
            feature.sketch.add_entities(kernel.project_edges(body.result, [{"face": self.face}], plane),
                                        construction=True)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class ProjectIntoSketch(Command):
    """Project faces' boundaries ({"face": rule}) or edges ({"edge": rule}) of a body
    into a sketch, as normal or construction geometry."""

    name = "sketch_project"
    label = "Project edges"
    sketch_id: str = ""
    target: str = ""
    items: list = field(default_factory=list)
    construction: bool = False

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")
        if not self.items:
            raise CommandError("Choose faces or edges to project.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = _sketch(document, self.sketch_id)
        curves = kernel.project_edges(document.find(self.target).result, self.items, feature.plane())
        return {"entity_ids": feature.sketch.add_entities(curves, self.construction)}


@register_command
@dataclass
class AddRectangle(Command):
    name = "sketch_add_rectangle"
    label = "Add rectangle"
    sketch_id: str = ""
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        ids = _sketch(document, self.sketch_id).sketch.add_rectangle(self.x1, self.y1, self.x2, self.y2)
        return {"entity_ids": ids}


@register_command
@dataclass
class AddCircle(Command):
    name = "sketch_add_circle"
    label = "Add circle"
    sketch_id: str = ""
    cx: float = 0.0
    cy: float = 0.0
    radius: float = 0.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        cid = _sketch(document, self.sketch_id).sketch.add_circle(self.cx, self.cy, self.radius)
        return {"entity_ids": [cid]}


@register_command
@dataclass
class AddLine(Command):
    name = "sketch_add_line"
    label = "Add line"
    sketch_id: str = ""
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    auto_constrain: bool = True

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": [_sketch(document, self.sketch_id).sketch.add_line(
            self.x1, self.y1, self.x2, self.y2, bool(self.auto_constrain))]}


@register_command
@dataclass
class AddArc(Command):
    """Arc about (cx, cy), counter-clockwise from (sx, sy) towards (ex, ey)."""

    name = "sketch_add_arc"
    label = "Add arc"
    sketch_id: str = ""
    cx: float = 0.0
    cy: float = 0.0
    sx: float = 0.0
    sy: float = 0.0
    ex: float = 0.0
    ey: float = 0.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": [_sketch(document, self.sketch_id).sketch.add_arc(
            self.cx, self.cy, self.sx, self.sy, self.ex, self.ey)]}


@register_command
@dataclass
class AddArc3pt(Command):
    """Arc from (x1, y1) through (x2, y2) to (x3, y3)."""

    name = "sketch_add_arc_3pt"
    label = "Add 3-point arc"
    sketch_id: str = ""
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    x3: float = 0.0
    y3: float = 0.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": [_sketch(document, self.sketch_id).sketch.add_arc_3pt(
            self.x1, self.y1, self.x2, self.y2, self.x3, self.y3)]}


@register_command
@dataclass
class AddTangentArc(Command):
    """Arc leaving the end of line or arc `from_id` tangentially and ending at (x, y);
    `end` names the end point when both ends are free."""

    name = "sketch_add_tangent_arc"
    label = "Add tangent arc"
    sketch_id: str = ""
    from_id: str = ""
    x: float = 0.0
    y: float = 0.0
    end: str = ""

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": [_sketch(document, self.sketch_id).sketch.add_tangent_arc(
            self.from_id, self.x, self.y, self.end)]}


@register_command
@dataclass
class MirrorSketch(Command):
    """Mirrored copies of sketch entities across a line (often a construction line)."""

    name = "sketch_mirror"
    label = "Mirror in sketch"
    sketch_id: str = ""
    entity_ids: list = field(default_factory=list)
    axis_id: str = ""

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        if not self.entity_ids:
            raise CommandError("Choose the sketch entities to mirror.")

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": _sketch(document, self.sketch_id).sketch.mirror(self.entity_ids, self.axis_id)}


@register_command
@dataclass
class TrimSketch(Command):
    """Cut away the piece of a line, arc or circle around (x, y) between its crossings."""

    name = "sketch_trim"
    label = "Trim"
    sketch_id: str = ""
    entity_id: str = ""
    x: float = 0.0
    y: float = 0.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": _sketch(document, self.sketch_id).sketch.trim(self.entity_id, self.x, self.y)}


@register_command
@dataclass
class ExtendSketch(Command):
    """Lengthen a line from its end `end` (or its free end) to the next geometry ahead."""

    name = "sketch_extend"
    label = "Extend"
    sketch_id: str = ""
    line_id: str = ""
    end: str = ""

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"point_id": _sketch(document, self.sketch_id).sketch.extend(self.line_id, self.end)}


@register_command
@dataclass
class AddPolygon(Command):
    """Regular polygon from its centre and one corner."""

    name = "sketch_add_polygon"
    label = "Add polygon"
    sketch_id: str = ""
    cx: float = 0.0
    cy: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    sides: int = 6

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": _sketch(document, self.sketch_id).sketch.add_polygon(
            self.cx, self.cy, self.vx, self.vy, self.sides)}


@register_command
@dataclass
class AddSlot(Command):
    """Straight slot between two centre points, of the given width."""

    name = "sketch_add_slot"
    label = "Add slot"
    sketch_id: str = ""
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    width: float = 1.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": _sketch(document, self.sketch_id).sketch.add_slot(
            self.x1, self.y1, self.x2, self.y2, self.width)}


@register_command
@dataclass
class FilletCorner(Command):
    """Round a sketch corner where two lines meet."""

    name = "sketch_fillet_corner"
    label = "Fillet corner"
    sketch_id: str = ""
    point_id: str = ""
    radius: float = 1.0

    def validate(self, document) -> None:
        if self.point_id not in _sketch(document, self.sketch_id).sketch.points:
            raise CommandError(f"There is no point '{self.point_id}' in this sketch.")

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"entity_ids": [_sketch(document, self.sketch_id).sketch.fillet_corner(self.point_id, self.radius)]}


@register_command
@dataclass
class ImportDxf(Command):
    """Add the lines, arcs, circles and polylines of a DXF file to a sketch (mm; inch converted)."""

    name = "sketch_import_dxf"
    label = "Import DXF"
    sketch_id: str = ""
    path: str = ""

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        if not os.path.isfile(self.path):
            raise CommandError(f"File not found: {self.path}")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.exchange.dxf import add_entities_to_sketch, read_dxf
        data = read_dxf(self.path)
        if not data["entities"]:
            raise CommandError(f"'{os.path.basename(self.path)}' has no lines, arcs or circles to import.")
        result = add_entities_to_sketch(_sketch(document, self.sketch_id).sketch, data["entities"])
        result["skipped"] = data["skipped"]
        return result


@register_command
@dataclass
class OffsetSketch(Command):
    """Add an offset copy of every closed loop of a sketch: positive distance makes each
    loop bigger, negative smaller. Corners "round" or "sharp". Construction geometry is skipped."""

    name = "sketch_offset"
    label = "Offset sketch loops"
    sketch_id: str = ""
    distance: float = 1.0
    join: str = "round"

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        if not isinstance(self.distance, (int, float)) or abs(self.distance) < 1e-9:
            raise CommandError("The offset distance must be a non-zero number.")
        if self.join not in ("round", "sharp"):
            raise CommandError("Corners must be round or sharp.")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.cam.profile import path_entities, plan
        from forgecad.exchange.dxf import add_entities_to_sketch, sketch_entities
        sketch = _sketch(document, self.sketch_id).sketch
        try:
            contours, _notes = plan(sketch_entities(sketch))
        except ForgeCadError as exc:
            raise CommandError("The sketch has nothing to offset.") from exc
        loops = [c for c in contours if c.closed]
        if not loops:
            raise CommandError("The sketch has no closed loops to offset.")
        new = []
        for loop in loops:
            moved = kernel.offset_contour(path_entities(loop.path), float(self.distance), self.join)
            if not moved:
                raise CommandError(f"A loop is too small to shrink by {abs(self.distance):g} mm.")
            new += moved
        result = add_entities_to_sketch(sketch, new)
        result["loops"] = len(loops)
        return result


@register_command
@dataclass
class MoveSketchPoint(Command):
    name = "sketch_move_point"
    label = "Move sketch point"
    sketch_id: str = ""
    point_id: str = ""
    x: float = 0.0
    y: float = 0.0

    def validate(self, document) -> None:
        if self.point_id not in _sketch(document, self.sketch_id).sketch.points:
            raise CommandError(f"There is no point '{self.point_id}' in this sketch.")

    def apply(self, document, kernel) -> dict[str, Any]:
        _sketch(document, self.sketch_id).sketch.move_point(self.point_id, self.x, self.y)
        return {}


@register_command
@dataclass
class SetCircleRadius(Command):
    name = "sketch_set_circle_radius"
    label = "Change circle size"
    sketch_id: str = ""
    circle_id: str = ""
    radius: float = 1.0

    def validate(self, document) -> None:
        if self.circle_id not in _sketch(document, self.sketch_id).sketch.circles:
            raise CommandError(f"There is no circle '{self.circle_id}' in this sketch.")

    def apply(self, document, kernel) -> dict[str, Any]:
        _sketch(document, self.sketch_id).sketch.set_circle_radius(self.circle_id, self.radius)
        return {}


@register_command
@dataclass
class AddConstraint(Command):
    """Add a geometric constraint or a dimension. See sketch/constraints.py for types.
    A dimension without a value keeps the current size."""

    name = "sketch_add_constraint"
    label = "Add constraint"
    sketch_id: str = ""
    type: str = ""
    refs: list[str] = field(default_factory=list)
    value: float | None = None

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        if not isinstance(self.refs, list) or not all(isinstance(r, str) for r in self.refs):
            raise CommandError("'refs' must be a list of sketch ids.")

    def apply(self, document, kernel) -> dict[str, Any]:
        cid = _sketch(document, self.sketch_id).sketch.add_constraint(self.type, self.refs, self.value)
        return {"constraint_id": cid}


@register_command
@dataclass
class SetConstraintValue(Command):
    name = "sketch_set_constraint_value"
    label = "Change dimension"
    sketch_id: str = ""
    constraint_id: str = ""
    value: float = 0.0

    def validate(self, document) -> None:
        if self.constraint_id not in _sketch(document, self.sketch_id).sketch.constraints:
            raise CommandError(f"There is no constraint '{self.constraint_id}' in this sketch.")

    def apply(self, document, kernel) -> dict[str, Any]:
        _sketch(document, self.sketch_id).sketch.set_constraint_value(self.constraint_id, self.value)
        return {}


@register_command
@dataclass
class RemoveSketchEntities(Command):
    name = "sketch_remove_entities"
    label = "Delete sketch geometry"
    sketch_id: str = ""
    entity_ids: list[str] = field(default_factory=list)

    def validate(self, document) -> None:
        sk = _sketch(document, self.sketch_id).sketch
        missing = [e for e in self.entity_ids if e not in sk.entity_ids()]
        if missing or not self.entity_ids:
            raise CommandError("Nothing to delete: " + (", ".join(missing) + " not found." if missing
                                                        else "no geometry selected."))

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"removed": _sketch(document, self.sketch_id).sketch.remove(self.entity_ids)}


def _check_target(document, operation: str, target: str) -> None:
    if operation not in ("new", "add", "cut"):
        raise CommandError("The operation must be new, add or cut.")
    if operation == "new":
        return
    if target not in {f.id for f in document.bodies()}:
        raise CommandError(f"'{target}' is not a current body in this document.")


@register_command
@dataclass
class CreateExtrude(Command):
    """Extrude a sketch. operation: "new" body, "add" to target body, "cut" from target body."""

    name = "create_extrude"
    label = "Extrude"
    sketch_id: str = ""
    distance: float = 10.0
    reversed: bool = False
    symmetric: bool = False
    operation: str = "new"
    target: str = ""
    distance2: float = 0.0
    through_all: bool = False

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        _check_target(document, self.operation, self.target)

    def apply(self, document, kernel) -> dict[str, Any]:
        base = {"new": "Extrude", "add": "Extrude", "cut": "Cut"}[self.operation]
        feature = create_feature(
            "extrude", document.new_feature_id(), document.unique_name(base),
            {"sketch": self.sketch_id, "distance": self.distance,
             "reversed": self.reversed, "symmetric": self.symmetric,
             "distance2": self.distance2, "through_all": bool(self.through_all),
             "operation": self.operation, "target": self.target if self.operation != "new" else ""})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateRevolve(Command):
    """Revolve a sketch about "X", "Y" (sketch axes) or a line id in the sketch."""

    name = "create_revolve"
    label = "Revolve"
    sketch_id: str = ""
    axis: str = "Y"
    angle: float = 360.0
    reversed: bool = False
    operation: str = "new"
    target: str = ""

    def validate(self, document) -> None:
        sk = _sketch(document, self.sketch_id).sketch
        if self.axis not in ("X", "Y") and self.axis not in sk.lines:
            raise CommandError("The axis must be X, Y or a line in the sketch.")
        _check_target(document, self.operation, self.target)

    def apply(self, document, kernel) -> dict[str, Any]:
        base = "Revolved cut" if self.operation == "cut" else "Revolve"
        feature = create_feature(
            "revolve", document.new_feature_id(), document.unique_name(base),
            {"sketch": self.sketch_id, "axis": self.axis, "angle": self.angle, "reversed": self.reversed,
             "operation": self.operation, "target": self.target if self.operation != "new" else ""})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateBoolean(Command):
    """operation: "union" | "subtract" | "intersect"; target body and tool bodies by feature id."""

    name = "create_boolean"
    label = "Boolean"
    operation: str = "union"
    target: str = ""
    tools: list[str] = field(default_factory=list)
    keep_tools: bool = False       # keep the tool bodies (e.g. subtract a screw and keep the screw)

    def validate(self, document) -> None:
        current = {f.id for f in document.bodies()}
        if self.operation not in ("union", "subtract", "intersect"):
            raise CommandError("The operation must be union, subtract or intersect.")
        if not isinstance(self.tools, list) or not self.tools:
            raise CommandError("Choose at least one tool body.")
        missing = [b for b in (self.target, *self.tools) if b not in current]
        if missing:
            raise CommandError("Not current bodies: " + ", ".join(map(str, missing)) + ".")

    def apply(self, document, kernel) -> dict[str, Any]:
        base = {"union": "Union", "subtract": "Subtract", "intersect": "Intersect"}[self.operation]
        feature = create_feature("boolean", document.new_feature_id(), document.unique_name(base),
                                 {"operation": self.operation, "target": self.target,
                                  "tools": list(self.tools), "keep_tools": bool(self.keep_tools)})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateFillet(Command):
    """Fillet (or chamfer) edges of a body. `edges` is an edge selector, e.g.
    {"select": "parallel", "axis": "Z"}; see forgecad.kernel.interface.EDGE_SELECTORS."""

    name = "create_fillet"
    label = "Fillet"
    target: str = ""
    size: float = 1.0
    chamfer: bool = False
    edges: dict = field(default_factory=lambda: {"select": "all"})
    size2: float = 0.0
    mode: str = ""

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("fillet", document.new_feature_id(),
                                 document.unique_name("Chamfer" if self.chamfer else "Fillet"),
                                 {"target": self.target, "size": self.size, "chamfer": bool(self.chamfer),
                                  "edges": self.edges, "size2": self.size2, "mode": self.mode})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreatePattern(Command):
    """Linear/circular pattern or mirror of a body, merged with it. See PatternFeature for options."""

    name = "create_pattern"
    label = "Pattern"
    target: str = ""
    kind: str = "linear"
    options: dict = field(default_factory=dict)

    def validate(self, document) -> None:
        bodies = {f.id for f in document.bodies()}
        if self.target not in bodies:
            raise CommandError(f"'{self.target}' is not a current body in this document.")
        cut = (self.options or {}).get("cut_from")
        if cut and cut not in bodies:
            raise CommandError(f"'{cut}' is not a current body to cut the pattern from.")

    def apply(self, document, kernel) -> dict[str, Any]:
        base = {"linear": "Linear pattern", "circular": "Circular pattern", "mirror": "Mirror",
                "fill": "Fill pattern"}.get(self.kind, "Pattern")
        feature = create_feature("pattern", document.new_feature_id(), document.unique_name(base),
                                 {"target": self.target, "kind": self.kind, "options": self.options})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class EditPattern(Command):
    """Change a pattern's options (kind kept unless given): spacing, count, margin..."""

    name = "edit_pattern"
    label = "Edit pattern"
    feature_id: str = ""
    options: dict = field(default_factory=dict)
    kind: str = ""

    def validate(self, document) -> None:
        f = document.require(self.feature_id)
        if f.type_name != "pattern":
            raise CommandError(f"'{f.name}' is not a pattern.")

    def apply(self, document, kernel) -> dict[str, Any]:
        f = document.require(self.feature_id)
        f.set_params({"options": self.options, **({"kind": self.kind} if self.kind else {})})
        return {"feature_id": f.id}


@register_command
@dataclass
class CreateHelicalSweep(Command):
    """Wind a sketch profile along a helix about "X", "Y" (sketch axes) or a line id in the
    sketch: pitch (mm per turn), turns, left-handed, taper (degrees: a conical helix);
    operation new / add / cut."""

    name = "create_helical_sweep"
    label = "Helical sweep"
    sketch_id: str = ""
    axis: str = "Y"
    pitch: float = 5.0
    turns: float = 3.0
    left: bool = False
    taper: float = 0.0
    operation: str = "new"
    target: str = ""

    def validate(self, document) -> None:
        sk = _sketch(document, self.sketch_id).sketch
        if self.axis not in ("X", "Y") and self.axis not in sk.lines:
            raise CommandError("The axis must be X, Y or a line in the sketch.")
        _check_target(document, self.operation, self.target)

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature(
            "helical_sweep", document.new_feature_id(), document.unique_name("Helical sweep"),
            {"sketch": self.sketch_id, "axis": self.axis, "pitch": self.pitch, "turns": self.turns,
             "left": self.left, "operation": self.operation, "target": self.target if self.operation != "new" else "",
             "taper": self.taper})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class ThreadHole(Command):
    """Cut a modeled thread into the bore of the hole picked by one face: size "M3".."M20"
    (ISO coarse) or "custom" with pitch; depth 0 = ISO depth; length 0 = whole bore."""

    name = "thread_hole"
    label = "Thread hole"
    target: str = ""
    face: dict = field(default_factory=lambda: {"select": "cylinder"})
    size: str = "M8"
    pitch: float = 1.25
    depth: float = 0.0
    length: float = 0.0
    left: bool = False

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "size", "pitch", "depth", "length", "left")}
        feature = create_feature("thread_hole", document.new_feature_id(), document.unique_name("Thread"), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class ThreadShaft(ThreadHole):
    """Cut a modeled external thread into the round shaft picked by its outside face, from
    its free end: size from the thread tables (M8, M8x1, 1/4-20 UNC, #10-32 UNF...) or
    "custom" with pitch; depth 0 = ISO depth; length 0 = the whole shaft."""

    name = "thread_shaft"
    label = "External thread"

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "size", "pitch", "depth", "length", "left")}
        feature = create_feature("thread_shaft", document.new_feature_id(), document.unique_name("External thread"),
                                 params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateFastener(Command):
    """Generate a screw, bolt or nut from the fastener tables, as ordinary editable features
    in one step: kind socket_head / hex_head / button_head / flat_head / hex_nut; thread
    from the thread tables (M8, M8x1, 1/4-20 UNC, #10-32 UNF...); length (mm, under the
    head; overall for flat heads); modeled thread or plain; placed with its axis on Z,
    head up, the underside of the head (top for flat heads, bottom for nuts) at x, y, z."""

    name = "create_fastener"
    label = "Fastener"
    kind: str = "socket_head"
    thread: str = "M6"
    length: float = 20.0
    modeled_thread: bool = False
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def validate(self, document) -> None:
        from forgecad.core.fasteners import KINDS, spec
        if self.kind not in KINDS:
            raise CommandError("The fastener is one of: " + ", ".join(KINDS) + ".")
        try:
            s = spec(self.kind, self.thread, self.length)
        except KeyError as exc:
            raise CommandError(str(exc).strip("'\"")) from None
        if self.kind != "hex_nut":
            if not isinstance(self.length, (int, float)) or self.length <= 0:
                raise CommandError("Give the screw's length.")
            if self.kind == "flat_head":
                head = (s["head_d"] - s["major"]) / 2 / math.tan(math.radians(s["angle"] / 2))
                if self.length <= head + s["pitch"]:
                    raise CommandError(f"A flat head screw this size needs to be longer than {head + s['pitch']:.3g} mm.")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.core.fasteners import spec
        s = spec(self.kind, self.thread, self.length)
        ox, oy, z0 = float(self.x), float(self.y), float(self.z)
        r = s["major"] / 2

        from forgecad.features.engine import recompute

        def run(**cmd):                       # each step checked and built before the next uses it
            c = command_from_dict(cmd)
            c.validate(document)
            out = c.apply(document, kernel)
            recompute(document, kernel)
            fid = out.get("feature_id") if isinstance(out, dict) else None
            f = document.find(fid) if fid else None
            if f is not None and f.produces_body and f.result is None:
                raise CommandError(f"Building the fastener failed at {f.name}: {f.message}")
            return out

        def sketch(offset):
            return run(command="create_sketch", plane="XY", offset=offset)["feature_id"]

        def hexagon(sid, across):
            run(command="sketch_add_polygon", sketch_id=sid, cx=ox, cy=oy,
                vx=ox + across / 2 / math.cos(math.radians(30)), vy=oy, sides=6)
        L = float(self.length)
        if self.kind == "hex_nut":
            sid = sketch(z0)
            hexagon(sid, s["across"])
            body = run(command="create_extrude", sketch_id=sid, distance=s["thickness"])["feature_id"]
            from forgecad.core.threads import THREADS
            hole = sketch(z0 + s["thickness"])
            run(command="sketch_add_circle", sketch_id=hole, cx=ox, cy=oy, radius=THREADS[self.thread]["tap_drill"] / 2)
            body = run(command="create_extrude", sketch_id=hole, distance=s["thickness"], reversed=True,
                       operation="cut", target=body, through_all=True)["feature_id"]
            if self.modeled_thread:
                body = run(command="thread_hole", target=body, size=self.thread,
                           face={"select": "cylinder", "radius": round(THREADS[self.thread]["tap_drill"] / 2, 6)}
                           )["feature_id"]
        elif self.kind == "flat_head":
            prof = run(command="create_sketch", plane="XZ", offset=-oy)["feature_id"]
            R = s["head_d"] / 2
            h = (R - r) / math.tan(math.radians(s["angle"] / 2))
            pts = [(ox, z0), (ox + R, z0), (ox + r, z0 - h), (ox + r, z0 - L), (ox, z0 - L)]
            for a, b in zip(pts, pts[1:] + pts[:1]):
                run(command="sketch_add_line", sketch_id=prof, x1=a[0], y1=a[1], x2=b[0], y2=b[1])
            axis = next(lid for lid, ln in document.find(prof).sketch.lines.items()
                        if abs(document.find(prof).sketch.points[ln.p1].x - ox) < 1e-9
                        and abs(document.find(prof).sketch.points[ln.p2].x - ox) < 1e-9)
            body = run(command="create_revolve", sketch_id=prof, axis=axis)["feature_id"]
            top = z0
        else:
            shank = sketch(z0)
            run(command="sketch_add_circle", sketch_id=shank, cx=ox, cy=oy, radius=r)
            body = run(command="create_extrude", sketch_id=shank, distance=L, reversed=True)["feature_id"]
            head = sketch(z0)
            if self.kind == "hex_head":
                hexagon(head, s["across"])
            else:
                run(command="sketch_add_circle", sketch_id=head, cx=ox, cy=oy, radius=s["head_d"] / 2)
            body = run(command="create_extrude", sketch_id=head, distance=s["head_h"], operation="add",
                       target=body)["feature_id"]
            top = z0 + s["head_h"]
            if self.kind == "button_head":
                body = run(command="create_fillet", target=body,
                           size=min(0.8 * s["head_h"], 0.45 * s["head_d"]),
                           edges={"select": "at", "axis": "Z", "value": top})["feature_id"]
        if self.kind in ("socket_head", "button_head", "flat_head"):
            sock = sketch(top)
            hexagon(sock, s["socket"])
            body = run(command="create_extrude", sketch_id=sock, distance=s["socket_depth"], reversed=True,
                       operation="cut", target=body)["feature_id"]
        if self.kind != "hex_nut":
            body = run(command="create_fillet", target=body, size=round(0.5 * s["pitch"], 4), chamfer=True,
                       edges={"select": "at", "axis": "Z", "value": z0 - L})["feature_id"]
            if self.modeled_thread:
                body = run(command="thread_shaft", target=body, size=self.thread, length=s["thread_length"],
                           face={"select": "cylinder", "radius": round(r, 6)})["feature_id"]
        f = document.find(body)
        f.name = document.unique_name(s["callout"].replace(" ", "") + " ")
        return {"feature_id": body, "callout": s["callout"], "spec": s}


@register_command
@dataclass
class CreateText(Command):
    """Engrave (operation "cut") or raise ("add") text on the flat face `face` of body
    `target`: text, font (system font name, blank = default), height (capital letters, mm),
    depth (mm), u / v (mm from the face's centre along its X / Y), angle, align, bold."""

    name = "create_text"
    label = "Text"
    target: str = ""
    face: dict = field(default_factory=lambda: {"select": "plane", "normal": "Z"})
    text: str = "TEXT"
    font: str = ""
    height: float = 5.0
    depth: float = 0.5
    u: float = 0.0
    v: float = 0.0
    angle: float = 0.0
    operation: str = "cut"
    align: str = "center"
    bold: bool = False

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "text", "font", "height", "depth", "u", "v",
                                                "angle", "operation", "align", "bold")}
        feature = create_feature("text", document.new_feature_id(),
                                 document.unique_name("Engraving" if self.operation == "cut" else "Raised text"),
                                 params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class InsertPart(Command):
    """Insert the bodies of another ForgeCAD part (.fcad) into this document as one body,
    moved by dx, dy, dz after turning `angle` degrees about `axis` (X/Y/Z) through the
    origin, ready to subtract (keep_tools) or join."""

    name = "insert_part"
    label = "Insert part"
    path: str = ""
    dx: float = 0.0
    dy: float = 0.0
    dz: float = 0.0
    axis: str = "Z"
    angle: float = 0.0

    def validate(self, document) -> None:
        if not self.path.lower().endswith(".fcad"):
            raise CommandError("Insert Part takes a ForgeCAD part (.fcad); use Import for STEP, IGES or STL.")
        if not os.path.isfile(self.path):
            raise CommandError(f"File not found: {self.path}")
        if self.axis not in ("X", "Y", "Z"):
            raise CommandError("The turning axis is X, Y or Z.")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.document.session import Session
        other = Session.open(self.path, kernel)
        shapes = [b.result for b in other.document.valid_bodies()]
        if not shapes:
            raise CommandError(f"'{os.path.basename(self.path)}' has no valid body to insert.")
        shape = shapes[0] if len(shapes) == 1 else kernel.compound(shapes)
        if self.angle:
            shape = kernel.transform(shape, "rotate", {"axis": self.axis, "angle": float(self.angle)})
        if self.dx or self.dy or self.dz:
            shape = kernel.transform(shape, "translate", {"dx": float(self.dx), "dy": float(self.dy),
                                                          "dz": float(self.dz)})
        name = os.path.splitext(os.path.basename(self.path))[0]
        feature = create_feature("imported_body", document.new_feature_id(), document.unique_name(name + " "),
                                 {"source": os.path.basename(self.path), "brep": kernel.serialize(shape),
                                  "report": f"Inserted from {os.path.basename(self.path)}."})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class EditCut(Command):
    """Edit a straight-walled cut (square pocket, slot...) picked by one wall or its floor:
    move (dx, dy, dz), grow every wall, grow_length / grow_width at each end or side,
    depth (0 = keep; the whole thickness = through)."""

    name = "edit_cut"
    label = "Edit cut"
    target: str = ""
    face: dict = field(default_factory=lambda: {"select": "plane", "normal": "X"})
    dx: float = 0.0
    dy: float = 0.0
    dz: float = 0.0
    grow: float = 0.0
    grow_length: float = 0.0
    grow_width: float = 0.0
    depth: float = 0.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "dx", "dy", "dz", "grow", "grow_length",
                                                "grow_width", "depth")}
        feature = create_feature("edit_cut", document.new_feature_id(), document.unique_name("Edit cut"), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class ResizeRound(Command):
    """Resize an existing fillet (whole tangent chain) or chamfer picked by one face:
    size = radius or chamfer distance (0 = sharp), second = chamfer's other leg,
    end_size = variable fillet's end radius."""

    name = "resize_round"
    label = "Resize fillet/chamfer"
    target: str = ""
    face: dict = field(default_factory=lambda: {"select": "cylinder"})
    size: float = 1.0
    chamfer: bool = False
    second: float = 0.0
    end_size: float = 0.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "size", "chamfer", "second", "end_size")}
        name = "Resize chamfer" if self.chamfer else "Resize fillet"
        feature = create_feature("resize_round", document.new_feature_id(), document.unique_name(name), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateStretch(Command):
    """Stretch: the selected faces move rigidly (dx, dy, dz mm; rx, ry, rz degrees) and the
    faces joining them to the rest stretch over a band (0 = automatic)."""

    name = "create_stretch"
    label = "Stretch"
    target: str = ""
    faces: dict = field(default_factory=lambda: {"select": "plane", "normal": "X"})
    dx: float = 0.0
    dy: float = 0.0
    dz: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    rz: float = 0.0
    band: float = 0.0
    continuity: str = "G1"
    rules: list = field(default_factory=list)     # live rules: "coplanar", "concentric"

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "faces", "dx", "dy", "dz", "rx", "ry", "rz", "band",
                                                "continuity", "rules")}
        feature = create_feature("stretch", document.new_feature_id(), document.unique_name("Stretch"), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class EditHole(Command):
    """Change an existing hole found from any one of its faces: diameter, through/blind
    depth, head (none / counterbore / countersink). Zero or "keep" leaves a value."""

    name = "edit_hole"
    label = "Edit hole"
    target: str = ""
    face: dict = field(default_factory=lambda: {"select": "cylinder"})
    diameter: float = 0.0
    depth: float = 0.0
    through: str = "keep"
    head: str = "keep"
    head_diameter: float = 0.0
    head_depth: float = 0.0
    head_angle: float = 90.0
    all_equal: bool = False       # live rule: every hole with the same wall radius changes too

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "diameter", "depth", "through", "head",
                                                "head_diameter", "head_depth", "head_angle", "all_equal")}
        feature = create_feature("edit_hole", document.new_feature_id(),
                                 document.unique_name("Edit holes" if self.all_equal else "Edit hole"), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class EditHolePattern(Command):
    """Respace or resize the pattern of holes (bolt circle, row, grid) that the hole
    wall `face` belongs to. pattern: circle / row / grid; zero keeps a value."""

    name = "edit_hole_pattern"
    label = "Edit hole pattern"
    target: str = ""
    face: dict = field(default_factory=lambda: {"select": "cylinder"})
    pattern: str = "circle"
    bolt_diameter: float = 0.0
    rotate: float = 0.0
    spacing: float = 0.0
    spacing2: float = 0.0
    diameter: float = 0.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {k: getattr(self, k) for k in ("target", "face", "pattern", "bolt_diameter", "rotate", "spacing",
                                                "spacing2", "diameter")}
        feature = create_feature("edit_hole_pattern", document.new_feature_id(),
                                 document.unique_name("Edit hole pattern"), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateScaleBody(Command):
    """Scale a body uniformly about the origin by `factor`."""

    name = "create_scale_body"
    label = "Scale body"
    target: str = ""
    factor: float = 1.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("scale_body", document.new_feature_id(), document.unique_name("Scale"),
                                 {"target": self.target, "factor": self.factor})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreatePlaneCut(Command):
    """Cut a body with plane XY / XZ / YZ (moved `offset` mm along its normal) and keep
    the part "above" or "below" it."""

    name = "create_plane_cut"
    label = "Cut with plane"
    target: str = ""
    plane: str = "XY"
    offset: float = 0.0
    keep: str = "below"

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("plane_cut", document.new_feature_id(), document.unique_name("Plane cut"),
                                 {"target": self.target, "plane": self.plane, "offset": self.offset,
                                  "keep": self.keep})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateDimension(Command):
    """A driving dimension on a body: "distance" between two parallel flat faces (the
    first moves) or "radius" of a hole or boss, held at `value` mm."""

    name = "create_dimension"
    label = "Driving dimension"
    target: str = ""
    kind: str = "distance"
    faces: list = field(default_factory=list)
    value: float = 1.0
    rules: list = field(default_factory=list)

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {"target": self.target, "kind": self.kind, "faces": self.faces, "value": self.value}
        if self.rules:
            params["rules"] = list(self.rules)
        base = "Distance" if self.kind == "distance" else "Radius"
        feature = create_feature("dimension", document.new_feature_id(), document.unique_name(base), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateThinExtrude(Command):
    """A wall `thickness` thick along a sketch's lines and arcs ("mid", "left" or
    "right" of them), extruded like create_extrude."""

    name = "create_thin_extrude"
    label = "Thin wall"
    sketch_id: str = ""
    thickness: float = 2.0
    side: str = "mid"
    distance: float = 10.0
    reversed: bool = False
    symmetric: bool = False
    operation: str = "new"
    target: str = ""

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        _check_target(document, self.operation, self.target)

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature(
            "thin_extrude", document.new_feature_id(), document.unique_name("Thin wall"),
            {"sketch": self.sketch_id, "thickness": self.thickness, "side": self.side, "distance": self.distance,
             "reversed": self.reversed, "symmetric": self.symmetric, "operation": self.operation,
             "target": self.target if self.operation != "new" else ""})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateRib(Command):
    """A rib from the open line(s) of a sketch on a plane through the body."""

    name = "create_rib"
    label = "Rib"
    sketch_id: str = ""
    target: str = ""
    thickness: float = 3.0

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("rib", document.new_feature_id(), document.unique_name("Rib"),
                                 {"sketch": self.sketch_id, "target": self.target, "thickness": self.thickness})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateMeshToFeatures(Command):
    """Rebuild the facet strips of a mesh-made body (STL) as true holes, bosses and rounds."""

    name = "mesh_to_features"
    label = "Mesh to features"
    target: str = ""
    tolerance: float = 0.01

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("mesh_to_features", document.new_feature_id(),
                                 document.unique_name("Mesh to features"),
                                 {"target": self.target, "tolerance": self.tolerance})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateMergeFaces(Command):
    """Join faces of a body that lie on one surface but are split (imported or fused parts)."""

    name = "merge_faces"
    label = "Clean up faces"
    target: str = ""

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        body = document.find(self.target)
        if body is not None and body.result is not None and kernel.merge_faces(body.result)[1] <= 0:
            raise CommandError("No split faces to join: every face of this body already stands on its own surface.")
        feature = create_feature("merge_faces", document.new_feature_id(), document.unique_name("Clean faces"),
                                 {"target": self.target})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateMoveBody(Command):
    """Move and/or rotate a body: rotate `angle` degrees about `axis` (X/Y/Z through the
    origin), then translate by dx, dy, dz (mm)."""

    name = "create_move_body"
    label = "Move body"
    target: str = ""
    dx: float = 0.0
    dy: float = 0.0
    dz: float = 0.0
    axis: str = "Z"
    angle: float = 0.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("move_body", document.new_feature_id(), document.unique_name("Move"),
                                 {"target": self.target, "dx": self.dx, "dy": self.dy, "dz": self.dz,
                                  "axis": self.axis, "angle": self.angle})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateHole(Command):
    """Holes at the circle centres of a sketch, cut into a body.

    Give a metric `size` (e.g. "M6") with `purpose` "clearance" (and `fit`
    close/normal/loose) or "tapped" to take diameters from the built-in table,
    and/or give diameters explicitly (explicit values win). depth 0 = through all.
    """

    name = "create_hole"
    label = "Hole"
    sketch_id: str = ""
    target: str = ""
    kind: str = "simple"
    size: str = ""
    purpose: str = "clearance"
    fit: str = "normal"
    depth: float = 0.0
    reversed: bool = False
    diameter: float | None = None
    counterbore_diameter: float | None = None
    counterbore_depth: float | None = None
    countersink_diameter: float | None = None
    countersink_angle: float | None = None

    def validate(self, document) -> None:
        from forgecad.features.hole_standards import FITS, INCH, METRIC
        _sketch(document, self.sketch_id)
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")
        if self.size and self.size not in METRIC and self.size not in INCH:
            raise CommandError(f"Unknown size '{self.size}'. Available: {', '.join([*METRIC, *INCH])}.")
        if self.purpose not in ("clearance", "tapped") or self.fit not in FITS:
            raise CommandError("purpose must be clearance or tapped; fit close, normal or loose.")
        if not self.size and self.diameter is None:
            raise CommandError("Give a standard size (e.g. M6) or a diameter.")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.features.hole_standards import hole_defaults
        params: dict[str, Any] = {"sketch": self.sketch_id, "target": self.target, "kind": self.kind,
                                  "depth": self.depth, "reversed": self.reversed}
        if self.size:
            d = hole_defaults(self.size, self.purpose, self.fit)
            params.update({k: d[k] for k in ("diameter", "counterbore_diameter", "counterbore_depth",
                                             "countersink_diameter", "countersink_angle")})
            params["label"] = (f"{self.size} {self.purpose}" + (f" ({self.fit})" if self.purpose == "clearance" else ""))
        for k in ("diameter", "counterbore_diameter", "counterbore_depth", "countersink_diameter",
                  "countersink_angle"):
            if getattr(self, k) is not None:
                params[k] = getattr(self, k)
        feature = create_feature("hole", document.new_feature_id(), document.unique_name("Hole"), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreatePushPull(Command):
    """Move flat faces chosen by a face rule (see kernel.interface.FACE_SELECTORS)."""

    name = "create_push_pull"
    label = "Push/pull"
    target: str = ""
    faces: dict = field(default_factory=lambda: {"select": "plane", "normal": "Z"})
    distance: float = 1.0
    up_to: dict | None = None     # face rule for one target face: move the faces until they reach it
    symmetric: bool = False       # also move the picked face's mirror twin across the nearest origin plane
    rules: list = field(default_factory=list)   # live rules: "coplanar", "equal_radius"

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        params = {"target": self.target, "faces": self.faces, "distance": self.distance}
        if self.up_to:
            params["up_to"] = self.up_to
        if self.symmetric:
            params["symmetric"] = True
        if self.rules:
            params["rules"] = list(self.rules)
        name = "Push/pull to face" if self.up_to else ("Symmetric push/pull" if self.symmetric else "Push/pull")
        feature = create_feature("push_pull", document.new_feature_id(), document.unique_name(name), params)
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateRemoveFaces(Command):
    """Delete faces chosen by a face rule, e.g. every hole of one radius, and heal the gap."""

    name = "create_remove_faces"
    label = "Remove faces"
    target: str = ""
    faces: dict = field(default_factory=lambda: {"select": "cylinder"})

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("remove_faces", document.new_feature_id(), document.unique_name("Remove"),
                                 {"target": self.target, "faces": self.faces})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateShell(Command):
    """Hollow a body; `faces` (face rule) are left open, e.g. the top face."""

    name = "create_shell"
    label = "Shell"
    target: str = ""
    faces: dict = field(default_factory=lambda: {"select": "plane", "normal": "Z"})
    thickness: float = 2.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("shell", document.new_feature_id(), document.unique_name("Shell"),
                                 {"target": self.target, "faces": self.faces, "thickness": self.thickness})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateLoft(Command):
    """Loft through the profiles of two or more sketches (in order)."""

    name = "create_loft"
    label = "Loft"
    sketches: list[str] = field(default_factory=list)
    ruled: bool = False
    operation: str = "new"
    target: str = ""

    def validate(self, document) -> None:
        if not isinstance(self.sketches, list) or len(self.sketches) < 2:
            raise CommandError("Choose at least two sketches to loft.")
        for sid in self.sketches:
            _sketch(document, sid)
        _check_target(document, self.operation, self.target)

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("loft", document.new_feature_id(), document.unique_name("Loft"),
                                 {"sketches": list(self.sketches), "ruled": bool(self.ruled),
                                  "operation": self.operation, "target": self.target if self.operation != "new" else ""})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateDraft(Command):
    """Draft faces (face rule) by `angle` degrees about the plane pull = neutral."""

    name = "create_draft"
    label = "Draft"
    target: str = ""
    faces: dict = field(default_factory=lambda: {"select": "plane", "normal": "X"})
    angle: float = 3.0
    pull: str = "Z"
    neutral: float = 0.0

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("draft", document.new_feature_id(), document.unique_name("Draft"),
                                 {"target": self.target, "faces": self.faces, "angle": self.angle,
                                  "pull": self.pull, "neutral": self.neutral})
        document.add_feature(feature)
        return {"feature_id": feature.id}


@register_command
@dataclass
class CreateSweep(Command):
    """Sweep the profile sketch along the path sketch (a chain of lines and arcs)."""

    name = "create_sweep"
    label = "Sweep"
    profile: str = ""
    path: str = ""
    operation: str = "new"
    target: str = ""

    def validate(self, document) -> None:
        _sketch(document, self.profile)
        _sketch(document, self.path)
        _check_target(document, self.operation, self.target)

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("sweep", document.new_feature_id(), document.unique_name("Sweep"),
                                 {"profile": self.profile, "path": self.path, "operation": self.operation,
                                  "target": self.target if self.operation != "new" else ""})
        document.add_feature(feature)
        return {"feature_id": feature.id}


def parse_colour(text) -> tuple[float, float, float] | None:
    """'#RRGGBB' (or None / '' to clear) as r, g, b in 0..1."""
    if text in (None, ""):
        return None
    import re
    if not isinstance(text, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", text):
        raise CommandError("A colour is written #RRGGBB, for example #C0C0C0.")
    return tuple(int(text[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


@register_command
@dataclass
class SetBodyColour(Command):
    """Give a body a colour (#RRGGBB; empty to clear). Kept in STEP files."""

    name = "set_body_colour"
    label = "Set body colour"
    target: str = ""
    colour: str = ""

    def validate(self, document) -> None:
        if self.target not in {f.id for f in document.bodies()}:
            raise CommandError(f"'{self.target}' is not a current body in this document.")
        parse_colour(self.colour)

    def apply(self, document, kernel) -> dict[str, Any]:
        colours = dict(document.properties.get("colours", {}))
        if self.colour:
            colours[self.target] = self.colour.upper()
        else:
            colours.pop(self.target, None)
        document.properties["colours"] = colours
        return {}


@register_command
@dataclass
class SetExportSet(Command):
    """Remember which formats File > Export Set writes, where, and whether it runs on every save."""

    name = "set_export_set"
    label = "Set export set"
    formats: list = field(default_factory=lambda: ["step", "iges", "stl"])
    folder: str = ""
    on_save: bool = False
    backup: bool = True
    keep: int = 10
    quality: str = "fine"
    unit: str = ""

    def _settings(self):
        from forgecad.exchange.publish import PublishSettings
        from forgecad.core.errors import ExchangeError
        try:
            return PublishSettings(list(self.formats), self.folder, bool(self.on_save), bool(self.backup),
                                   int(self.keep), self.quality, self.unit).check()
        except ExchangeError as exc:
            raise CommandError(str(exc)) from exc

    def validate(self, document) -> None:
        self._settings()

    def apply(self, document, kernel) -> dict[str, Any]:
        document.properties["publish"] = self._settings().to_dict()
        return {}


@register_command
@dataclass
class SetMaterial(Command):
    """Set the document material (used for mass)."""

    name = "set_material"
    label = "Set material"
    material: str = "Aluminium 6061"

    def validate(self, document) -> None:
        from forgecad.core.materials import MATERIALS
        if self.material not in MATERIALS:
            raise CommandError(f"Unknown material '{self.material}'. Choose one of: {', '.join(MATERIALS)}.")

    def apply(self, document, kernel) -> dict[str, Any]:
        document.properties["material"] = self.material
        return {}


@register_command
@dataclass
class SetConstruction(Command):
    """Mark sketch geometry as construction (reference only, not part of profiles) or back."""

    name = "sketch_set_construction"
    label = "Toggle construction"
    sketch_id: str = ""
    entity_ids: list[str] = field(default_factory=list)
    construction: bool = True

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        _sketch(document, self.sketch_id).sketch.set_construction(self.entity_ids, bool(self.construction))
        return {}


@register_command
@dataclass
class SetFeatureParams(Command):
    name = "set_feature_params"
    label = "Edit feature"
    feature_id: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def validate(self, document) -> None:
        feature = document.require(self.feature_id)
        allowed = {spec.name for spec in feature.param_specs()}
        unknown = set(self.params) - allowed
        if unknown:
            raise CommandError(f"'{feature.name}' has no editable parameter named "
                               + ", ".join(sorted(unknown)) + ".")

    def apply(self, document, kernel) -> dict[str, Any]:
        document.require(self.feature_id).set_params(self.params)
        return {"feature_id": self.feature_id}


@register_command
@dataclass
class SetSuppressed(Command):
    name = "set_suppressed"
    label = "Suppress / unsuppress"
    feature_id: str = ""
    suppressed: bool = True

    def validate(self, document) -> None:
        document.require(self.feature_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        document.require(self.feature_id).suppressed = bool(self.suppressed)
        return {"feature_id": self.feature_id}


@register_command
@dataclass
class DeleteFeature(Command):
    name = "delete_feature"
    label = "Delete feature"
    feature_id: str = ""

    def validate(self, document) -> None:
        feature = document.require(self.feature_id)
        users = document.dependents(self.feature_id)
        if users:
            raise CommandError(f"'{feature.name}' is used by "
                               + ", ".join(f"'{u.name}'" for u in users) + ". Delete those first.")

    def apply(self, document, kernel) -> dict[str, Any]:
        document.remove_feature(self.feature_id)
        return {}


@register_command
@dataclass
class ImportFile(Command):
    """Read a STEP or IGES file, diagnose and if needed repair it, and add it as a body.

    heal: "auto" | "always" | "never"; tolerance: largest gap (mm) closed when sewing.
    """

    name = "import_file"
    label = "Import"
    path: str = ""
    heal: str = "auto"
    tolerance: float = 0.01
    merge: bool = True
    split: bool = False        # STEP: one body per solid, keeping each part's name and colour

    def validate(self, document) -> None:
        from forgecad.exchange.importer import FORMATS, HEAL_POLICIES
        if os.path.splitext(self.path)[1].lower() not in FORMATS:
            raise CommandError(f"'{os.path.basename(self.path)}' is not a supported file (STEP, IGES, "
                               "STL, or a native CAD format through cadmpeg).")
        if self.heal not in HEAL_POLICIES:
            raise CommandError(f"Unknown repair policy '{self.heal}'. Use auto, always or never.")
        if isinstance(self.tolerance, bool) or not isinstance(self.tolerance, (int, float)) \
                or not 0 < self.tolerance <= 1.0:
            raise CommandError("The repair tolerance must be between 0 and 1 mm.")
        if not os.path.isfile(self.path):
            raise CommandError(f"File not found: {self.path}")

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.exchange.importer import import_geometry
        shape, report = import_geometry(kernel, self.path, self.heal, float(self.tolerance), bool(self.merge))
        if self.split:
            parts = _split_parts(kernel, self.path, shape)
            if len(parts) > 1:
                ids = []
                colours = dict(document.properties.get("colours", {}))
                for name, solid, colour in parts:
                    taken = {x.name for x in document.features}
                    label = name if name and name not in taken else document.unique_name(name or "Import")
                    f = create_feature("imported_body", document.new_feature_id(), label,
                                       {"source": os.path.basename(self.path), "brep": kernel.serialize(solid),
                                        "report": report.text()})
                    document.add_feature(f)
                    ids.append(f.id)
                    if colour:
                        colours[f.id] = colour
                document.properties["colours"] = colours
                return {"feature_id": ids[-1], "feature_ids": ids, "healed": report.healed,
                        "report": report.text() + f"\nSplit into {len(ids)} bodies, named as in the file.",
                        "colour": ""}
        feature = create_feature(
            "imported_body", document.new_feature_id(), document.unique_name("Import"),
            {"source": os.path.basename(self.path), "brep": kernel.serialize(shape),
             "report": report.text()})
        document.add_feature(feature)
        colour = _file_colour(kernel, self.path)
        if colour:
            colours = dict(document.properties.get("colours", {}))
            colours[feature.id] = colour
            document.properties["colours"] = colours
        return {"feature_id": feature.id, "healed": report.healed, "report": report.text(), "colour": colour}


def _split_parts(kernel, path: str, shape) -> list:
    """[(name, solid, '#RRGGBB' or '')]: the imported shape's solids, each given the name and
    colour of the file's part nearest to it (STEP); plain numbered names otherwise."""
    solids = kernel.solids(shape)
    parts = []
    if os.path.splitext(path)[1].lower() in (".step", ".stp"):
        try:
            parts = kernel.step_parts(path)
        except Exception:                    # names are a nicety; the geometry is already in
            parts = []
    out = []
    base = os.path.splitext(os.path.basename(path))[0]
    for i, solid in enumerate(solids):
        b = kernel.signature(solid).bbox
        c = ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2)
        best = min(parts, key=lambda p: sum((x - y) ** 2 for x, y in zip(p[2], c)), default=None)
        if best is not None and sum((x - y) ** 2 for x, y in zip(best[2], c)) < 1e-4:
            name, colour = best[0], best[1]
        else:
            name, colour = f"{base} {i + 1}", None
        hexc = "#{:02X}{:02X}{:02X}".format(*(round(v * 255) for v in colour)) if colour else ""
        out.append((name, solid, hexc))
    return out


def _file_colour(kernel, path: str) -> str:
    """The colour a STEP file gives its bodies, when they all share one ('#RRGGBB')."""
    if os.path.splitext(path)[1].lower() not in (".step", ".stp"):
        return ""
    try:
        seen = {c for _n, c in kernel.step_appearance(path) if c is not None}
    except Exception:  # appearance is a nicety; the geometry is already in
        return ""
    if len(seen) != 1:
        return ""
    r, g, b = seen.pop()
    return "#{:02X}{:02X}{:02X}".format(*(round(v * 255) for v in (r, g, b)))


@register_command
@dataclass
class ImportStep(ImportFile):
    """Kept for compatibility with scripts written against 0.1.0."""

    name = "import_step"
    label = "Import STEP"


# --- parametric variables ----------------------------------------------------
def _check_variables(table: dict[str, str]) -> None:
    from forgecad.core.expressions import evaluate_all
    try:
        evaluate_all(table)
    except ForgeCadError as exc:
        raise CommandError(str(exc)) from exc


@register_command
@dataclass
class SetVariable(Command):
    """Create or change a named variable, e.g. name='width', expression='40' or 'length/2 + 1in'."""

    name = "set_variable"
    label = "Set variable"
    variable: str = ""
    expression: str = ""

    def validate(self, document) -> None:
        from forgecad.core.expressions import validate_name
        try:
            validate_name(self.variable)
        except ForgeCadError as exc:
            raise CommandError(str(exc)) from exc
        _check_variables({**document.variables, self.variable: str(self.expression)})

    def apply(self, document, kernel) -> dict[str, Any]:
        from forgecad.core.expressions import evaluate_all
        document.variables[self.variable] = str(self.expression)
        return {"variable": self.variable, "value": evaluate_all(document.variables)[self.variable]}


@register_command
@dataclass
class DeleteVariable(Command):
    name = "delete_variable"
    label = "Delete variable"
    variable: str = ""

    def validate(self, document) -> None:
        from forgecad.core.expressions import names_used
        if self.variable not in document.variables:
            raise CommandError(f"There is no variable named '{self.variable}'.")
        users = [n for n, e in document.variables.items() if n != self.variable and self.variable in names_used(e)]
        for fid, params in document.bindings.items():
            for param, expr in params.items():
                if self.variable in names_used(expr):
                    f = document.find(fid)
                    users.append(f"{f.name if f else fid}.{param}")
        if users:
            raise CommandError(f"'{self.variable}' is still used by " + ", ".join(users) + ".")

    def apply(self, document, kernel) -> dict[str, Any]:
        del document.variables[self.variable]
        return {"variable": self.variable}


@register_command
@dataclass
class BindParameter(Command):
    """Drive a feature parameter (or a sketch dimension, param='constraint:<id>') by an
    expression over the variables. An empty expression removes the binding."""

    name = "bind_parameter"
    label = "Bind parameter to expression"
    feature_id: str = ""
    param: str = ""
    expression: str = ""

    def validate(self, document) -> None:
        from forgecad.core.expressions import evaluate, evaluate_all
        feature = document.require(self.feature_id)
        if self.param.startswith("constraint:"):
            cid = self.param.split(":", 1)[1]
            sketch = getattr(feature, "sketch", None)
            if sketch is None or cid not in sketch.constraints or not sketch.constraints[cid].is_dimension:
                raise CommandError(f"'{feature.name}' has no dimension '{cid}'.")
        else:
            numeric = {s.name for s in feature.param_specs() if s.kind in ("length", "angle")}
            if self.param not in numeric:
                raise CommandError(f"'{feature.name}' has no numeric parameter named '{self.param}'.")
        if str(self.expression).strip():
            try:
                evaluate(self.expression, evaluate_all(document.variables))
            except ForgeCadError as exc:
                raise CommandError(str(exc)) from exc

    def apply(self, document, kernel) -> dict[str, Any]:
        params = document.bindings.setdefault(self.feature_id, {})
        if str(self.expression).strip():
            params[self.param] = str(self.expression)
        else:
            params.pop(self.param, None)
            if not params:
                document.bindings.pop(self.feature_id, None)
        return {"feature_id": self.feature_id, "param": self.param}
