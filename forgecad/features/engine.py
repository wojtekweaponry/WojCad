"""Recompute engine.

Walks the history in order. A feature that fails is reported, keeps its last
good shape (flagged stale) so the user still sees the last valid model, and
blocks the features that depend on it. One failure never aborts the walk.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from forgecad.core.errors import ForgeCadError
from forgecad.features.base import ComputeContext, FeatureStatus

if TYPE_CHECKING:  # pragma: no cover
    from forgecad.document.document import Document
    from forgecad.kernel.interface import GeometryKernel

log = logging.getLogger(__name__)


@dataclass
class RecomputeReport:
    computed: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)   # (feature name, message)
    blocked: list[str] = field(default_factory=list)                # feature names

    @property
    def ok(self) -> bool:
        return not self.failures and not self.blocked

    def summary(self) -> str:
        if self.ok:
            return f"Model up to date ({self.computed} feature(s) computed)."
        parts = [f"{name}: {msg}" for name, msg in self.failures]
        if self.blocked:
            parts.append("Waiting on a failed or suppressed feature: " + ", ".join(self.blocked))
        return "Recompute problems - " + " | ".join(parts)


def recompute(document: "Document", kernel: "GeometryKernel") -> RecomputeReport:
    report = RecomputeReport()
    ctx = ComputeContext(document, kernel)
    seen: set[str] = set()
    for feature in document.features:
        if feature.suppressed:
            feature.status, feature.message = FeatureStatus.SUPPRESSED, ""
            feature.result, feature.signature, feature.result_is_stale = None, None, False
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
        except ForgeCadError as exc:
            _mark_failed(feature, str(exc), report)
        except Exception as exc:  # a bug or an unexpected kernel exception
            log.exception("Unexpected error computing feature %s", feature.id)
            _mark_failed(feature, f"Unexpected internal error ({type(exc).__name__}). "
                                  "Details were written to the log.", report)
    return report


def _mark_failed(feature, message: str, report: RecomputeReport) -> None:
    feature.status, feature.message = FeatureStatus.FAILED, message
    feature.result_is_stale = feature.result is not None  # keep the last good shape
    report.failures.append((feature.name, message))
