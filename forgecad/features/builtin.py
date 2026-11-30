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


@register_feature
class ExtrudeFeature(Feature):
    """Additive extrusion of a sketch into a new body."""

    type_name = "extrude"
    display_type = "Extrude"
    produces_body = True

    def __init__(self, feature_id: str, name: str):
        super().__init__(feature_id, name)
        self.sketch_id = ""
        self.distance = 10.0
        self.reversed = False
        self.symmetric = False

    def dependencies(self) -> list[str]:
        return [self.sketch_id]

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
        self.sketch_id, self.distance, self.reversed, self.symmetric = sketch_id, distance, rev, sym

    def params_to_dict(self) -> dict[str, Any]:
        return {"sketch": self.sketch_id, "distance": self.distance,
                "reversed": self.reversed, "symmetric": self.symmetric}

    def compute(self, ctx: ComputeContext) -> Shape | None:
        source = ctx.feature(self.sketch_id)
        if not isinstance(source, SketchFeature):
            raise FeatureError(f"'{source.name}' is not a sketch and cannot be extruded.")
        regions = extract_regions(source.sketch)
        if self.symmetric:
            start = -self.distance / 2.0
        elif self.reversed:
            start = -self.distance
        else:
            start = 0.0
        return ctx.kernel.extrude(source.plane(), regions, start, self.distance)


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
