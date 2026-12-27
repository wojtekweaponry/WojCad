# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""IGES export with verification, and reading the unit from an IGES file.

IGES is an older format with weaker solid support than STEP. Many systems
read IGES as a set of trimmed surfaces rather than solids, so a reimport
without solids is reported as a note, and the comparison then uses surface
area and bounding box only.
"""
from __future__ import annotations

from typing import Sequence

from forgecad.core.errors import ExchangeError, KernelError
from forgecad.core.units import validate_unit
from forgecad.exchange.report import ExportReport
from forgecad.exchange.step import prepare_export
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape, compare_signatures

# IGES global-section unit flag (field 14) values we recognise.
_UNIT_FLAGS = {1: "inch", 2: "mm", 6: "m", 10: "cm"}


def _global_fields(text: str) -> list[str]:
    """Split the IGES global section into fields, honouring Hollerith strings (nH...)."""
    lines = [ln for ln in text.splitlines() if len(ln) >= 73 and ln[72] == "G"]
    data = "".join(ln[:72] for ln in lines)
    param_delim, record_delim = ",", ";"
    fields: list[str] = []
    i, n = 0, len(data)
    current = ""
    while i < n:
        ch = data[i]
        # A Hollerith string: digits followed by 'H', then that many characters.
        j = i
        while j < n and data[j].isdigit():
            j += 1
        if j > i and j < n and data[j] == "H" and current.strip() == "":
            count = int(data[i:j])
            current = data[j + 1:j + 1 + count]
            i = j + 1 + count
            # Fields 1 and 2 define the delimiters, and the new parameter delimiter
            # already applies to the character that ends field 1.
            if len(fields) == 0 and current:
                param_delim = current
            elif len(fields) == 1 and current:
                record_delim = current
            continue
        if ch == param_delim or ch == record_delim:
            fields.append(current.strip())
            current = ""
            if ch == record_delim:
                break
            i += 1
            continue
        current += ch
        i += 1
    return fields


def detect_iges_length_unit(text: str) -> str | None:
    fields = _global_fields(text)
    if len(fields) < 14:
        return None
    try:
        return _UNIT_FLAGS.get(int(float(fields[13])))
    except ValueError:
        return None


def export_iges(kernel: GeometryKernel, shapes: Sequence[Shape], path: str, unit: str = "mm") -> ExportReport:
    validate_unit(unit)
    shape = prepare_export(kernel, shapes)
    report = ExportReport(path=path, fmt="IGES", unit=unit, model=kernel.signature(shape))
    try:
        kernel.export_iges(shape, path, unit)
    except KernelError as exc:
        raise ExchangeError(str(exc)) from exc
    try:
        with open(path, "r", encoding="latin-1") as fh:
            declared = detect_iges_length_unit(fh.read())
        back = kernel.import_iges(path)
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
    report.reimported = back_sig = kernel.signature(back)
    model = report.model
    if back_sig.solids == 0:
        report.warnings.append("The file reads back as surfaces without solids, which is normal for "
                               "IGES; volume was not compared.")
        # Compare area and size only by giving the comparison matching volume/solid fields.
        back_sig = type(back_sig)(model.volume, back_sig.area, back_sig.bbox, model.solids,
                                  back_sig.faces, back_sig.edges, back_sig.vertices)
    mismatches, notes = compare_signatures(model, back_sig, rel_tol=1e-5, len_tol=1e-3)
    report.problems += mismatches
    report.warnings += notes
    report.verified = True
    report.facts = (f"{report.reimported.faces} face(s), area {report.reimported.area:.3f} mm^2, "
                    f"units {unit}.")
    return report
