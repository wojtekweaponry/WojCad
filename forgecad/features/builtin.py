# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Built-in feature types for Milestone 1: Sketch, Extrude, Imported body."""
from __future__ import annotations

import math
from typing import Any

from forgecad.core.errors import FeatureError, ForgeCadError
from forgecad.features.base import (ComputeContext, Feature, ParamSpec, register_feature,
                                    require_bool, require_number)
from forgecad.kernel.types import STANDARD_PLANES, Plane, Shape
from forgecad.sketch.profiles import extract_regions
from forgecad.sketch.sketch import Sketch

MIN_EXTRUDE = 1e-6  # mm


@register_feature
class SketchFeature(Feature):
    type_name = "sketch"
    display_type = "Sketch"

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.plane_name = "XY"
        self.offset = 0.0
        self.frame: Plane | None = None      # plane "custom": any plane, e.g. a sloped face
        self.ref = ""                         # a reference plane feature the sketch sits on
        self.sketch = Sketch()

    def plane(self) -> Plane:
        """The standard (or custom) plane, moved `offset` mm along its normal."""
        base = self.frame if self.plane_name == "custom" else STANDARD_PLANES[self.plane_name]
        return base.offset(self.offset)

    def dependencies(self) -> list[str]:
        return [self.ref] if self.ref else []

    def set_params(self, params: dict[str, Any]) -> None:
        plane = params.get("plane", self.plane_name)
        frame = self.frame
        ref = params.get("ref", self.ref) or ""
        if not isinstance(ref, str):
            raise FeatureError("A sketch's reference plane must be a feature id.")
        if ref and plane != "custom":
            plane = "custom"
        if plane == "custom" and ref and "frame" not in params and self.frame is None:
            frame = Plane((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))   # set when the plane computes
        elif plane == "custom":
            frame = _check_frame(params.get("frame", _frame_dict(self.frame) if self.frame else None))
        elif plane not in STANDARD_PLANES:
            raise FeatureError(
                f"Unknown sketch plane '{plane}'. Choose one of {', '.join(STANDARD_PLANES)} or custom.")
        else:
            frame = None
        offset = require_number({"offset": params.get("offset", self.offset)}, "offset")
        sketch = Sketch.from_dict(params["sketch"]) if "sketch" in params else self.sketch
        self.plane_name, self.offset, self.sketch, self.frame, self.ref = plane, offset, sketch, frame, ref

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("offset", "Plane offset (mm)", "length")]

    def params_to_dict(self) -> dict[str, Any]:
        out = {"plane": self.plane_name, "offset": self.offset, "sketch": self.sketch.to_dict()}
        if self.frame is not None:
            out["frame"] = _frame_dict(self.frame)
        if self.ref:
            out["ref"] = self.ref
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        if self.ref:
            plane_feature = ctx.feature(self.ref)
            if not isinstance(plane_feature, ReferencePlaneFeature):
                raise FeatureError(f"'{plane_feature.name}' is not a reference plane.")
            if plane_feature.frame is None:
                plane_feature.compute(ctx)            # kept from an earlier recompute: work it out again
            self.frame = plane_feature.frame          # follows the plane when it moves
        return ctx.kernel.wireframe(self.plane(), self.sketch.segments(), self.sketch.circle_tuples(),
                                    self.sketch.arc_tuples())


def _attached(ctx: ComputeContext, feature: Feature, body: Shape, rule: dict, slot: str = "faces") -> dict:
    """The face rule to use on `body` now. When an earlier change has moved the face
    so the rule matches nothing, the face is found again from what it was like last
    time (kind, direction, size, place); `feature.reattached` lists such slots."""
    hints = feature.__dict__.setdefault("_hints", {})
    if ctx.kernel.count_faces(body, rule) == 0 and slot in hints:
        new_rule = ctx.kernel.refind_face(body, hints[slot])
        feature.__dict__.setdefault("reattached", set()).add(slot)
        rule = new_rule
    else:
        feature.__dict__.setdefault("reattached", set()).discard(slot)
    hint = ctx.kernel.face_hint(body, rule)
    if hint is not None:
        hints[slot] = hint
    return rule


def _rules_for(kind: str, rules) -> list[str]:
    """The live rules that mean something for this kind of edit ("offset" or "move")."""
    from forgecad.kernel.interface import RULES_FOR
    return [r for r in rules if r in RULES_FOR[kind]]


def _frame_dict(plane: Plane) -> dict:
    return {"origin": list(plane.origin), "x_dir": list(plane.x_dir), "normal": list(plane.normal)}


def _check_frame(frame) -> Plane:
    """A custom sketch plane: origin, unit X direction and unit normal at right angles."""
    import math
    if not isinstance(frame, dict):
        raise FeatureError("A custom sketch plane needs a frame: origin, x_dir and normal.")
    vecs = []
    for key in ("origin", "x_dir", "normal"):
        v = frame.get(key)
        if (not isinstance(v, (list, tuple)) or len(v) != 3
                or not all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in v)):
            raise FeatureError(f"The sketch frame's {key} must be three numbers.")
        vecs.append(tuple(float(c) for c in v))
    origin, x, n = vecs
    if abs(math.hypot(*x) - 1.0) > 1e-6 or abs(math.hypot(*n) - 1.0) > 1e-6:
        raise FeatureError("The sketch frame's directions must be unit vectors.")
    if abs(sum(a * b for a, b in zip(x, n))) > 1e-6:
        raise FeatureError("The sketch frame's X direction must be square to its normal.")
    return Plane(origin, x, n)


OPERATIONS = (("new", "New body"), ("add", "Add to body"), ("cut", "Cut from body"))
_BOOLEAN_FOR = {"add": "union", "cut": "subtract"}


def _check_operation(merged: dict[str, Any]) -> tuple[str, str]:
    operation = merged.get("operation", "new")
    if operation not in dict(OPERATIONS):
        raise FeatureError("The operation must be new, add or cut.")
    target = merged.get("target", "") or ""
    if not isinstance(target, str):
        raise FeatureError("The target body must be a feature id.")
    if operation != "new" and not target:
        raise FeatureError("Adding or cutting needs a target body.")
    return operation, (target if operation != "new" else "")


def _apply_operation(ctx: ComputeContext, feature: Feature, tool: Shape) -> Shape:
    if feature.operation == "new":
        return tool
    target = ctx.feature(feature.target)
    if not target.produces_body or target.result is None:
        raise FeatureError(f"'{target.name}' is not a body that can be modified.")
    return ctx.kernel.boolean(_BOOLEAN_FOR[feature.operation], target.result, [tool])


def _sketch_source(ctx: ComputeContext, sketch_id: str, verb: str) -> "SketchFeature":
    source = ctx.feature(sketch_id)
    if not isinstance(source, SketchFeature):
        raise FeatureError(f"'{source.name}' is not a sketch and cannot be {verb}.")
    return source


@register_feature
class ExtrudeFeature(Feature):
    """Extrusion of a sketch: a new body, added to a body, or cut from a body (pocket)."""

    type_name = "extrude"
    display_type = "Extrude"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketch_id = ""
        self.distance = 10.0
        self.reversed = False
        self.symmetric = False
        self.distance2 = 0.0          # second side, opposite direction (0 = one-sided)
        self.through_all = False      # cut/add through the whole target body
        self.operation = "new"
        self.target = ""

    def dependencies(self) -> list[str]:
        return [self.sketch_id] + ([self.target] if self.target else [])

    def consumes(self) -> list[str]:
        return [self.target] if self.target else []

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("distance", "Distance (mm)", "length", MIN_EXTRUDE),
                ParamSpec("distance2", "Second side distance (mm, 0 = none)", "length", 0.0),
                ParamSpec("reversed", "Reverse direction", "bool"),
                ParamSpec("symmetric", "Symmetric about sketch plane", "bool"),
                ParamSpec("through_all", "Through all (cut / add)", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        sketch_id = merged.get("sketch")
        if not isinstance(sketch_id, str) or not sketch_id:
            raise FeatureError("An extrusion needs a sketch.")
        distance = require_number(merged, "distance")
        if distance < MIN_EXTRUDE:
            raise FeatureError("The extrusion distance must be greater than zero.")
        rev, sym = require_bool(merged, "reversed"), require_bool(merged, "symmetric")
        distance2 = require_number({"distance2": merged.get("distance2", 0.0)}, "distance2")
        through = require_bool(merged, "through_all")
        if distance2 < 0:
            raise FeatureError("The second side distance cannot be negative.")
        if distance2 and sym:
            raise FeatureError("Use either symmetric or a second side distance, not both.")
        operation, target = _check_operation(merged)
        if through and operation == "new":
            raise FeatureError("Through all needs a target body (add or cut).")
        self.sketch_id, self.distance, self.reversed, self.symmetric = sketch_id, distance, rev, sym
        self.distance2, self.through_all = distance2, through
        self.operation, self.target = operation, target

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketch": self.sketch_id, "distance": self.distance,
                "reversed": self.reversed, "symmetric": self.symmetric,
                "distance2": self.distance2, "through_all": self.through_all,
                "operation": self.operation, "target": self.target}

    def _regions(self, source) -> list:
        return extract_regions(source.sketch)

    def compute(self, ctx: ComputeContext) -> Shape | None:
        source = _sketch_source(ctx, self.sketch_id, "extruded")
        regions = self._regions(source)
        distance, distance2, symmetric = self.distance, self.distance2, self.symmetric
        if self.through_all:
            body = _body(ctx, self.target)
            b = body.signature.bbox if body.signature else (0.0,) * 6
            span = ((b[3] - b[0]) ** 2 + (b[4] - b[1]) ** 2 + (b[5] - b[2]) ** 2) ** 0.5
            # Long enough from the sketch plane to clear the body on both sides.
            o = source.plane().origin
            reach = span + max(abs(o[i % 3] - b[i]) for i in range(6)) + 1.0
            distance, distance2, symmetric = reach, reach, False
        if symmetric:
            start, length = -distance / 2.0, distance
        elif self.reversed:
            start, length = -distance, distance + distance2
        else:
            start, length = -distance2, distance + distance2
        tool = ctx.kernel.extrude(source.plane(), regions, start, length)
        return _apply_operation(ctx, self, tool)


