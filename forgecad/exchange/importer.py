"""Reading STEP / IGES files with diagnosis and optional healing.

Policy:
- "auto" (default): heal only when the file is not already a clean, valid
  solid (invalid geometry, loose faces or shells, no solids). Clean files are
  imported untouched, so their geometry is exactly what the sender wrote.
- "always": always run the repair pass.
- "never": import as read; invalid geometry is then rejected.

The healed result is only used if it is valid and no worse than the original.
Every import produces a report of what was found and what was changed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from forgecad.core.errors import ExchangeError, KernelError
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape, ShapeDiagnosis

FORMATS = {".step": "step", ".stp": "step", ".iges": "iges", ".igs": "iges"}
HEAL_POLICIES = ("auto", "always", "never")
DEFAULT_TOLERANCE = 0.01   # mm; gaps up to this size are closed when sewing


@dataclass
class ImportReport:
    source: str
    fmt: str
    before: ShapeDiagnosis
    after: ShapeDiagnosis | None = None     # set when a repair pass ran
    healed: bool = False                    # True when the repaired shape was kept
    notes: list[str] = field(default_factory=list)

    @property
    def final(self) -> ShapeDiagnosis:
        return self.after if self.healed and self.after is not None else self.before

    def text(self) -> str:
        lines = [f"Read {self.source} ({self.fmt.upper()}): {self.before.describe()}."]
        if self.after is not None:
            verdict = "kept" if self.healed else "discarded"
            lines.append(f"Repair pass ({verdict}): {self.after.describe()}.")
        lines += self.notes
        return "\n".join(lines)


def _better(after: ShapeDiagnosis, before: ShapeDiagnosis) -> bool:
    if not after.valid:
        return False
    if not before.valid:
        return True
    return (after.solids, -(after.shells + after.free_faces)) > (before.solids, -(before.shells + before.free_faces))


def import_geometry(kernel: GeometryKernel, path: str, heal: str = "auto",
                    tolerance: float = DEFAULT_TOLERANCE) -> tuple[Shape, ImportReport]:
    if heal not in HEAL_POLICIES:
        raise ExchangeError(f"Unknown repair policy '{heal}'. Use auto, always or never.")
    if not tolerance > 0:
        raise ExchangeError("The repair tolerance must be greater than zero.")
    name = os.path.basename(path)
    fmt = FORMATS.get(os.path.splitext(path)[1].lower())
    if fmt is None:
        raise ExchangeError(f"'{name}' is not a STEP (.step, .stp) or IGES (.iges, .igs) file.")
    try:
        shape = kernel.import_step(path) if fmt == "step" else kernel.import_iges(path)
    except KernelError as exc:
        raise ExchangeError(str(exc)) from exc

    report = ImportReport(source=name, fmt=fmt, before=kernel.diagnose(shape))
    wants_repair = heal == "always" or (heal == "auto" and not report.before.is_clean_solid)
    if wants_repair:
        try:
            repaired = kernel.heal(shape, tolerance)
            report.after = kernel.diagnose(repaired)
            if _better(report.after, report.before) or (heal == "always" and report.after.valid):
                shape, report.healed = repaired, True
        except KernelError as exc:
            report.notes.append(f"The repair pass failed ({exc}).")

    final = report.final
    if not final.valid:
        raise ExchangeError(f"'{name}' contains invalid geometry that could not be repaired "
                            f"({final.describe()}). It was not imported.")
    if final.solids == 0:
        report.notes.append("No solids: the file was imported as surfaces. It can be viewed and "
                            "exported, but not used for volume or solid operations.")
    elif final.shells or final.free_faces:
        report.notes.append("Some faces could not be joined into solids and were imported as surfaces.")
    if final.max_tolerance > tolerance:
        report.notes.append(f"Largest geometric tolerance is {final.max_tolerance:.3g} mm, above "
                            f"{tolerance:g} mm; check fits and small features carefully.")
    return shape, report
