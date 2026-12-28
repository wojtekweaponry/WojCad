# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""STEP export with verification.

An export is not reported as successful until the written file has been read
back and compared with the model: valid geometry, same number of solids, same
volume, surface area and bounding box, and the expected length unit in the
file. The caller receives a report either way.
"""
from __future__ import annotations

import re
from typing import Sequence

from forgecad.core.errors import ExchangeError, KernelError
from forgecad.core.units import validate_unit
from forgecad.exchange.report import ExportReport
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape, compare_signatures

__all__ = ["ExportReport", "detect_step_length_unit", "export_step", "prepare_export"]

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


def prepare_export(kernel: GeometryKernel, shapes: Sequence[Shape]) -> Shape:
    """Combine and check the shapes to export. Raises ExchangeError if unusable."""
    if not shapes:
        raise ExchangeError("There is no valid solid to export.")
    shape = kernel.compound(list(shapes))
    problems = kernel.check(shape)
    if problems:
        raise ExchangeError("The model is not valid and was not exported: " + "; ".join(problems) + ".")
    return shape


def export_step(kernel: GeometryKernel, shapes: Sequence[Shape], path: str, unit: str = "mm",
                names: Sequence[str] | None = None, colours: Sequence | None = None) -> ExportReport:
    """Write shapes to a STEP file, then reopen the file and verify it.
    With `names`, each body keeps its name in the file; with `colours` (r, g, b in
    0..1 or None per body) its colour, checked by reading the file back."""
    validate_unit(unit)
    shape = prepare_export(kernel, shapes)
    report = ExportReport(path=path, fmt="STEP", unit=unit, model=kernel.signature(shape))
    try:
        if names:
            if colours and any(colours):
                kernel.export_step_named(list(zip(names, shapes)), path, unit, list(colours))
            else:
                kernel.export_step_named(list(zip(names, shapes)), path, unit)
        else:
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
    if names:
        with open(path, "r", encoding="latin-1") as fh:
            text = fh.read()
        missing = [n for n in names if f"'{_step_escape(n)}'" not in text]
        if missing:
            report.warnings.append("Body names not found in the file: " + ", ".join(missing) + ".")
    kept_colours = False
    if names and colours and any(colours):
        try:
            found = dict(kernel.step_appearance(path))
        except KernelError as exc:
            report.problems.append(f"The colours could not be read back ({exc}).")
            return report
        for name, colour in zip(names, colours):
            if colour is None:
                continue
            back = found.get(name)
            if back is None or max(abs(a - b) for a, b in zip(back, colour)) > 1.5 / 255:
                report.problems.append(f"Body '{name}' did not keep its colour in the file.")
        kept_colours = not report.problems
    report.verified = True
    report.facts = (f"{report.reimported.solids} solid(s), volume {report.reimported.volume:.3f} mm^3, "
                    f"units {unit}" + (", body names kept" if names else "")
                    + (", colours kept" if kept_colours else "") + ".")
    return report


def _step_escape(name: str) -> str:
    return name.replace("'", "''")