@register_feature
class RelationFeature(Feature):
    """A kept relationship between two faces of a body, re-applied on every recompute:
    coplanar, offset (a set distance) or coaxial. The first face moves; when an earlier
    change moves the second, the first follows."""

    type_name = "relation"
    display_type = "Relationship"
    produces_body = True
    KINDS = (("coplanar", "Coplanar"), ("offset", "Offset"), ("coaxial", "Coaxial"))

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.kind, self.face, self.to, self.value = "", "coplanar", {}, {}, 0.0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("value", "Offset (mm)", "length", 1e-6)] if self.kind == "offset" else []

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body the faces are on.")
        if merged.get("kind") not in dict(self.KINDS):
            raise FeatureError("A relationship is coplanar, offset or coaxial.")
        face, to = _check_faces(merged.get("face")), _check_faces(merged.get("to"))
        value = require_number({"value": merged.get("value", 0.0)}, "value")
        if merged["kind"] == "offset" and not value > 0:
            raise FeatureError("An offset relationship needs a distance greater than zero.")
        self.target, self.kind, self.face, self.to, self.value = merged["target"], merged["kind"], face, to, value

    def params_to_dict(self) -> dict[str, Any]:
        out = {"target": self.target, "kind": self.kind, "face": dict(self.face), "to": dict(self.to)}
        if self.kind == "offset":
            out["value"] = self.value
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        body = _body(ctx, self.target).result
        face = _attached(ctx, self, body, self.face, "face")
        to = _attached(ctx, self, body, self.to, "to")
        return ctx.kernel.relate_faces(body, self.kind, face, to, self.value)


REF_PLANE_KINDS = ("offset", "angle", "tangent", "mid", "points")


@register_feature
class ReferencePlaneFeature(Feature):
    """A construction plane to sketch on: offset from a face, at an angle through an
    edge, tangent to a cylinder, midway between two faces, or through three points.
    Its faces and edges follow the body (re-found if an earlier change moves them)."""

    type_name = "ref_plane"
    display_type = "Reference plane"

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.kind = "offset"
        self.target = ""
        self.params: dict = {}
        self.frame: Plane | None = None

    def dependencies(self) -> list[str]:
        return [self.target] if self.target else []

    def param_specs(self) -> list[ParamSpec]:
        if self.kind == "offset":
            return [ParamSpec("distance", "Offset (mm)", "length")]
        if self.kind in ("angle", "tangent"):
            return [ParamSpec("angle", "Angle (degrees)", "angle", -360.0, 360.0)]
        return []

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        kind = merged.get("kind")
        if kind not in REF_PLANE_KINDS:
            raise FeatureError("A reference plane is offset, angle, tangent, mid or points.")
        target = merged.get("target") or ""
        if kind != "points" and not target:
            raise FeatureError("This reference plane is made from a body's faces or edges: choose the body.")
        values = {k: v for k, v in merged.items() if k not in ("kind", "target")}
        for key in ("distance", "angle"):
            if key in values:
                values[key] = require_number(values, key)
        need = {"offset": ("face",), "angle": ("edge", "face", "angle"), "tangent": ("face",),
                "mid": ("face", "face2"), "points": ("p1", "p2", "p3")}[kind]
        missing = [k for k in need if k not in values]
        if missing:
            raise FeatureError(f"A {kind} reference plane needs: {', '.join(missing)}.")
        for key in ("face", "face2"):
            if key in values:
                values[key] = _check_faces(values[key])
        for key in ("p1", "p2", "p3"):
            if key in values:
                p = values[key]
                if not isinstance(p, (list, tuple)) or len(p) != 3:
                    raise FeatureError("Each point is three numbers (x, y, z in mm).")
                values[key] = [require_number({"v": c}, "v") for c in p]
        self.kind, self.target, self.params = kind, target, values

    def params_to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "target": self.target, **{k: v for k, v in self.params.items()}}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        values = dict(self.params)
        body = _body(ctx, self.target).result if self.target else None
        if body is not None:
            for key in ("face", "face2"):
                if key in values:
                    values[key] = _attached(ctx, self, body, values[key], key)
        self.frame = ctx.kernel.reference_plane(body, self.kind, values)
        size = 25.0
        if body is not None:
            b = ctx.kernel.signature(body).bbox
            size = max(10.0, 0.6 * max(b[3] - b[0], b[4] - b[1], b[5] - b[2]))
        square = [(-size, -size), (size, -size), (size, size), (-size, size)]
        return ctx.kernel.wireframe(self.frame, [(square[i], square[(i + 1) % 4]) for i in range(4)], [])


@register_feature
class ThinExtrudeFeature(ExtrudeFeature):
    """A wall of a given thickness along the lines and arcs of a sketch (open or
    closed), extruded like an ordinary extrude: sheet-like brackets, enclosures, ribs
    standing on a face."""

    type_name = "thin_extrude"
    display_type = "Thin wall"

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.thickness = 2.0
        self.side = "mid"

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("thickness", "Wall thickness (mm)", "length", MIN_EXTRUDE),
                ParamSpec("side", "Wall side", "choice",
                          options=(("mid", "Centred on the line"), ("left", "Left of the line"),
                                   ("right", "Right of the line")))] + super().param_specs()

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        thickness = require_number(merged, "thickness")
        if thickness < MIN_EXTRUDE:
            raise FeatureError("The wall thickness must be greater than zero.")
        if merged.get("side") not in ("mid", "left", "right"):
            raise FeatureError("The wall side must be mid, left or right.")
        super().set_params(merged)
        self.thickness, self.side = thickness, merged["side"]

    def params_to_dict(self) -> dict[str, Any]:
        return {**super().params_to_dict(), "thickness": self.thickness, "side": self.side}

    def _regions(self, source) -> list:
        from forgecad.core.errors import ProfileError
        from forgecad.sketch.thin import chain, thin_region
        try:
            segments, closed = chain(source.sketch)
            return [thin_region(segments, closed, self.thickness, self.side)]
        except ProfileError as exc:
            raise FeatureError(str(exc)) from None


@register_feature
class RibFeature(Feature):
    """A rib: lines and arcs sketched on a plane through the part grow in that plane
    until they meet the body, as a wall of the given thickness centred on the plane."""

    type_name = "rib"
    display_type = "Rib"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketch_id = ""
        self.target = ""
        self.thickness = 3.0

    def dependencies(self) -> list[str]:
        return [self.sketch_id, self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("thickness", "Rib thickness (mm)", "length", MIN_EXTRUDE)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        for key, what in (("sketch", "a sketch"), ("target", "the body to add it to")):
            if not isinstance(merged.get(key), str) or not merged[key]:
                raise FeatureError(f"A rib needs {what}.")
        thickness = require_number(merged, "thickness")
        if thickness < MIN_EXTRUDE:
            raise FeatureError("The rib thickness must be greater than zero.")
        self.sketch_id, self.target, self.thickness = merged["sketch"], merged["target"], thickness

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketch": self.sketch_id, "target": self.target, "thickness": self.thickness}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        from forgecad.core.errors import ProfileError
        from forgecad.sketch.thin import chain
        source = _sketch_source(ctx, self.sketch_id, "made into a rib")
        try:
            segments, closed = chain(source.sketch)
        except ProfileError as exc:
            raise FeatureError(str(exc)) from None
        if closed:
            raise FeatureError("A rib is an open line (or chain) whose ends reach the body.")
        return ctx.kernel.rib(_body(ctx, self.target).result, source.plane(), segments, self.thickness)


@register_feature
class RevolveFeature(Feature):
    """Revolve a sketch profile about an axis: the sketch X or Y axis, or a line in the sketch."""

    type_name = "revolve"
    display_type = "Revolve"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketch_id = ""
        self.axis = "Y"
        self.angle = 360.0
        self.reversed = False
        self.operation = "new"
        self.target = ""

    def dependencies(self) -> list[str]:
        return [self.sketch_id] + ([self.target] if self.target else [])

    def consumes(self) -> list[str]:
        return [self.target] if self.target else []

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("angle", "Angle (degrees)", "angle", 1e-6, 360.0),
                ParamSpec("reversed", "Reverse direction", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        sketch_id = merged.get("sketch")
        if not isinstance(sketch_id, str) or not sketch_id:
            raise FeatureError("A revolve needs a sketch.")
        axis = merged.get("axis")
        if not isinstance(axis, str) or not axis:
            raise FeatureError("A revolve needs an axis: X, Y or a line in the sketch.")
        angle = require_number(merged, "angle")
        if not 0.0 < angle <= 360.0:
            raise FeatureError("The revolve angle must be more than 0 and at most 360 degrees.")
        rev = require_bool(merged, "reversed")
        operation, target = _check_operation(merged)
        self.sketch_id, self.axis, self.angle, self.reversed = sketch_id, axis, angle, rev
        self.operation, self.target = operation, target

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketch": self.sketch_id, "axis": self.axis, "angle": self.angle,
                "reversed": self.reversed, "operation": self.operation, "target": self.target}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        source = _sketch_source(ctx, self.sketch_id, "revolved")
        sk = source.sketch
        if self.axis == "X":
            point, direction = (0.0, 0.0), (1.0, 0.0)
        elif self.axis == "Y":
            point, direction = (0.0, 0.0), (0.0, 1.0)
        elif self.axis in sk.lines:
            a, b = sk.points[sk.lines[self.axis].p1], sk.points[sk.lines[self.axis].p2]
            point, direction = (a.x, a.y), (b.x - a.x, b.y - a.y)
        else:
            raise FeatureError(f"The revolve axis '{self.axis}' is not a line in '{source.name}'.")
        if self.reversed:
            direction = (-direction[0], -direction[1])
        tool = ctx.kernel.revolve(source.plane(), extract_regions(sk), point, direction, self.angle)
        return _apply_operation(ctx, self, tool)


@register_feature
class BooleanFeature(Feature):
    """Union, subtract or intersect existing bodies."""

    type_name = "boolean"
    display_type = "Boolean"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.operation = "union"
        self.target = ""
        self.tools: list[str] = []
        self.keep_tools = False         # subtract/intersect: the tool bodies stay as bodies too

    def dependencies(self) -> list[str]:
        return [self.target, *self.tools]

    def consumes(self) -> list[str]:
        return [self.target] if self.keep_tools else [self.target, *self.tools]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        operation = merged.get("operation")
        if operation not in ("union", "subtract", "intersect"):
            raise FeatureError("The Boolean operation must be union, subtract or intersect.")
        target, tools = merged.get("target"), merged.get("tools")
        if not isinstance(target, str) or not target:
            raise FeatureError("A Boolean needs a target body.")
        if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t for t in tools):
            raise FeatureError("A Boolean needs at least one tool body.")
        if target in tools or len(set(tools)) != len(tools):
            raise FeatureError("Each body can be used only once in a Boolean.")
        self.operation, self.target, self.tools = operation, target, list(tools)
        self.keep_tools = bool(merged.get("keep_tools", False))

    def params_to_dict(self) -> dict[str, Any]:
        return {"operation": self.operation, "target": self.target, "tools": list(self.tools),
                "keep_tools": self.keep_tools}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        bodies = [ctx.feature(i) for i in (self.target, *self.tools)]
        for body in bodies:
            if not body.produces_body or body.result is None:
                raise FeatureError(f"'{body.name}' is not a body.")
        return ctx.kernel.boolean(self.operation, bodies[0].result, [b.result for b in bodies[1:]])


