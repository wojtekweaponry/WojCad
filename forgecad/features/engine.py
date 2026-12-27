# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Recompute engine.

Walks the history in order. A feature that fails is reported, keeps its last
good shape (flagged stale) so the user still sees the last valid model, and
blocks the features that depend on it. One failure never aborts the walk.

Incremental recompute: every feature gets a fingerprint made from its type,
its parameters and the fingerprints of the features it depends on. A result
computed for a fingerprint is reused instead of recomputed, so an edit only
recomputes the edited feature and what depends on it, and undo/redo usually
recomputes nothing. Names and ids are not part of the fingerprint because
they do not change geometry. Failures are never cached.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from forgecad.core.errors import ForgeCadError
from forgecad.features.base import ComputeContext, FeatureStatus

if TYPE_CHECKING:  # pragma: no cover
    from forgecad.document.document import Document
    from forgecad.kernel.interface import GeometryKernel

log = logging.getLogger(__name__)


class ResultCache:
    """Least-recently-used store of (shape, signature) by feature fingerprint."""

    def __init__(self, capacity: int = 256):
        self.capacity = capacity
        self._items: OrderedDict = OrderedDict()

    def get(self, key: str):
        item = self._items.get(key)
        if item is not None:
            self._items.move_to_end(key)
        return item

    def put(self, key: str, value) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self.capacity:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


def fingerprint(feature, dependency_fingerprints: list[str]) -> str:
    data = json.dumps({"type": feature.type_name, "params": feature.params_to_dict(),
                       "deps": dependency_fingerprints}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


@dataclass
class RecomputeReport:
    computed: int = 0
    reused: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)   # (feature name, message)
    blocked: list[str] = field(default_factory=list)                # feature names

    @property
    def ok(self) -> bool:
        return not self.failures and not self.blocked

    def summary(self) -> str:
        if self.ok:
            return (f"Model up to date ({self.computed} feature(s) computed, "
                    f"{self.reused} unchanged).")
        parts = [f"{name}: {msg}" for name, msg in self.failures]
        if self.blocked:
            parts.append("Waiting on a failed or suppressed feature: " + ", ".join(self.blocked))
        return "Recompute problems - " + " | ".join(parts)


def recompute(document: "Document", kernel: "GeometryKernel",
              cache: ResultCache | None = None) -> RecomputeReport:
    report = RecomputeReport()
    binding_errors = apply_bindings(document)
    ctx = ComputeContext(document, kernel)
    seen: set[str] = set()
    prints: dict[str, str] = {}
    for feature in document.features:
        if feature.suppressed:
            feature.status, feature.message = FeatureStatus.SUPPRESSED, ""
            feature.result, feature.signature, feature.result_is_stale = None, None, False
            seen.add(feature.id)
            continue

        if feature.id in binding_errors:
            _mark_failed(feature, binding_errors[feature.id], report)
            seen.add(feature.id)
            continue

        unmet = []
        for dep_id in feature.dependencies():
            dep = document.find(dep_id)
            if dep is None:
                unmet.append(f"a deleted feature ({dep_id})")
            elif dep_id not in seen:
                unmet.append(f"'{dep.name}', which comes later in the history")
            elif dep.status is not FeatureStatus.OK:
                unmet.append(f"'{dep.name}' ({dep.status.value.lower()})")
        seen.add(feature.id)
        if unmet:
            feature.status = FeatureStatus.BLOCKED
            feature.message = "Depends on " + ", ".join(unmet) + "."
            feature.result_is_stale = feature.result is not None
            report.blocked.append(feature.name)
            continue

        key = fingerprint(feature, [prints[d] for d in feature.dependencies()])
        prints[feature.id] = key
        cached = cache.get(key) if cache is not None else None
        if cached is not None:
            feature.result, feature.signature = cached
            feature.status, feature.message, feature.result_is_stale = FeatureStatus.OK, "", False
            report.reused += 1
            continue
        try:
            shape = feature.compute(ctx)
            if shape is not None:
                problems = kernel.check(shape)
                if problems:
                    raise ForgeCadError("The result is not valid geometry: " + "; ".join(problems) + ".")
            feature.result = shape
            feature.signature = kernel.signature(shape) if shape is not None else None
            feature.status, feature.message, feature.result_is_stale = FeatureStatus.OK, "", False
            report.computed += 1
            if cache is not None:
                cache.put(key, (shape, feature.signature))
        except ForgeCadError as exc:
            _mark_failed(feature, str(exc), report)
        except Exception as exc:  # a bug or an unexpected kernel exception
            log.exception("Unexpected error computing feature %s", feature.id)
            _mark_failed(feature, f"Unexpected internal error ({type(exc).__name__}). "
                                  "Details were written to the log.", report)
    return report


def apply_bindings(document: "Document") -> dict[str, str]:
    """Evaluate the document's variables and write bound values into feature
    parameters (and sketch dimensions). Returns {feature id: error message} for
    features whose bound values could not be applied; those are marked failed."""
    from forgecad.core.expressions import evaluate, evaluate_all
    bindings = getattr(document, "bindings", {})
    if not bindings:
        return {}
    errors: dict[str, str] = {}
    try:
        values = evaluate_all(document.variables)
    except ForgeCadError as exc:
        return {fid: f"Variables: {exc}" for fid in bindings}
    for fid, params in bindings.items():
        feature = document.find(fid)
        if feature is None or not params:
            continue
        try:
            plain, dims = {}, {}
            for param, expr in params.items():
                value = evaluate(expr, values)
                if param.startswith("constraint:"):
                    dims[param.split(":", 1)[1]] = value
                else:
                    plain[param] = value
            current = feature.params_to_dict()
            changed = {k: v for k, v in plain.items() if current.get(k) != v}
            if changed:
                feature.set_params(changed)
            sketch = getattr(feature, "sketch", None)
            for cid, value in dims.items():
                if sketch is None or cid not in sketch.constraints:
                    raise ForgeCadError(f"the bound dimension {cid} no longer exists")
                if sketch.constraints[cid].value != value:
                    sketch.set_constraint_value(cid, value)
        except ForgeCadError as exc:
            errors[fid] = f"Bound value could not be applied: {exc}"
    return errors


def _mark_failed(feature, message: str, report: RecomputeReport) -> None:
    feature.status, feature.message = FeatureStatus.FAILED, message
    feature.result_is_stale = feature.result is not None  # keep the last good shape
    report.failures.append((feature.name, message))
