"""The Milestone 1 command set."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from forgecad.commands.base import Command, register_command
from forgecad.core.errors import CommandError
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
    name = "create_sketch"
    label = "Create sketch"
    plane: str = "XY"

    def validate(self, document) -> None:
        if self.plane not in STANDARD_PLANES:
            raise CommandError(f"Unknown plane '{self.plane}'. Use one of {', '.join(STANDARD_PLANES)}.")

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature("sketch", document.new_feature_id(),
                                 document.unique_name("Sketch"), {"plane": self.plane})
        document.add_feature(feature)
        return {"feature_id": feature.id}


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
class RemoveSketchEntities(Command):
    name = "sketch_remove_entities"
    label = "Delete sketch geometry"
    sketch_id: str = ""
    entity_ids: list[str] = field(default_factory=list)

    def validate(self, document) -> None:
        sk = _sketch(document, self.sketch_id).sketch
        missing = [e for e in self.entity_ids if e not in sk.lines and e not in sk.circles]
        if missing or not self.entity_ids:
            raise CommandError("Nothing to delete: " + (", ".join(missing) + " not found." if missing
                                                        else "no geometry selected."))

    def apply(self, document, kernel) -> dict[str, Any]:
        return {"removed": _sketch(document, self.sketch_id).sketch.remove(self.entity_ids)}


@register_command
@dataclass
class CreateExtrude(Command):
    name = "create_extrude"
    label = "Extrude"
    sketch_id: str = ""
    distance: float = 10.0
    reversed: bool = False
    symmetric: bool = False

    def validate(self, document) -> None:
        _sketch(document, self.sketch_id)

    def apply(self, document, kernel) -> dict[str, Any]:
        feature = create_feature(
            "extrude", document.new_feature_id(), document.unique_name("Extrude"),
            {"sketch": self.sketch_id, "distance": self.distance,
             "reversed": self.reversed, "symmetric": self.symmetric})
        document.add_feature(feature)
        return {"feature_id": feature.id}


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
class ImportStep(Command):
    """Read a STEP file and add its geometry as a non-parametric body."""

    name = "import_step"
    label = "Import STEP"
    path: str = ""

    def validate(self, document) -> None:
        if not os.path.isfile(self.path):
            raise CommandError(f"File not found: {self.path}")

    def apply(self, document, kernel) -> dict[str, Any]:
        shape = kernel.import_step(self.path)
        problems = kernel.check(shape)
        if problems:
            raise CommandError(f"'{os.path.basename(self.path)}' contains invalid geometry ("
                               + "; ".join(problems) + "). It was not imported.")
        feature = create_feature(
            "imported_body", document.new_feature_id(), document.unique_name("Import"),
            {"source": os.path.basename(self.path), "brep": kernel.serialize(shape)})
        document.add_feature(feature)
        return {"feature_id": feature.id}