@register_feature
class ImportedBodyFeature(Feature):
    """A non-parametric body read from a neutral file. Geometry is stored in the document."""

    type_name = "imported_body"
    display_type = "Imported body"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.source = ""
        self.brep = ""
        self.report = ""

    def dependencies(self) -> list[str]:
        return []

    def set_params(self, params: dict[str, Any]) -> None:
        brep = params.get("brep", self.brep)
        if not isinstance(brep, str) or not brep.strip():
            raise FeatureError("An imported body has no stored geometry.")
        self.brep, self.source = brep, str(params.get("source", self.source))
        self.report = str(params.get("report", self.report))

    def params_to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "brep": self.brep, "report": self.report}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        return ctx.kernel.deserialize(self.brep)


def _body(ctx: ComputeContext, body_id: str) -> Feature:
    body = ctx.feature(body_id)
    if not body.produces_body or body.result is None:
        raise FeatureError(f"'{body.name}' is not a body.")
    return body


@register_feature
class FilletFeature(Feature):
    """Fillet or chamfer edges of a body, chosen by an edge selector (see kernel.interface)."""

    type_name = "fillet"
    display_type = "Fillet"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.size = 1.0
        self.chamfer = False
        self.edges: dict = {"select": "all"}
        self.size2 = 0.0
        self.mode = ""
        self.edge_count = 0

    @property
    def display_kind(self) -> str:
        return "Chamfer" if self.chamfer else "Fillet"

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        specs = [ParamSpec("size", "Radius / distance (mm)", "length", 1e-6)]
        if self.mode == "variable":
            specs.append(ParamSpec("size2", "End radius (mm)", "length", 1e-6))
        elif self.mode == "two_distances":
            specs.append(ParamSpec("size2", "Second distance (mm)", "length", 1e-6))
        elif self.mode == "distance_angle":
            specs.append(ParamSpec("size2", "Angle (degrees)", "angle", 1e-6, 89.999))
        return specs

    def set_params(self, params: dict[str, Any]) -> None:
        from forgecad.core.errors import KernelError
        from forgecad.kernel.interface import check_edge_selector, check_round_mode
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("A fillet needs a target body.")
        size = require_number(merged, "size")
        if size <= 0:
            raise FeatureError("The fillet radius or chamfer distance must be greater than zero.")
        chamfer = require_bool(merged, "chamfer")
        edges = merged.get("edges")
        mode = merged.get("mode") or ""
        size2 = require_number({"size2": merged.get("size2", 0.0)}, "size2")
        try:
            check_edge_selector(edges)
            check_round_mode(chamfer, mode, size, size2)
        except KernelError as exc:
            raise FeatureError(str(exc)) from None
        self.target, self.size, self.chamfer, self.edges = target, size, chamfer, dict(edges)
        self.mode, self.size2 = mode, (size2 if mode else 0.0)

    def params_to_dict(self) -> dict[str, Any]:
        out = {"target": self.target, "size": self.size, "chamfer": self.chamfer, "edges": dict(self.edges)}
        if self.mode:
            out.update(mode=self.mode, size2=self.size2)
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        if self.mode:
            shape, self.edge_count = ctx.kernel.fillet(_body(ctx, self.target).result, self.edges,
                                                       self.size, self.chamfer, self.size2, self.mode)
        else:
            shape, self.edge_count = ctx.kernel.fillet(_body(ctx, self.target).result, self.edges,
                                                       self.size, self.chamfer)
        return shape


@register_feature
class PatternFeature(Feature):
    """Linear pattern, circular pattern or mirror of a body, merged with the original.

    kind "linear":   dx, dy, dz spacing between copies, count (total, including the original);
                     optional second direction dx2, dy2, dz2 and count2 for a grid
    kind "circular": axis X/Y/Z through the origin, count, angle (total sweep, 360 = full circle)
    kind "mirror":   plane XY/XZ/YZ, optional offset along its normal (mm), and keep
                     (true: original plus mirror image, false: the mirror image only)
    kind "path":     sketch (its lines and arcs, start to end), count, spacing (mm along the
                     path; 0 = spread evenly from start to end), align (turn copies with the path)
    kind "fill":     sketch (a closed outline of lines and arcs), spacing (mm between columns),
                     spacing2 (between rows; 0 = same), stagger (shift every other row by half a
                     column), angle (grid turned, degrees), margin (mm kept clear between the
                     outline and each copy's edge). The grid runs through the original; copies go
                     wherever the whole copy, plus the margin, fits inside the outline.
    Any kind may name cut_from: a body the patterned result is cut out of (a hole pattern
    from a tool body).
    """

    type_name = "pattern"
    display_type = "Pattern"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.kind = "linear"
        self.options: dict = {"dx": 10.0, "dy": 0.0, "dz": 0.0, "count": 2}

    def dependencies(self) -> list[str]:
        deps = [self.target]
        if self.kind in ("path", "fill"):
            deps.append(self.options["sketch"])
        if self.options.get("cut_from"):
            deps.append(self.options["cut_from"])
        return deps

    def consumes(self) -> list[str]:
        return [self.target] + ([self.options["cut_from"]] if self.options.get("cut_from") else [])

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        target, kind, options = merged.get("target"), merged.get("kind"), merged.get("options")
        if not isinstance(target, str) or not target:
            raise FeatureError("A pattern needs a target body.")
        if kind not in ("linear", "circular", "mirror", "path", "fill") or not isinstance(options, dict):
            raise FeatureError("The pattern kind must be linear, circular, mirror, path or fill.")
        o = dict(options)
        if kind in ("linear", "circular", "path"):
            count = o.get("count")
            if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= 1000:
                raise FeatureError("A pattern needs a count between 2 and 1000 (including the original).")
        if kind == "linear":
            for k in ("dx", "dy", "dz"):
                o[k] = require_number(o, k)
            if abs(o["dx"]) + abs(o["dy"]) + abs(o["dz"]) < 1e-9:
                raise FeatureError("The pattern spacing cannot be zero.")
            count2 = o.get("count2", 1)
            if isinstance(count2, bool) or not isinstance(count2, int) or not 1 <= count2 <= 1000 \
                    or o["count"] * count2 > 10000:
                raise FeatureError("The second direction needs a count between 1 and 1000 (at most 10000 copies).")
            if count2 > 1:
                for k in ("dx2", "dy2", "dz2"):
                    o[k] = require_number({k: 0.0, **o}, k)
                if abs(o["dx2"]) + abs(o["dy2"]) + abs(o["dz2"]) < 1e-9:
                    raise FeatureError("The second spacing cannot be zero.")
        elif kind == "circular":
            if o.get("axis") not in ("X", "Y", "Z"):
                raise FeatureError("A circular pattern needs an axis: X, Y or Z.")
            o["angle"] = require_number({**{"angle": 360.0}, **o}, "angle")
            if not 0 < abs(o["angle"]) <= 360:
                raise FeatureError("The circular pattern angle must be more than 0 and at most 360.")
        elif kind == "fill":
            if not isinstance(o.get("sketch"), str) or not o["sketch"]:
                raise FeatureError("A fill pattern needs the sketch with the outline to fill.")
            o = {"spacing2": 0.0, "stagger": False, "angle": 0.0, "margin": 0.0, **o}
            for k in ("spacing", "spacing2", "angle", "margin"):
                o[k] = require_number(o, k)
            o["stagger"] = require_bool(o, "stagger")
            if o["spacing"] <= 0 or o["spacing2"] < 0:
                raise FeatureError("The fill spacing must be more than zero.")
            if o["margin"] < 0:
                raise FeatureError("The margin cannot be negative.")
        elif kind == "path":
            if not isinstance(o.get("sketch"), str) or not o["sketch"]:
                raise FeatureError("A path pattern needs the sketch holding the path.")
            o["spacing"] = require_number({"spacing": 0.0, **o}, "spacing")
            if o["spacing"] < 0:
                raise FeatureError("The spacing cannot be negative (0 = spread evenly).")
            o["align"] = require_bool({"align": False, **o}, "align")
        else:
            if o.get("plane") not in ("XY", "XZ", "YZ"):
                raise FeatureError("A mirror needs a plane: XY, XZ or YZ.")
            if "offset" in o:
                o["offset"] = require_number(o, "offset")
            if "keep" in o:
                o["keep"] = require_bool(o, "keep", True)
        if o.get("cut_from") in (None, ""):
            o.pop("cut_from", None)
        elif not isinstance(o["cut_from"], str) or o["cut_from"] == target:
            raise FeatureError("Cut the pattern out of a different body than the one patterned.")
        self.target, self.kind, self.options = target, kind, o

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "kind": self.kind, "options": dict(self.options)}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        base = _body(ctx, self.target).result
        k, o = ctx.kernel, self.options
        if self.kind == "mirror":
            image = k.transform(base, "mirror", {"plane": o["plane"], "offset": o.get("offset", 0.0)})
            if not o.get("keep", True):
                return image
            copies = [image]
        elif self.kind == "path":
            copies = self._path_copies(ctx, base)
        elif self.kind == "fill":
            sketch = _sketch_source(ctx, o["sketch"], "used as a fill outline")
            moves = fill_placements(sketch, k.signature(base).bbox, o["spacing"], o["spacing2"], o["stagger"],
                                    o["angle"], o["margin"])
            copies = [k.transform(base, "translate", {"dx": m[0], "dy": m[1], "dz": m[2]}) for m in moves]
        elif self.kind == "linear":
            copies = []
            for j in range(o.get("count2", 1)):
                for i in range(o["count"]):
                    if i == 0 and j == 0:
                        continue
                    copies.append(k.transform(base, "translate", {
                        "dx": o["dx"] * i + o.get("dx2", 0.0) * j, "dy": o["dy"] * i + o.get("dy2", 0.0) * j,
                        "dz": o["dz"] * i + o.get("dz2", 0.0) * j}))
        else:
            n, angle = o["count"], o["angle"]
            step = angle / n if abs(abs(angle) - 360.0) < 1e-9 else angle / (n - 1)
            copies = [k.transform(base, "rotate", {"axis": o["axis"], "angle": step * i}) for i in range(1, n)]
        result = k.boolean("union", base, copies) if copies else base
        if o.get("cut_from"):
            return k.boolean("subtract", _body(ctx, o["cut_from"]).result, [result])
        return result

    def _path_copies(self, ctx: ComputeContext, base: Shape) -> list:
        o = self.options
        path = _sketch_source(ctx, o["sketch"], "used as a path")
        return [ctx.kernel.transform(base, "rigid", move)
                for move in _path_placements(path, o["count"], o["spacing"], o["align"])]


