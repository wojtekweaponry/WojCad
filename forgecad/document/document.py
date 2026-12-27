# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""The document: an ordered, parametric feature history plus settings."""
from __future__ import annotations

from typing import Any

import forgecad.features  # noqa: F401  (registers feature types)
from forgecad.core.errors import DocumentError
from forgecad.core.units import DEFAULT_UNIT, validate_unit
from forgecad.features.base import Feature, FeatureStatus, feature_from_dict


class Document:
    def __init__(self, name: str = "Untitled"):
        self.name = name
        self.path: str | None = None
        self.dirty = False
        self.units = DEFAULT_UNIT
        self.properties: dict[str, str] = {"author": "", "description": ""}
        self.features: list[Feature] = []
        self._next_id = 1
        # Parametric variables: name -> expression text (may refer to other variables).
        self.variables: dict[str, str] = {}
        # Feature parameters driven by expressions: feature id -> {param -> expression}.
        # For sketches, a param named "constraint:<id>" drives that dimension.
        self.bindings: dict[str, dict[str, str]] = {}

    # --- history ----------------------------------------------------------
    def new_feature_id(self) -> str:
        fid = f"f{self._next_id}"
        self._next_id += 1
        return fid

    def unique_name(self, base: str) -> str:
        taken = {f.name for f in self.features}
        n = 1
        while f"{base}{n}" in taken:
            n += 1
        return f"{base}{n}"

    def find(self, feature_id: str) -> Feature | None:
        return next((f for f in self.features if f.id == feature_id), None)

    def require(self, feature_id: str) -> Feature:
        found = self.find(feature_id)
        if found is None:
            raise DocumentError(f"There is no feature with id '{feature_id}' in this document.")
        return found

    def add_feature(self, feature: Feature) -> None:
        if self.find(feature.id) is not None:
            raise DocumentError(f"Duplicate feature id '{feature.id}'.")
        self.features.append(feature)

    def dependents(self, feature_id: str) -> list[Feature]:
        return [f for f in self.features if feature_id in f.dependencies()]

    def remove_feature(self, feature_id: str) -> None:
        feature = self.require(feature_id)
        users = self.dependents(feature_id)
        if users:
            raise DocumentError(
                f"'{feature.name}' cannot be deleted because it is used by "
                + ", ".join(f"'{u.name}'" for u in users) + ".")
        self.features.remove(feature)
        self.bindings.pop(feature_id, None)

    def consumed_ids(self) -> set[str]:
        """Bodies taken over by a later feature that has a shape (e.g. cut into)."""
        out: set[str] = set()
        for f in self.features:
            if not f.suppressed and f.result is not None:
                out.update(f.consumes())
        return out

    def bodies(self) -> list[Feature]:
        """Current bodies: features with a shape (possibly a stale last-good one)
        that no later feature has taken over."""
        consumed = self.consumed_ids()
        return [f for f in self.features if f.produces_body and f.result is not None and f.id not in consumed]

    def valid_bodies(self) -> list[Feature]:
        return [f for f in self.bodies() if f.status is FeatureStatus.OK]

    def body_choices(self, before: str | None = None) -> list[Feature]:
        """Bodies available as targets/tools for a new feature (or one inserted before `before`)."""
        if before is None:
            return self.bodies()
        index = next((i for i, f in enumerate(self.features) if f.id == before), len(self.features))
        prior = self.features[:index]
        consumed = {c for f in prior if f.result is not None for c in f.consumes()}
        return [f for f in prior if f.produces_body and f.result is not None and f.id not in consumed]

    # --- persistence ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "units": self.units, "properties": dict(self.properties),
                "next_feature_id": self._next_id,
                "variables": dict(self.variables),
                "bindings": {k: dict(v) for k, v in self.bindings.items() if v},
                "features": [f.to_dict() for f in self.features]}

    def load_dict(self, data: dict[str, Any]) -> None:
        """Replace the model content in place (used by open and by undo/redo).

        Parses everything before touching the document, so a malformed record
        leaves the document unchanged.
        """
        try:
            features = [feature_from_dict(fd) for fd in data["features"]]
            units = validate_unit(str(data.get("units", DEFAULT_UNIT)))
            next_id = int(data.get("next_feature_id", 1))
            name = str(data.get("name", self.name))
            props = {str(k): str(v) for k, v in dict(data.get("properties", {})).items()}
            variables = {str(k): str(v) for k, v in dict(data.get("variables", {})).items()}
            bindings = {str(fid): {str(p): str(e) for p, e in dict(b).items()}
                        for fid, b in dict(data.get("bindings", {})).items()}
        except (KeyError, TypeError, ValueError) as exc:
            raise DocumentError(f"The document data is malformed: {exc}") from exc
        ids = [f.id for f in features]
        if len(set(ids)) != len(ids):
            raise DocumentError("The document contains duplicate feature ids.")
        numeric = [int(i[1:]) + 1 for i in ids if i[1:].isdigit()]
        self.features, self.units, self.name, self.properties = features, units, name, props
        self.variables, self.bindings = variables, bindings
        self._next_id = max([next_id, *numeric])
