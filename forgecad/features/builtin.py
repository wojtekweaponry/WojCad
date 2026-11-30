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
        self.edge_count = 0

    @property
    def display_kind(self) -> str:
        return "Chamfer" if self.chamfer else "Fillet"

    def dependencies(self) -> list[str]:
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def param_specs(self) -> list[ParamSpec]:
        return [ParamSpec("size", "Radius / distance (mm)", "length", 1e-6)]

    def set_params(self, params: dict[str, Any]) -> None:
        from forgecad.core.errors import KernelError
        from forgecad.kernel.interface import check_edge_selector
        merged = {**self.params_to_dict(), **params}
        target = merged.get("target")
        if not isinstance(target, str) or not target:
            raise FeatureError("A fillet needs a target body.")
        size = require_number(merged, "size")
        if size <= 0:
            raise FeatureError("The fillet radius or chamfer distance must be greater than zero.")
        chamfer = require_bool(merged, "chamfer")
        edges = merged.get("edges")
        try:
            check_edge_selector(edges)
        except KernelError as exc:
            raise FeatureError(str(exc)) from None
        self.target, self.size, self.chamfer, self.edges = target, size, chamfer, dict(edges)

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "size": self.size, "chamfer": self.chamfer, "edges": dict(self.edges)}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        shape, self.edge_count = ctx.kernel.fillet(_body(ctx, self.target).result, self.edges,
                                                   self.size, self.chamfer)
        return shape


@register_feature
class PatternFeature(Feature):
    """Linear pattern, circular pattern or mirror of a body, merged with the original.

    kind "linear":   dx, dy, dz spacing between copies, count (total, including the original)
    kind "circular": axis X/Y/Z through the origin, count, angle (total sweep, 360 = full circle)
    kind "mirror":   plane XY/XZ/YZ through the origin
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
        return [self.target]

    def consumes(self) -> list[str]:
        return [self.target]

    def set_params(self, params: dict[str, Any]) -> None:
        merged = {**self.params_to_dict(), **params}
        target, kind, options = merged.get("target"), merged.get("kind"), merged.get("options")
        if not isinstance(target, str) or not target:
            raise FeatureError("A pattern needs a target body.")
        if kind not in ("linear", "circular", "mirror") or not isinstance(options, dict):
            raise FeatureError("The pattern kind must be linear, circular or mirror.")
        o = dict(options)
        if kind in ("linear", "circular"):
            count = o.get("count")
            if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= 1000:
                raise FeatureError("A pattern needs a count between 2 and 1000 (including the original).")
        if kind == "linear":
            for k in ("dx", "dy", "dz"):
                o[k] = require_number(o, k)
            if abs(o["dx"]) + abs(o["dy"]) + abs(o["dz"]) < 1e-9:
                raise FeatureError("The pattern spacing cannot be zero.")
        elif kind == "circular":
            if o.get("axis") not in ("X", "Y", "Z"):
                raise FeatureError("A circular pattern needs an axis: X, Y or Z.")
            o["angle"] = require_number({**{"angle": 360.0}, **o}, "angle")
            if not 0 < abs(o["angle"]) <= 360:
                raise FeatureError("The circular pattern angle must be more than 0 and at most 360.")
        elif o.get("plane") not in ("XY", "XZ", "YZ"):
            raise FeatureError("A mirror needs a plane: XY, XZ or YZ.")
        self.target, self.kind, self.options = target, kind, o

    def params_to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "kind": self.kind, "options": dict(self.options)}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        base = _body(ctx, self.target).result
        k, o = ctx.kernel, self.options
        if self.kind == "mirror":
            copies = [k.transform(base, "mirror", {"plane": o["plane"]})]
        elif self.kind == "linear":
            copies = [k.transform(base, "translate", {"dx": o["dx"] * i, "dy": o["dy"] * i, "dz": o["dz"] * i})
                      for i in range(1, o["count"])]
        else:
            n, angle = o["count"], o["angle"]
            step = angle / n if abs(abs(angle) - 360.0) < 1e-9 else angle / (n - 1)
            copies = [k.transform(base, "rotate", {"axis": o["axis"], "angle": step * i}) for i in range(1, n)]
        return k.boolean("union", base, copies)