def _outline(sketch_feature) -> list:
    """The sketch's closed chain as a polygon (arcs every 3 degrees), in sketch coordinates."""
    import math
    from forgecad.core.errors import ProfileError
    from forgecad.sketch.thin import chain
    try:
        segments, closed = chain(sketch_feature.sketch)
    except ProfileError as exc:
        raise FeatureError(str(exc)) from None
    if not closed:
        raise FeatureError("The fill outline must be closed: join its lines and arcs end to end.")
    pts = []
    for seg in segments:
        n = max(1, int(math.degrees(abs(seg.sweep)) / 3)) if seg.is_arc else 1
        pts += [seg.point_at(i / n) for i in range(n)]
    return pts


def _inside(poly, x, y) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def _clearance(poly, x, y) -> float:
    import math
    best = math.inf
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / L2))
        best = min(best, math.hypot(x - x1 - t * dx, y - y1 - t * dy))
    return best


def fill_placements(sketch_feature, seed_bbox, spacing: float, spacing2: float, stagger: bool,
                    angle: float, margin: float) -> list[tuple]:
    """Moves (dx, dy, dz) from the seed to each further copy of a fill pattern. The seed's
    size across the sketch plane comes from its bounding box (exact for round seeds standing
    on the plane, cautious for others)."""
    import math
    plane = sketch_feature.plane()
    poly = _outline(sketch_feature)
    o, xd, yd = plane.origin, plane.x_dir, plane.y_dir
    corners = [(seed_bbox[0 + 3 * i], seed_bbox[1 + 3 * j], seed_bbox[2 + 3 * k])
               for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    uv = [(sum((c[n] - o[n]) * xd[n] for n in range(3)), sum((c[n] - o[n]) * yd[n] for n in range(3))) for c in corners]
    us, vs = [p[0] for p in uv], [p[1] for p in uv]
    cu, cv = (min(us) + max(us)) / 2, (min(vs) + max(vs)) / 2
    r = max(max(us) - min(us), max(vs) - min(vs)) / 2
    need = r + margin
    if not _inside(poly, cu, cv):
        raise FeatureError("Put the original inside the fill outline: the grid starts from it.")
    s1, s2 = spacing, spacing2 or spacing
    if s1 < 2 * r - 1e-9 or s2 < 2 * r - 1e-9:
        raise FeatureError(f"Copies {s1:g} x {s2:g} mm apart would overlap: each is {2 * r:.4g} mm across.")
    a = math.radians(angle)
    ex, ey = (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))
    reach = max(math.hypot(p[0] - cu, p[1] - cv) for p in poly)
    rows, cols = int(reach / s2) + 2, int(reach / s1) + 2
    if (2 * rows + 1) * (2 * cols + 1) > 400000:
        raise FeatureError("That spacing is too fine for the outline: it would try over 400,000 places.")
    moves = []
    for j in range(-rows, rows + 1):
        shift = 0.5 * s1 if stagger and j % 2 else 0.0
        for i in range(-cols, cols + 1):
            du, dv = i * s1 + shift, j * s2
            if abs(du) < 1e-12 and abs(dv) < 1e-12:
                continue
            u, v = cu + du * ex[0] + dv * ey[0], cv + du * ex[1] + dv * ey[1]
            if _inside(poly, u, v) and _clearance(poly, u, v) >= need - 1e-9:
                d = (u - cu, v - cv)
                moves.append(tuple(xd[n] * d[0] + yd[n] * d[1] for n in range(3)))
    if len(moves) > 9999:
        raise FeatureError(f"The fill would make {len(moves) + 1} copies; at most 10000.")
    if not moves:
        raise FeatureError("No copies fit inside the outline at that spacing and margin.")
    return moves


def _path_placements(sketch_feature, count: int, spacing: float, align: bool) -> list[dict]:
    """Rigid moves taking the path's start to each copy's place along it."""
    import math
    from forgecad.core.errors import ProfileError
    from forgecad.sketch.thin import chain, length, walk
    try:
        segments, closed = chain(sketch_feature.sketch)
    except ProfileError as exc:
        raise FeatureError(str(exc)) from None
    total = length(segments)
    if spacing == 0:
        step = total / count if closed else total / (count - 1)
    else:
        step = spacing
        if step * (count - 1) > total + 1e-9:
            raise FeatureError(f"{count} copies {spacing:g} mm apart do not fit on a {total:.4g} mm path.")
    plane = sketch_feature.plane()
    p0, t0 = walk(segments, 0.0)
    start = plane.to_3d(*p0)
    out = []
    for i in range(1, count):
        p, t = walk(segments, step * i)
        here = plane.to_3d(*p)
        move = {"dx": here[0] - start[0], "dy": here[1] - start[1], "dz": here[2] - start[2],
                "point": list(start), "axis": list(plane.normal), "angle": 0.0}
        if align:
            move["angle"] = math.degrees(math.atan2(t0[0] * t[1] - t0[1] * t[0], t0[0] * t[0] + t0[1] * t[1]))
        out.append(move)
    return out


@register_feature
class MoveBodyFeature(Feature):
    """Move and/or rotate a body (no copy): rotate about an axis through the
    origin first, then translate by dx, dy, dz."""

    type_name = "move_body"
    display_type = "Move body"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.dx = self.dy = self.dz = 0.0
        self.axis = "Z"
        self.angle = 0.0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("dx", "Move X (mm)", "length"), ParamSpec("dy", "Move Y (mm)", "length"),
                ParamSpec("dz", "Move Z (mm)", "length"),
                ParamSpec("axis", "Rotation axis", "choice", options=(("X", "X"), ("Y", "Y"), ("Z", "Z"))),
                ParamSpec("angle", "Rotation (degrees)", "angle", -360.0, 360.0)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("Choose the body to move.")
        values = {k: require_number(merged, k) for k in ("dx", "dy", "dz", "angle")}
        if merged.get("axis") not in ("X", "Y", "Z"):
            raise FeatureError("The rotation axis must be X, Y or Z.")
        if not -360.0 <= values["angle"] <= 360.0:
            raise FeatureError("The rotation must be between -360 and 360 degrees.")
        if abs(values["dx"]) + abs(values["dy"]) + abs(values["dz"]) < 1e-12 and abs(values["angle"]) < 1e-12:
            raise FeatureError("Give a distance or an angle to move the body by.")
        self.target, self.axis = target, merged["axis"]
        self.dx, self.dy, self.dz, self.angle = values["dx"], values["dy"], values["dz"], values["angle"]

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "dx": self.dx, "dy": self.dy, "dz": self.dz,
                "axis": self.axis, "angle": self.angle}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape = _body(ctx, self.target).result
        k = ctx.kernel
        if abs(self.angle) > 1e-12:
            shape = k.transform(shape, "rotate", {"axis": self.axis, "angle": self.angle})
        if abs(self.dx) + abs(self.dy) + abs(self.dz) > 1e-12:
            shape = k.transform(shape, "translate", {"dx": self.dx, "dy": self.dy, "dz": self.dz})
        return shape


@register_feature
class ScaleBodyFeature(Feature):
    """Scale a body uniformly about the origin (factor > 0; 25.4 turns inches into mm)."""

    type_name = "scale_body"
    display_type = "Scale body"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.factor = 1.0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("factor", "Scale factor", "length", 1e-6, 1e6)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("Choose the body to scale.")
        factor = require_number(merged, "factor")
        if not 1e-6 < factor < 1e6 or abs(factor - 1.0) < 1e-12:
            raise FeatureError("The scale factor must be greater than zero and not 1.")
        self.target, self.factor = target, factor

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "factor": self.factor}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        return ctx.kernel.transform(_body(ctx, self.target).result, "scale", {"factor": self.factor})


@register_feature
class PlaneCutFeature(Feature):
    """Cut a body with a plane (XY, XZ or YZ moved `offset` mm along its normal) and keep
    one side: "above" (+ side of the normal) or "below"."""

    type_name = "plane_cut"
    display_type = "Cut with plane"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.plane = "XY"
        self.offset = 0.0
        self.keep = "below"

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("plane", "Plane", "choice", options=(("XY", "XY"), ("XZ", "XZ"), ("YZ", "YZ"))),
                ParamSpec("offset", "Offset along the normal (mm)", "length"),
                ParamSpec("keep", "Keep", "choice", options=(("below", "Below (- side)"), ("above", "Above (+ side)")))]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("Choose the body to cut.")
        if merged.get("plane") not in ("XY", "XZ", "YZ"):
            raise FeatureError("The cutting plane must be XY, XZ or YZ.")
        if merged.get("keep") not in ("above", "below"):
            raise FeatureError("Keep the part above or below the plane.")
        self.target, self.plane, self.keep = target, merged["plane"], merged["keep"]
        self.offset = require_number(merged, "offset")

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "plane": self.plane, "offset": self.offset, "keep": self.keep}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        return ctx.kernel.plane_cut(_body(ctx, self.target).result, self.plane, self.offset, self.keep)


