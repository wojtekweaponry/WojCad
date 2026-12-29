# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Feature base class and the feature registry.

A feature is one step in the model history. It owns validated parameters,
declares which earlier features it depends on, and knows how to compute its
result through the kernel interface. New modeling operations are added by
subclassing Feature and decorating the class with @register_feature; nothing
else in the application needs to change for the engine, the file format, the
command API and the property editor to pick it up.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar

from forgecad.core.errors import DocumentError, FeatureError
from forgecad.kernel.types import Shape, ShapeSignature

if TYPE_CHECKING:  # pragma: no cover
    from forgecad.document.document import Document
    from forgecad.kernel.interface import GeometryKernel


class FeatureStatus(Enum):
    PENDING = "Not computed"
    OK = "OK"
    FAILED = "Failed"
    BLOCKED = "Blocked by an earlier feature"
    SUPPRESSED = "Suppressed"


@dataclass(frozen=True)
class ParamSpec:
    """Describes one user-editable parameter, for generic property editors."""

    name: str
    label: str
    kind: str                 # "length" | "angle" | "bool" | "choice" | "text"
    minimum: float | None = None
    maximum: float | None = None
    options: tuple[tuple[str, str], ...] = ()   # (value, label) for "choice"


@dataclass
class ComputeContext:
    document: "Document"
    kernel: "GeometryKernel"

    def feature(self, feature_id: str) -> "Feature":
        found = self.document.find(feature_id)
        if found is None:
            raise FeatureError(f"A required feature ({feature_id}) no longer exists.")
        return found


class Feature(ABC):
    type_name: ClassVar[str] = ""
    display_type: ClassVar[str] = ""
    produces_body: ClassVar[bool] = False

    def __init__(self, feature_id: str, name: str):
        self.id = feature_id
        self.name = name
        self.suppressed = False
        # Computed state (never saved as model data):
        self.status = FeatureStatus.PENDING
        self.message = ""
        self.result: Shape | None = None       # last successfully computed shape
        self.result_is_stale = False           # True when `result` predates a failure
        self.signature: ShapeSignature | None = None

    # --- to be implemented by feature types -------------------------------
    @abstractmethod
    def dependencies(self) -> list[str]: ...

    @abstractmethod
    def compute(self, ctx: ComputeContext) -> Shape | None: ...

    @abstractmethod
    def params_to_dict(self) -> dict[str, Any]: ...

    @abstractmethod
    def set_params(self, params: dict[str, Any]) -> None:
        """Validate and apply parameters atomically. Raise FeatureError if invalid."""

    def param_specs(self) -> list[ParamSpec]:
        return []

    def consumes(self) -> list[str]:
        """Bodies this feature takes over (e.g. the body a cut is made in). Those
        bodies are no longer shown or exported once this feature has a shape."""
        return []

    # --- persistence ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type_name, "name": self.name,
                "suppressed": self.suppressed, "params": self.params_to_dict()}


_REGISTRY: dict[str, type[Feature]] = {}


def register_feature(cls: type[Feature]) -> type[Feature]:
    if not cls.type_name:
        raise ValueError(f"{cls.__name__} must define type_name")
    if cls.type_name in _REGISTRY:
        raise ValueError(f"Feature type '{cls.type_name}' is already registered")
    _REGISTRY[cls.type_name] = cls
    return cls


def registered_feature_types() -> dict[str, type[Feature]]:
    return dict(_REGISTRY)


def create_feature(type_name: str, feature_id: str, name: str, params: dict[str, Any]) -> Feature:
    cls = _REGISTRY.get(type_name)
    if cls is None:
        raise DocumentError(
            f"Unknown feature type '{type_name}'. The document may come from a newer version.")
    feature = cls(feature_id, name)
    feature.set_params(params)
    return feature


def feature_from_dict(data: dict[str, Any]) -> Feature:
    try:
        feature = create_feature(data["type"], str(data["id"]), str(data["name"]), dict(data["params"]))
    except KeyError as exc:
        raise DocumentError(f"A feature record is missing the field {exc}.") from exc
    feature.suppressed = bool(data.get("suppressed", False))
    return feature


def require_number(params: dict[str, Any], key: str) -> float:
    import math
    value = params.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FeatureError(f"'{key}' must be a number.")
    return float(value)


def require_bool(params: dict[str, Any], key: str, default: bool = False) -> bool:
    value = params.get(key, default)
    if not isinstance(value, bool):
        raise FeatureError(f"'{key}' must be true or false.")
    return value
