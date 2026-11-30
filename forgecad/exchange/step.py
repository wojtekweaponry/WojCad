"""STEP export with verification.

An export is not reported as successful until the written file has been read
back and compared with the model: valid geometry, same number of solids, same
volume, surface area and bounding box, and the expected length unit in the
file. The caller receives a report either way.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Sequence

from forgecad.core.errors import ExchangeError, KernelError
from forgecad.core.units import validate_unit
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape, ShapeSignature, compare_signatures

_INCH = re.compile(r"CONVERSION_BASED_UNIT\s*\(\s*'INCH'", re.IGNORECASE)
_MILLI = re.compile(r"SI_UNIT\s*\(\s*\.MILLI\.\s*,\s*\.METRE\.\s*\)")
_METRE = re.compile(r"SI_UNIT\s*\(\s*\$\s*,\s*\.METRE\.\s*\)")


def detect_step_length_unit(text: str) -> str | None:
    """Best-effort read of the length unit declared in STEP file text."""
    if _INCH.search(text):
        return "inch"      # inch files also define the millimetre they convert from
    if _MILLI.search(text):
        return "mm"
    if _METRE.search(text):
        return "m"
    return None


@dataclass
class ExportReport:
    path: str
    unit: str
    verified: bool = False
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    model: ShapeSignature | None = None
    reimported: ShapeSignature | None = None

    @property
    def ok(self) -> bool:
        return self.verified and not self.problems

    def summary(self) -> str:
        name = os.path.basename(self.path)
        if self.ok:
            text = (f"Exported and verified {name}: {self.reimported.solids} solid(s), "
                    f"volume {self.reimported.volume:.3f} mm^3, units {self.unit}.")
            return text + (" Notes: " + " ".join(self.warnings) if self.warnings else "")
        return f"Export of {name} FAILED verification: " + " ".join(self.problems)


def export_step(kernel: GeometryKernel, shapes: Sequence[Shape], path: str, unit: str = "mm") -> ExportReport:
    """Write shapes to a STEP file, then reopen the file and verify it."""
    validate_unit(unit)
    if not shapes:
        raise ExchangeError("There is no valid solid to export.")
    shape = kernel.compound(list(shapes))
    problems = kernel.check(shape)
    if problems:
        raise ExchangeError("The model is not valid and was not exported: " + "; ".join(problems) + ".")
    report = ExportReport(path=path, unit=unit, model=kernel.signature(shape))
    try:
        kernel.export_step(shape, path, unit)
    except KernelError as exc:
        raise ExchangeError(str(exc)) from exc

    # Verification: reopen what was actually written.
    try:
        with open(path, "r", encoding="latin-1") as fh:
            declared = detect_step_length_unit(fh.read())
        back = kernel.import_step(path)
    except (OSError, KernelError) as exc:
        report.problems.append(f"The exported file could not be reopened ({exc}).")
        return report
    if declared is None:
        report.warnings.append("Could not confirm the length unit declared in the file.")
    elif declared != unit:
        report.problems.append(f"The file declares units '{declared}' but '{unit}' was requested.")
    invalid = kernel.check(back)
    if invalid:
        report.problems.append("The reimported geometry is not valid: " + "; ".join(invalid) + ".")
    report.reimported = kernel.signature(back)
    mismatches, notes = compare_signatures(report.model, report.reimported, rel_tol=1e-6, len_tol=1e-4)
    report.problems += mismatches
    report.warnings += notes
    report.verified = True
    return report