@register_feature
class DrivingDimensionFeature(Feature):
    """A dimension on the solid that drives it (synchronous-style): the distance
    between two parallel flat faces, or the radius of a hole or boss. Editing the
    value moves the first face (with live rules) until the dimension reads it; the
    result is measured again and refused unless it does."""

    type_name = "dimension"
    display_type = "Driving dimension"
    produces_body = True
    KINDS = (("distance", "Distance between faces"), ("radius", "Radius"), ("angle", "Angle between faces"))

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.kind = "distance"
        self.faces: list[dict] = []
        self.value = 1.0
        self.rules: list[str] = []
        self.before = 0.0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        if self.kind == "angle":
            return [ParamSpec("value", "Angle (degrees)", "angle", 1e-6, 179.999)]
        label = "Distance (mm)" if self.kind == "distance" else "Radius (mm)"
        return [ParamSpec("value", label, "length", 1e-6)]

    def set_params(self, params: dict[str, Any]) -> None:
        from forgecad.core.errors import KernelError
        from forgecad.kernel.interface import check_live_rules
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("Choose the body the dimension is on.")
        kind = merged.get("kind")
        if kind not in dict(self.KINDS):
            raise FeatureError("A driving dimension is a distance or a radius.")
        faces = merged.get("faces")
        need = 1 if kind == "radius" else 2
        if not isinstance(faces, list) or len(faces) != need:
            raise FeatureError(f"A {kind} dimension needs {need} face{'s' if need > 1 else ''}.")
        faces = [_check_faces(f) for f in faces]
        value = require_number(merged, "value")
        if not value > 0:
            raise FeatureError("The dimension must be greater than zero.")
        try:
            rules = check_live_rules(merged.get("rules"))
        except KernelError as exc:
            raise FeatureError(str(exc)) from None
        self.target, self.kind, self.faces, self.value, self.rules = target, kind, faces, value, rules

    def params_to_dict(self) -> dict[str, Any]:
        out = {"target": self.target, "kind": self.kind, "faces": [dict(f) for f in self.faces], "value": self.value}
        if self.rules:
            out["rules"] = list(self.rules)
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        body = _body(ctx, self.target).result
        faces = [_attached(ctx, self, body, rule, f"face{i}") for i, rule in enumerate(self.faces)]
        shape, self.before = ctx.kernel.drive_dimension(body, self.kind, faces, self.value,
                                                        _rules_for("offset", self.rules))
        return shape


@register_feature
class MeshToFeaturesFeature(Feature):
    """Rebuild facet strips of a mesh-made body (STL) as true holes, bosses and rounds."""

    type_name = "mesh_to_features"
    display_type = "Mesh to features"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.tolerance = 0.01
        self.rebuilt: list[str] = []
        self.skipped: list[str] = []

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("tolerance", "Fitting tolerance (mm)", "length", 1e-6, 10.0)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("Choose the body to rebuild.")
        tolerance = require_number(merged, "tolerance")
        if not 0 < tolerance <= 10:
            raise FeatureError("The fitting tolerance must be between 0 and 10 mm.")
        self.target, self.tolerance = target, tolerance

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "tolerance": self.tolerance}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape, self.rebuilt, self.skipped = ctx.kernel.mesh_to_features(_body(ctx, self.target).result,
                                                                        self.tolerance)
        if not self.rebuilt:
            raise FeatureError("No facet strips fit a cylinder within the tolerance; nothing was rebuilt.")
        return shape


@register_feature
class MergeFacesFeature(Feature):
    """Join faces of a body that lie on one surface but are split (imported STEP, fused
    pieces). Fails when nothing could be joined, so the tree never holds a no-op."""

    type_name = "merge_faces"
    display_type = "Clean up faces"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.removed = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def set_params(self, params: dict[str, Any]) -> None:
        target = {**self.params_to_dict(), **params}.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("Choose the body to clean up.")
        self.target = target

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape, self.removed = ctx.kernel.merge_faces(_body(ctx, self.target).result)
        if self.removed <= 0:
            raise FeatureError("No split faces to join: every face already stands on its own surface.")
        return shape


def _thread_sizes():
    from forgecad.core.threads import THREADS
    out = [("custom", "Custom pitch")]
    for name, t in THREADS.items():
        out.append((name, f"{t['callout']}  ({t['pitch']:.4g} mm pitch)" if t["series"].startswith("metric")
                    else f"{t['callout']}  ({t['tpi']} TPI)"))
    return tuple(out)


THREAD_SIZES = _thread_sizes()       # ISO metric coarse and fine, UNC, UNF (core/threads.py)
COARSE_PITCH = {n: t["pitch"] for n, t in __import__("forgecad.core.threads", fromlist=["THREADS"]).THREADS.items()}


@register_feature
class HelicalSweepFeature(Feature):
    """Wind a sketch profile along a helix about the sketch X or Y axis or a line in the
    sketch: springs, coils, thread forms; new body, added to or cut from a body."""

    type_name = "helical_sweep"
    display_type = "Helical sweep"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketch_id, self.axis = "", "Y"
        self.pitch, self.turns, self.left = 5.0, 3.0, False
        self.taper = 0.0
        self.operation, self.target = "new", ""

    def dependencies(self) -> list[str]:
        return [self.sketch_id] + ([self.target] if self.target else [])

    def consumes(self) -> list[str]:
        return [self.target] if self.target else []

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("pitch", "Pitch (mm per turn)", "length", 1e-3),
                ParamSpec("turns", "Turns", "length", 1e-3, 500.0),
                ParamSpec("taper", "Taper (degrees, + grows along the axis)", "angle", -60.0, 60.0),
                ParamSpec("left", "Left-handed", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        sketch_id, axis = merged.get("sketch"), merged.get("axis")
        if not isinstance(sketch_id, str) or not sketch_id:
            raise FeatureError("A helical sweep needs a sketch.")
        if not isinstance(axis, str) or not axis:
            raise FeatureError("A helical sweep needs an axis: X, Y or a line in the sketch.")
        pitch, turns = require_number(merged, "pitch"), require_number(merged, "turns")
        if pitch <= 0 or not 0 < turns <= 500:
            raise FeatureError("The pitch must be above 0 and the turns between 0 and 500.")
        operation, target = _check_operation(merged)
        self.sketch_id, self.axis, self.pitch, self.turns = sketch_id, axis, pitch, turns
        self.left, self.operation, self.target = require_bool(merged, "left"), operation, target
        self.taper = require_number({"taper": 0.0, **merged}, "taper")
        if not -60.0 <= self.taper <= 60.0:
            raise FeatureError("The taper is an angle between -60 and 60 degrees.")

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketch": self.sketch_id, "axis": self.axis, "pitch": self.pitch, "turns": self.turns,
                "left": self.left, "operation": self.operation, "target": self.target, "taper": self.taper}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        source = _sketch_source(ctx, self.sketch_id, "swept")
        sk, plane = source.sketch, source.plane()
        if self.axis == "X":
            point, direction = (0.0, 0.0), (1.0, 0.0)
        elif self.axis == "Y":
            point, direction = (0.0, 0.0), (0.0, 1.0)
        elif self.axis in sk.lines:
            a, b = sk.points[sk.lines[self.axis].p1], sk.points[sk.lines[self.axis].p2]
            point, direction = (a.x, a.y), (b.x - a.x, b.y - a.y)
        else:
            raise FeatureError(f"The axis '{self.axis}' is not a line in '{source.name}'.")
        o, x, y = plane.origin, plane.x_dir, plane.y_dir
        p3 = tuple(o[i] + point[0] * x[i] + point[1] * y[i] for i in range(3))
        d3 = tuple(direction[0] * x[i] + direction[1] * y[i] for i in range(3))
        regions = [r for r in extract_regions(sk)]
        tool = ctx.kernel.helical_sweep(plane, regions, p3, d3, self.pitch, self.turns, self.left, self.taper)
        return _apply_operation(ctx, self, tool)


@register_feature
class ThreadHoleFeature(Feature):
    """Direct edit: a modeled thread (helical groove) cut into the bore of an existing round
    hole, found from any of its faces; ISO metric coarse or fine, UNC or UNF sizes, or a
    custom pitch."""

    type_name = "thread_hole"
    display_type = "Thread"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.face = "", {}
        self.size, self.pitch, self.depth, self.length, self.left = "M8", 1.25, 0.0, 0.0, False

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        specs = [ParamSpec("size", "Size", "choice", options=THREAD_SIZES)]
        if self.size == "custom":
            specs.append(ParamSpec("pitch", "Pitch (mm)", "length", 1e-3))
        return specs + [ParamSpec("depth", "Thread depth (mm, 0 = ISO)", "length", 0.0),
                        ParamSpec("length", "Thread length (mm, 0 = whole bore)", "length", 0.0),
                        ParamSpec("left", "Left-handed", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body that holds the hole.")
        face = _check_faces(merged.get("face"))
        if merged.get("size") not in dict(THREAD_SIZES):
            raise FeatureError("Unknown thread size.")
        values = {k: require_number(merged, k) for k in ("pitch", "depth", "length")}
        if values["pitch"] <= 0 or values["depth"] < 0 or values["length"] < 0:
            raise FeatureError("The pitch must be above 0; depth and length 0 or more.")
        self.target, self.face, self.size, self.left = merged["target"], face, merged["size"], require_bool(merged, "left")
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "face": dict(self.face), "size": self.size, "pitch": self.pitch,
                "depth": self.depth, "length": self.length, "left": self.left}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        pitch = COARSE_PITCH.get(self.size, self.pitch)
        return ctx.kernel.thread_hole(_body(ctx, self.target).result, self.face, pitch, self.depth, self.length,
                                      self.left)


@register_feature
class ThreadShaftFeature(ThreadHoleFeature):
    """Direct edit: a modeled external thread cut into a round shaft (boss, pin, screw
    shank) from its free end; same sizes as Thread hole."""

    type_name = "thread_shaft"
    display_type = "External thread"

    def param_specs(self) -> list[ParamSpec]:
        specs = super().param_specs()
        return [s if s.name != "depth" and s.name != "length" else
                ParamSpec(s.name, {"depth": "Thread depth (mm, 0 = ISO)",
                                   "length": "Thread length from the end (mm, 0 = whole shaft)"}[s.name], "length", 0.0)
                for s in specs]

    def compute(self, ctx: ComputeContext) -> Shape | None:
        pitch = COARSE_PITCH.get(self.size, self.pitch)
        return ctx.kernel.thread_shaft(_body(ctx, self.target).result, self.face, pitch, self.depth, self.length,
                                       self.left)


@register_feature
class EditCutFeature(Feature):
    """Direct edit of a straight-walled cut (square pocket, slot...) found from one wall or
    its floor: move it, grow every wall, lengthen or widen it, or set its depth."""

    type_name = "edit_cut"
    display_type = "Edit cut"
    produces_body = True
    KEYS = ("dx", "dy", "dz", "grow", "grow_length", "grow_width", "depth")

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.face = "", {}
        for k in self.KEYS:
            setattr(self, k, 0.0)

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("dx", "Move X (mm)", "length"), ParamSpec("dy", "Move Y (mm)", "length"),
                ParamSpec("dz", "Move Z (mm)", "length"),
                ParamSpec("grow", "Grow every wall (mm, - shrinks)", "length"),
                ParamSpec("grow_length", "Longer at each end (mm)", "length"),
                ParamSpec("grow_width", "Wider at each side (mm)", "length"),
                ParamSpec("depth", "Depth (mm, 0 = keep)", "length", 0.0)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body that holds the cut.")
        face = _check_faces(merged.get("face"))
        values = {k: require_number(merged, k) for k in self.KEYS}
        if values["depth"] < 0:
            raise FeatureError("The depth cannot be negative (0 keeps it).")
        if all(abs(values[k]) < 1e-4 for k in self.KEYS):
            raise FeatureError("Nothing to change: give a move, a resize or a depth.")
        self.target, self.face = merged["target"], face
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "face": dict(self.face), **{k: getattr(self, k) for k in self.KEYS}}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        changes = {k: getattr(self, k) for k in self.KEYS if abs(getattr(self, k)) >= 1e-4}
        return ctx.kernel.edit_cut(_body(ctx, self.target).result, self.face, changes)


