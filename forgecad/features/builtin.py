"""Built-in feature types for Milestone 1: Sketch, Extrude, Imported body."""
from __future__ import annotations

from typing import Any

from forgecad.core.errors import FeatureError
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
        self.sketch = Sketch()

    def plane(self) -> Plane:
        return STANDARD_PLANES[self.plane_name]

    def dependencies(self) -> list[str]:
        return []

    def set_params(self, params: dict[str, Any]) -> None:
        plane = params.get("plane", self.plane_name)
        if plane not in STANDARD_PLANES:
            raise FeatureError(
                f"Unknown sketch plane '{plane}'. Choose one of {', '.join(STANDARD_PLANES)}.")
        sketch = Sketch.from_dict(params["sketch"]) if "sketch" in params else self.sketch
        self.plane_name, self.sketch = plane, sketch

    def params_to_dict(self) -> dict[str, Any]:
        return {"plane": self.plane_name, "sketch": self.sketch.to_dict()}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        return ctx.kernel.wireframe(self.plane(), self.sketch.segments(), self.sketch.circle_tuples(),
                                    self.sketch.arc_tuples())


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
        self.operation = "new"
        self.target = ""

    def dependencies(self) -> list[str]:
        return [self.sketch_id] + ([self.target] if self.target else [])

    def consumes(self) -> list[str]:
        return [self.target] if self.target else []

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("distance", "Distance (mm)", "length", MIN_EXTRUDE),
                ParamSpec("reversed", "Reverse direction", "bool"),
                ParamSpec("symmetric", "Symmetric about sketch plane", "bool")]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        sketch_id = merged.get("sketch")
        if not isinstance(sketch_id, str) or not sketch_id:
            raise FeatureError("An extrusion needs a sketch.")
        distance = require_number(merged, "distance")
        if distance < MIN_EXTRUDE:
            raise FeatureError("The extrusion distance must be greater than zero.")
        rev, sym = require_bool(merged, "reversed"), require_bool(merged, "symmetric")
        operation, target = _check_operation(merged)
        self.sketch_id, self.distance, self.reversed, self.symmetric = sketch_id, distance, rev, sym
        self.operation, self.target = operation, target

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketch": self.sketch_id, "distance": self.distance,
                "reversed": self.reversed, "symmetric": self.symmetric,
                "operation": self.operation, "target": self.target}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        source = _sketch_source(ctx, self.sketch_id, "extruded")
        regions = extract_regions(source.sketch)
        if self.symmetric:
            start = -self.distance / 2.0
        elif self.reversed:
            start = -self.distance
        else:
            start = 0.0
        tool = ctx.kernel.extrude(source.plane(), regions, start, self.distance)
        return _apply_operation(ctx, self, tool)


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

    def dependencies(self) -> list[str]:
        return [self.target, *self.tools]

    def consumes(self) -> list[str]:
        return [self.target, *self.tools]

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

    def params_to_dict(self) -> dict[str, Any]:
        return {"operation": self.operation, "target": self.target, "tools": list(self.tools)}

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