@register_feature
class ResizeRoundFeature(Feature):
    """Direct edit: change the size of an existing fillet (whole tangent chain) or
    chamfer, found from one of its faces; works on imported solids too."""

    type_name = "resize_round"
    display_type = "Resize round"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.face = "", {}
        self.size, self.chamfer, self.second, self.end_size = 1.0, False, 0.0, 0.0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        if self.chamfer:
            return [ParamSpec("size", "Chamfer distance (mm, 0 = sharp)", "length", 0.0),
                    ParamSpec("second", "Second distance (mm, 0 = same)", "length", 0.0)]
        return [ParamSpec("size", "Fillet radius (mm, 0 = sharp)", "length", 0.0),
                ParamSpec("end_size", "End radius (mm, 0 = constant)", "length", 0.0)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body that holds the fillet or chamfer.")
        face = _check_faces(merged.get("face"))
        values = {k: require_number(merged, k) for k in ("size", "second", "end_size")}
        if any(v < 0 for v in values.values()):
            raise FeatureError("Sizes cannot be negative.")
        self.target, self.face, self.chamfer = merged["target"], face, bool(merged.get("chamfer"))
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "face": dict(self.face), "size": self.size, "chamfer": self.chamfer,
                "second": self.second, "end_size": self.end_size}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        return ctx.kernel.resize_round(_body(ctx, self.target).result, self.face, self.size, self.chamfer,
                                       self.second, self.end_size)


@register_feature
class StretchFeature(Feature):
    """Direct edit: the selected faces move as one rigid piece and the faces joining
    them to the rest stretch like rubber over a band; features beyond the band stay."""

    type_name = "stretch"
    display_type = "Stretch"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.faces = "", {}
        self.dx = self.dy = self.dz = self.rx = self.ry = self.rz = 0.0
        self.band, self.continuity = 0.0, "G1"
        self.rules: list[str] = []
        self.live_added = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("dx", "Move X (mm)", "length"), ParamSpec("dy", "Move Y (mm)", "length"),
                ParamSpec("dz", "Move Z (mm)", "length"),
                ParamSpec("rx", "Tilt about X (degrees)", "angle", -90.0, 90.0),
                ParamSpec("ry", "Tilt about Y (degrees)", "angle", -90.0, 90.0),
                ParamSpec("rz", "Tilt about Z (degrees)", "angle", -90.0, 90.0),
                ParamSpec("band", "Band length (mm, 0 = automatic)", "length", 0.0),
                ParamSpec("continuity", "Blend", "choice", options=(("G1", "Tangent (G1)"), ("G2", "Curvature (G2)")))]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body to stretch.")
        faces = _check_faces(merged.get("faces"))
        values = {k: require_number(merged, k) for k in ("dx", "dy", "dz", "rx", "ry", "rz", "band")}
        if values["band"] < 0:
            raise FeatureError("The band length cannot be negative (0 = automatic).")
        if any(abs(values[k]) > 90 for k in ("rx", "ry", "rz")):
            raise FeatureError("Tilts are limited to 90 degrees.")
        if math.hypot(values["dx"], values["dy"], values["dz"]) < 1e-4 and not any(
                abs(values[k]) > 1e-9 for k in ("rx", "ry", "rz")):
            raise FeatureError("Give a distance or an angle to stretch by.")
        if merged.get("continuity") not in ("G1", "G2"):
            raise FeatureError("Blend must be G1 or G2.")
        from forgecad.core.errors import KernelError
        from forgecad.kernel.interface import check_live_rules
        try:
            self.rules = check_live_rules(merged.get("rules"))
        except KernelError as exc:
            raise FeatureError(str(exc)) from None
        self.target, self.faces, self.continuity = merged["target"], faces, merged["continuity"]
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        out = {"target": self.target, "faces": dict(self.faces), "dx": self.dx, "dy": self.dy, "dz": self.dz,
               "rx": self.rx, "ry": self.ry, "rz": self.rz, "band": self.band, "continuity": self.continuity}
        if self.rules:
            out["rules"] = list(self.rules)
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        move = {k: getattr(self, k) for k in ("dx", "dy", "dz", "rx", "ry", "rz")}
        body = _body(ctx, self.target).result
        faces, self.live_added = _attached(ctx, self, body, self.faces), 0
        rules = _rules_for("move", self.rules)
        if rules:
            faces, self.live_added = ctx.kernel.live_faces(body, faces, rules)
        return ctx.kernel.stretch(body, faces, move, self.band, self.continuity)


@register_feature
class EditHoleFeature(Feature):
    """Direct edit of an existing hole, found from any one of its faces (also on
    imported solids): new diameter, depth or through, and head. Zero / "keep"
    leaves a value as it is."""

    type_name = "edit_hole"
    display_type = "Edit hole"
    produces_body = True
    HEADS = (("keep", "Keep"), ("none", "None (plain)"), ("counterbore", "Counterbore"), ("countersink", "Countersink"))
    THROUGH = (("keep", "Keep"), ("yes", "Through"), ("no", "Blind"))

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.face = "", {}
        self.diameter = self.depth = 0.0
        self.through, self.head = "keep", "keep"
        self.head_diameter, self.head_depth, self.head_angle = 0.0, 0.0, 90.0
        self.all_equal = False
        self.hole_count = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        specs = [ParamSpec("diameter", "Diameter (mm, 0 = keep)", "length", 0.0),
                 ParamSpec("all_equal", "Every hole of this size (live rule)", "bool"),
                 ParamSpec("through", "Through", "choice", options=self.THROUGH),
                 ParamSpec("depth", "Blind depth (mm, 0 = keep)", "length", 0.0),
                 ParamSpec("head", "Head", "choice", options=self.HEADS)]
        if self.head in ("counterbore", "countersink"):
            specs.append(ParamSpec("head_diameter", "Head diameter (mm)", "length", 0.0))
        if self.head == "counterbore":
            specs.append(ParamSpec("head_depth", "Counterbore depth (mm)", "length", 0.0))
        if self.head == "countersink":
            specs.append(ParamSpec("head_angle", "Countersink angle (degrees)", "angle", 1.0, 179.0))
        return specs

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body that holds the hole.")
        face = _check_faces(merged.get("face"))
        values = {k: require_number(merged, k) for k in ("diameter", "depth", "head_diameter", "head_depth",
                                                           "head_angle")}
        if values["diameter"] < 0 or values["depth"] < 0:
            raise FeatureError("Diameter and depth cannot be negative (0 keeps the current value).")
        if merged.get("through") not in dict(self.THROUGH) or merged.get("head") not in dict(self.HEADS):
            raise FeatureError("Unknown through or head choice.")
        if merged["through"] == "no" and values["depth"] <= 0:
            raise FeatureError("A blind hole needs a depth.")
        self.target, self.face = merged["target"], face
        self.through, self.head = merged["through"], merged["head"]
        self.all_equal = bool(merged.get("all_equal", False))
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "face": dict(self.face), "diameter": self.diameter, "depth": self.depth,
                "through": self.through, "head": self.head, "head_diameter": self.head_diameter,
                "head_depth": self.head_depth, "head_angle": self.head_angle, "all_equal": self.all_equal}

    def changes(self) -> dict:
        out: dict[str, Any] = {}
        if self.diameter > 0:
            out["diameter"] = self.diameter
        if self.through != "keep":
            out["through"] = self.through == "yes"
        if self.depth > 0 and self.through != "yes":
            out["depth"] = self.depth
        if self.head == "none":
            out["head"] = "none"
        elif self.head == "counterbore":
            out["head"] = {"type": "counterbore", "diameter": self.head_diameter, "depth": self.head_depth}
        elif self.head == "countersink":
            out["head"] = {"type": "countersink", "diameter": self.head_diameter, "angle": self.head_angle}
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape = _body(ctx, self.target).result
        face = _attached(ctx, self, shape, self.face, "face")
        holes = ctx.kernel.equal_holes(shape, face) if self.all_equal else [face]
        for face in holes:          # each hole is found by its own wall, which earlier edits leave alone
            shape = ctx.kernel.edit_hole(shape, face, self.changes())
        self.hole_count = len(holes)
        return shape


@register_feature
class EditHolePatternFeature(Feature):
    """Respace or resize a whole pattern of existing holes (also on imported solids),
    found from one wall: a bolt circle's diameter and turn, a row's or grid's spacing, the
    holes' diameter. Zero keeps a value."""

    type_name = "edit_hole_pattern"
    display_type = "Edit hole pattern"
    produces_body = True
    KEYS = ("bolt_diameter", "rotate", "spacing", "spacing2", "diameter")

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.face, self.pattern = "", {}, "circle"
        for k in self.KEYS:
            setattr(self, k, 0.0)
        self.found = ""

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        specs = {"circle": [ParamSpec("bolt_diameter", "Bolt circle diameter (mm, 0 = keep)", "length", 0.0),
                            ParamSpec("rotate", "Turn the pattern (degrees)", "angle", -360.0, 360.0)],
                 "row": [ParamSpec("spacing", "Spacing (mm, 0 = keep)", "length", 0.0)],
                 "grid": [ParamSpec("spacing", "Spacing along (mm, 0 = keep)", "length", 0.0),
                          ParamSpec("spacing2", "Spacing across (mm, 0 = keep)", "length", 0.0)]}.get(self.pattern, [])
        return specs + [ParamSpec("diameter", "Hole diameter (mm, 0 = keep)", "length", 0.0)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body that holds the holes.")
        face = _check_faces(merged.get("face"))
        if merged.get("pattern") not in ("circle", "row", "grid", "group"):
            raise FeatureError("The pattern is a bolt circle, a row, a grid or a group of holes.")
        values = {k: require_number(merged, k) for k in self.KEYS}
        if any(values[k] < 0 for k in ("bolt_diameter", "spacing", "spacing2", "diameter")):
            raise FeatureError("Sizes cannot be negative (0 keeps the current value).")
        self.target, self.face, self.pattern = merged["target"], face, merged["pattern"]
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "face": dict(self.face), "pattern": self.pattern,
                **{k: getattr(self, k) for k in self.KEYS}}

    def changes(self) -> dict:
        out = {}
        if self.pattern == "circle":
            if self.bolt_diameter > 0:
                out["radius"] = self.bolt_diameter / 2
            if self.rotate:
                out["rotate"] = self.rotate
        elif self.pattern in ("row", "grid"):
            if self.spacing > 0:
                out["spacing"] = self.spacing
            if self.pattern == "grid" and self.spacing2 > 0:
                out["spacing2"] = self.spacing2
        if self.diameter > 0:
            out["diameter"] = self.diameter
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        from forgecad.core.hole_patterns import describe
        shape = _body(ctx, self.target).result
        face = _attached(ctx, self, shape, self.face, "face")
        changes = self.changes()
        if not changes:
            raise FeatureError("Nothing to change: give a new size, spacing or turn.")
        result, found = ctx.kernel.edit_hole_pattern(shape, face, changes)
        self.found = describe(found)
        return result


@register_feature
class TextFeature(Feature):
    """Text engraved into (cut) or raised from (add) a flat face of a body: a system font,
    capital-letter height, depth, position (u, v from the face's centre along the face's
    X and Y), angle and alignment."""

    type_name = "text"
    display_type = "Text"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target, self.face, self.text, self.font = "", {}, "TEXT", ""
        self.height, self.depth, self.u, self.v, self.angle = 5.0, 0.5, 0.0, 0.0, 0.0
        self.operation, self.bold, self.align = "cut", False, "center"

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("text", "Text", "text"), ParamSpec("font", "Font (blank = default)", "text"),
                ParamSpec("height", "Letter height (mm)", "length", 0.01),
                ParamSpec("depth", "Depth / height of the letters (mm)", "length", 0.001),
                ParamSpec("operation", "Engrave or raise", "choice", options=(("cut", "Engrave (cut)"),
                                                                             ("add", "Raise (emboss)"))),
                ParamSpec("u", "Along the face (mm from centre)", "length"),
                ParamSpec("v", "Across the face (mm from centre)", "length"),
                ParamSpec("angle", "Angle (degrees)", "angle", -360.0, 360.0),
                ParamSpec("align", "Align", "choice", options=(("center", "Centre"), ("left", "Left"),
                                                               ("right", "Right"))),
                ParamSpec("bold", "Bold", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Choose the body to put the text on.")
        face = _check_faces(merged.get("face"))
        text = merged.get("text")
        if not isinstance(text, str) or not text.strip():
            raise FeatureError("Type the text.")
        if merged.get("operation") not in ("cut", "add") or merged.get("align") not in ("center", "left", "right"):
            raise FeatureError("Text is engraved (cut) or raised (add), aligned left, center or right.")
        values = {k: require_number(merged, k) for k in ("height", "depth", "u", "v", "angle")}
        if values["height"] <= 0 or values["depth"] <= 0:
            raise FeatureError("The letter height and depth must be more than zero.")
        self.target, self.face, self.text = merged["target"], face, text
        self.font = str(merged.get("font") or "")
        self.operation, self.align, self.bold = merged["operation"], merged["align"], require_bool(merged, "bold")
        for k, v in values.items():
            setattr(self, k, v)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "face": dict(self.face), "text": self.text, "font": self.font,
                "height": self.height, "depth": self.depth, "u": self.u, "v": self.v, "angle": self.angle,
                "operation": self.operation, "align": self.align, "bold": self.bold}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        from forgecad.core.text_outline import outlines
        from forgecad.kernel.types import PolyLoop, Region
        body = _body(ctx, self.target).result
        face = _attached(ctx, self, body, self.face, "face")
        plane = ctx.kernel.face_frame(body, face)
        try:
            shapes = outlines(self.text, self.height, self.font, self.bold, self.align, self.angle, self.u, self.v)
        except ForgeCadError as exc:
            raise FeatureError(str(exc)) from None
        regions = [Region(PolyLoop(tuple(o)), tuple(PolyLoop(tuple(h)) for h in hs)) for o, hs in shapes]
        if self.operation == "cut":
            tool = ctx.kernel.extrude(plane, regions, -self.depth, self.depth + 0.01)
            return ctx.kernel.boolean("subtract", body, [tool])
        tool = ctx.kernel.extrude(plane, regions, -0.01, self.depth + 0.01)
        return ctx.kernel.boolean("union", body, [tool])


HOLE_KINDS = ("simple", "counterbore", "countersink")


@register_feature
class HoleFeature(Feature):
    """Holes at the centres of the circles in a sketch, cut into a body.

    The sketch circles only mark positions; the hole size comes from the
    parameters. Holes start at the sketch plane and go in the direction
    opposite to the plane normal (into a body below the sketch), or along
    the normal when reversed. depth 0 means through everything.
    """

    type_name = "hole"
    display_type = "Hole"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketch_id = ""
        self.target = ""
        self.kind = "simple"
        self.diameter = 6.6
        self.depth = 0.0
        self.counterbore_diameter = 11.0
        self.counterbore_depth = 6.4
        self.countersink_diameter = 13.44
        self.countersink_angle = 90.0
        self.reversed = False
        self.label = ""          # e.g. "M6 clearance (normal)"
        self.count = 0

    def dependencies(self) -> list[str]:
        return [self.sketch_id, self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        specs = [ParamSpec("diameter", "Diameter (mm)", "length", 1e-3),
                 ParamSpec("depth", "Depth (mm, 0 = through all)", "length", 0.0)]
        if self.kind == "counterbore":
            specs += [ParamSpec("counterbore_diameter", "Counterbore diameter (mm)", "length", 1e-3),
                      ParamSpec("counterbore_depth", "Counterbore depth (mm)", "length", 1e-3)]
        if self.kind == "countersink":
            specs += [ParamSpec("countersink_diameter", "Countersink diameter (mm)", "length", 1e-3),
                      ParamSpec("countersink_angle", "Countersink angle (degrees)", "angle", 1.0, 179.0)]
        return specs + [ParamSpec("reversed", "Reverse direction", "bool")]

    _NUMBERS = ("diameter", "depth", "counterbore_diameter", "counterbore_depth",
                "countersink_diameter", "countersink_angle")

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        for key in ("sketch", "target"):
            if not isinstance(merged.get(key), str) or not merged[key]:
                raise FeatureError(f"A hole needs a {key if key == 'sketch' else 'target body'}.")
        if merged.get("kind") not in HOLE_KINDS:
            raise FeatureError("The hole type must be simple, counterbore or countersink.")
        values = {k: require_number(merged, k) for k in self._NUMBERS}
        if values["diameter"] <= 0 or values["depth"] < 0:
            raise FeatureError("The hole diameter must be positive and the depth not negative.")
        if merged["kind"] == "counterbore":
            if values["counterbore_diameter"] <= values["diameter"] or values["counterbore_depth"] <= 0:
                raise FeatureError("The counterbore must be wider than the hole and have a depth.")
            if values["depth"] and values["counterbore_depth"] >= values["depth"]:
                raise FeatureError("The counterbore must be shallower than the hole.")
        if merged["kind"] == "countersink":
            if values["countersink_diameter"] <= values["diameter"]:
                raise FeatureError("The countersink must be wider than the hole.")
            if not 1.0 <= values["countersink_angle"] <= 179.0:
                raise FeatureError("The countersink angle must be between 1 and 179 degrees.")
        rev = require_bool(merged, "reversed")
        self.sketch_id, self.target, self.kind = merged["sketch"], merged["target"], merged["kind"]
        for k, v in values.items():
            setattr(self, k, v)
        self.reversed, self.label = rev, str(merged.get("label", ""))

    def params_to_dict(self) -> dict[str, Any]:
        out = {"sketch": self.sketch_id, "target": self.target, "kind": self.kind,
               "reversed": self.reversed, "label": self.label}
        out.update({k: getattr(self, k) for k in self._NUMBERS})
        return out

    def profile(self, through_depth: float, lead: float = 0.0) -> list[tuple[float, float]]:
        """Half cross-section (radius, depth) of one hole, closed along the axis.

        Depths are measured from the sketch plane. `lead` extends the hole above
        the plane at its widest radius (used by through-all holes so they break
        the surface cleanly) without changing counterbore or countersink depths.
        """
        import math
        r = self.diameter / 2
        depth = self.depth or through_depth
        if self.kind == "counterbore":
            top = self.counterbore_diameter / 2
            body = [(top, self.counterbore_depth), (r, self.counterbore_depth)]
        elif self.kind == "countersink":
            top = self.countersink_diameter / 2
            sink = (top - r) / math.tan(math.radians(self.countersink_angle) / 2)
            if sink >= depth:
                raise FeatureError("The countersink is deeper than the hole.")
            body = [(r, sink)]
        else:
            top, body = r, []
        pts = [(0.0, -lead), (top, -lead)]
        if lead:
            pts.append((top, 0.0))
        pts += body + [(r, depth), (0.0, depth)]
        # Drop duplicates and points in the middle of a straight run.
        out = [pts[0]]
        for p in pts[1:]:
            if p != out[-1]:
                out.append(p)
        keep = []
        for i, p in enumerate(out):
            a, b = out[i - 1], out[(i + 1) % len(out)]
            if abs((p[0] - a[0]) * (b[1] - a[1]) - (p[1] - a[1]) * (b[0] - a[0])) > 1e-12:
                keep.append(p)
        return [(u, v + lead) for u, v in keep]

    def compute(self, ctx: ComputeContext) -> Shape | None:
        from forgecad.kernel.types import PolyLoop, Region
        source = _sketch_source(ctx, self.sketch_id, "used for holes")
        body = _body(ctx, self.target)
        circles = [cid for cid in source.sketch.circles if cid not in source.sketch.construction]
        if not circles:
            raise FeatureError(f"'{source.name}' has no circles to mark hole positions.")
        b = body.signature.bbox if body.signature else (0, 0, 0, 0, 0, 0)
        span = ((b[3] - b[0]) ** 2 + (b[4] - b[1]) ** 2 + (b[5] - b[2]) ** 2) ** 0.5
        plane = source.plane()
        n = plane.normal
        down = (n[0], n[1], n[2]) if self.reversed else (-n[0], -n[1], -n[2])
        # Through-all holes also start a little above the sketch plane so they
        # cleanly break the surface even if it does not lie exactly on the plane.
        lead = 0.0 if self.depth else max(1.0, 0.01 * span)
        pts = self.profile(2 * span + 1.0, lead)
        tools = []
        for cid in circles:
            c = source.sketch.points[source.sketch.circles[cid].center]
            origin = plane.to_3d(c.x, c.y)
            origin = tuple(origin[i] - down[i] * lead for i in range(3))
            # A plane through the hole axis: x along the sketch X, y along the drilling direction.
            x = plane.x_dir
            normal = (down[1] * x[2] - down[2] * x[1], down[2] * x[0] - down[0] * x[2], down[0] * x[1] - down[1] * x[0])
            normal = tuple(-v for v in normal)
            section = Plane(origin, x, normal)
            tools.append(ctx.kernel.revolve(section, [Region(PolyLoop(tuple(pts)))], (0.0, 0.0), (0.0, 1.0), 360.0))
        self.count = len(tools)
        return ctx.kernel.boolean("subtract", body.result, tools)


def _check_faces(faces) -> dict:
    from forgecad.core.errors import KernelError
    from forgecad.kernel.interface import check_face_selector
    try:
        check_face_selector(faces)
    except KernelError as exc:
        raise FeatureError(str(exc)) from None
    return dict(faces)


@register_feature
class PushPullFeature(Feature):
    """Direct edit: move flat faces of a body along their normals (+ adds, - removes),
    by a distance or, when `up_to` holds a face rule, until they reach that face."""

    type_name = "push_pull"
    display_type = "Push/pull"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.faces: dict = {"select": "plane", "normal": "Z"}
        self.distance = 1.0
        self.up_to: dict | None = None
        self.symmetric = False
        self.rules: list[str] = []
        self.face_count = 0
        self.live_added = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        if self.up_to:
            return []
        return [ParamSpec("distance", "Distance (mm, + adds, - removes)", "length"),
                ParamSpec("symmetric", "Symmetric (move the mirror face too)", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Push/pull needs a target body.")
        up_to = merged.get("up_to")
        up_to = _check_faces(up_to) if up_to else None
        distance = require_number(merged, "distance")
        if abs(distance) < 1e-9 and up_to is None:
            raise FeatureError("The push/pull distance cannot be zero.")
        self.target, self.faces, self.distance = merged["target"], _check_faces(merged.get("faces")), distance
        self.up_to = up_to
        self.symmetric = bool(merged.get("symmetric", False))
        if self.symmetric and up_to:
            raise FeatureError("Symmetric push/pull moves by a distance, not up to a face.")
        from forgecad.core.errors import KernelError
        from forgecad.kernel.interface import check_live_rules
        try:
            self.rules = check_live_rules(merged.get("rules"))
        except KernelError as exc:
            raise FeatureError(str(exc)) from None

    def params_to_dict(self) -> dict[str, Any]:
        out = {"target": self.target, "faces": dict(self.faces), "distance": self.distance}
        if self.up_to:
            out["up_to"] = dict(self.up_to)
        out["symmetric"] = self.symmetric
        if self.rules:
            out["rules"] = list(self.rules)
        return out

    def compute(self, ctx: ComputeContext) -> Shape | None:
        body = _body(ctx, self.target).result
        faces, self.live_added = _attached(ctx, self, body, self.faces), 0
        rules = _rules_for("offset", self.rules)
        if rules:
            # live rules are applied to the body as it is now, so faces that became
            # coplanar or equal upstream move along too
            faces, self.live_added = ctx.kernel.live_faces(body, faces, rules)
        if self.up_to:
            shape, self.face_count = ctx.kernel.push_pull_up_to(body, faces, self.up_to)
        else:
            faces = ctx.kernel.symmetric_faces(body, faces) if self.symmetric else faces
            shape, self.face_count = ctx.kernel.push_pull(body, faces, self.distance)
        return shape


@register_feature
class RemoveFacesFeature(Feature):
    """Direct edit: delete faces (holes, bosses, fillets...) and heal the gap."""

    type_name = "remove_faces"
    display_type = "Remove faces"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.faces: dict = {"select": "cylinder"}
        self.face_count = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("Remove faces needs a target body.")
        self.target, self.faces = merged["target"], _check_faces(merged.get("faces"))

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "faces": dict(self.faces)}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape, self.face_count = ctx.kernel.remove_faces(_body(ctx, self.target).result, self.faces)
        return shape


@register_feature
class ShellFeature(Feature):
    """Hollow a body to a wall thickness, leaving the faces chosen by a face rule open."""

    type_name = "shell"
    display_type = "Shell"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.faces: dict = {"select": "plane", "normal": "Z"}
        self.thickness = 2.0
        self.face_count = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("thickness", "Wall thickness (mm)", "length", 1e-3)]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("A shell needs a target body.")
        thickness = require_number(merged, "thickness")
        if thickness <= 0:
            raise FeatureError("The wall thickness must be greater than zero.")
        self.target, self.faces, self.thickness = merged["target"], _check_faces(merged.get("faces")), thickness

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "faces": dict(self.faces), "thickness": self.thickness}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape, self.face_count = ctx.kernel.shell(_body(ctx, self.target).result, self.faces, self.thickness)
        return shape


@register_feature
class LoftFeature(Feature):
    """Solid through the closed profiles of two or more sketches, in order."""

    type_name = "loft"
    display_type = "Loft"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketches: list[str] = []
        self.ruled = False
        self.operation = "new"
        self.target = ""

    def dependencies(self) -> list[str]:
        return list(self.sketches) + ([self.target] if self.target else [])

    def consumes(self) -> list[str]:
        return [self.target] if self.target else []

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("ruled", "Straight (ruled) sides", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        sketches = merged.get("sketches")
        if not isinstance(sketches, list) or len(sketches) < 2 or not all(isinstance(x, str) and x for x in sketches):
            raise FeatureError("A loft needs at least two sketches.")
        if len(set(sketches)) != len(sketches):
            raise FeatureError("Each sketch can be used only once in a loft.")
        operation, target = _check_operation(merged)
        self.sketches, self.ruled = list(sketches), require_bool(merged, "ruled")
        self.operation, self.target = operation, target

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketches": list(self.sketches), "ruled": self.ruled, "operation": self.operation,
                "target": self.target}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        sections = []
        for sid in self.sketches:
            src = _sketch_source(ctx, sid, "lofted")
            regions = extract_regions(src.sketch)
            if len(regions) != 1 or regions[0].holes:
                raise FeatureError(f"'{src.name}' must contain exactly one closed shape without holes for a loft.")
            sections.append((src.plane(), regions[0].outer))
        tool = ctx.kernel.loft(sections, self.ruled)
        return _apply_operation(ctx, self, tool)


@register_feature
class DraftFeature(Feature):
    """Tilt faces (face rule) by an angle about a neutral plane, e.g. for moulding or casting."""

    type_name = "draft"
    display_type = "Draft"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.target = ""
        self.faces: dict = {"select": "plane", "normal": "X"}
        self.angle = 3.0
        self.pull = "Z"
        self.neutral = 0.0
        self.face_count = 0

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("angle", "Angle (degrees, + narrows along pull)", "angle", -44.0, 44.0),
                ParamSpec("neutral", "Neutral plane coordinate (mm)", "length")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        if not isinstance(merged.get("target"), str) or not merged["target"]:
            raise FeatureError("A draft needs a target body.")
        angle = require_number(merged, "angle")
        if not 0 < abs(angle) < 45:
            raise FeatureError("The draft angle must be between 0 and 45 degrees.")
        if merged.get("pull") not in ("X", "Y", "Z"):
            raise FeatureError("The pull direction must be X, Y or Z.")
        self.target, self.faces, self.angle = merged["target"], _check_faces(merged.get("faces")), angle
        self.pull, self.neutral = merged["pull"], require_number(merged, "neutral")

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "faces": dict(self.faces), "angle": self.angle,
                "pull": self.pull, "neutral": self.neutral}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape, self.face_count = ctx.kernel.draft(_body(ctx, self.target).result, self.faces,
                                                  self.angle, self.pull, self.neutral)
        return shape


@register_feature
class SweepFeature(Feature):
    """Sweep the closed profile of one sketch along the line/arc chain of another."""

    type_name = "sweep"
    display_type = "Sweep"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.profile = ""
        self.path = ""
        self.operation = "new"
        self.target = ""

    def dependencies(self) -> list[str]:
        return [self.profile, self.path] + ([self.target] if self.target else [])

    def consumes(self) -> list[str]:
        return [self.target] if self.target else []

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        for key in ("profile", "path"):
            if not isinstance(merged.get(key), str) or not merged[key]:
                raise FeatureError(f"A sweep needs a {key} sketch.")
        if merged["profile"] == merged["path"]:
            raise FeatureError("The profile and the path must be different sketches.")
        operation, target = _check_operation(merged)
        self.profile, self.path, self.operation, self.target = merged["profile"], merged["path"], operation, target

    def params_to_dict(self) -> dict[str, Any]:
        return {"profile": self.profile, "path": self.path, "operation": self.operation, "target": self.target}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        from forgecad.sketch.profiles import extract_path
        prof = _sketch_source(ctx, self.profile, "swept")
        path = _sketch_source(ctx, self.path, "used as a path")
        regions = extract_regions(prof.sketch)
        if len(regions) != 1:
            raise FeatureError(f"'{prof.name}' must contain exactly one closed profile to sweep.")
        tool = ctx.kernel.sweep(prof.plane(), regions[0], path.plane(), extract_path(path.sketch))
        return _apply_operation(ctx, self, tool)
