# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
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

from forgecad.exchange.native import NATIVE_FORMATS

FORMATS = {".step": "step", ".stp": "step", ".iges": "iges", ".igs": "iges", ".stl": "stl",
           **{ext: "native" for ext in NATIVE_FORMATS},
           ".3dm": "3dm"}   # read directly (rhino3dm), not through cadmpeg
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
                    tolerance: float = DEFAULT_TOLERANCE, merge: bool = True) -> tuple[Shape, ImportReport]:
    """Read a file, repair it per `heal`, and (with `merge`) join faces that lie on one
    surface but were split by the exporting system."""
    if heal not in HEAL_POLICIES:
        raise ExchangeError(f"Unknown repair policy '{heal}'. Use auto, always or never.")
    if not tolerance > 0:
        raise ExchangeError("The repair tolerance must be greater than zero.")
    name = os.path.basename(path)
    fmt = FORMATS.get(os.path.splitext(path)[1].lower())
    if fmt is None:
        raise ExchangeError(f"'{name}' is not a supported file (STEP, IGES, STL, or a native CAD "
                            "format through cadmpeg).")
    note = ""
    converted = None
    try:
        if fmt == "native":
            from forgecad.exchange.native import convert_to_step
            converted, note = convert_to_step(path)
            shape = kernel.import_step(converted)
        elif fmt == "stl":
            shape = kernel.import_stl(path)
        elif fmt == "3dm":
            shape, note = kernel.import_3dm(path)
        else:
            shape = kernel.import_step(path) if fmt == "step" else kernel.import_iges(path)
    except KernelError as exc:
        raise ExchangeError(str(exc)) from exc
    finally:
        if converted and os.path.exists(converted):
            os.unlink(converted)

    # spline-only files (common from other CAD systems): true planes, cylinders and cones first,
    # on the file as it was written, before any repair moves things
    true_note = ""
    if merge and fmt not in ("stl",):
        try:
            done, facts = kernel.true_geometry(shape)
            if done is not shape and facts.get("faces_converted"):
                shape = done
                kinds = ", ".join(f"{n} {k.lower()}{'s' if n != 1 else ''}" for k, n in sorted(facts["kinds"].items()))
                left = facts.get("kept_as_splines", 0)
                true_note = (f"Spline faces rebuilt as true geometry: {facts['faces_converted']} of "
                             f"{facts['spline_faces']} ({kinds})" + (f"; {left} left as splines" if left else "")
                             + ". Volume unchanged.")
            elif facts.get("spline_faces"):
                true_note = (f"{facts['spline_faces']} spline faces were left as they were"
                             + (f" ({facts['reason']})." if facts.get("reason") else "."))
        except KernelError as exc:
            true_note = f"Spline faces were left as they were ({exc})."
    report = ImportReport(source=name, fmt=fmt, before=kernel.diagnose(shape))
    if note:
        report.notes.append(note)
    if true_note:
        report.notes.append(true_note)
    if fmt == "stl":
        report.notes.append("STL is a triangle mesh: flat areas become planar faces, curved areas "
                            "stay faceted. Fine for reference and simple edits, not for exact fits.")
    wants_repair = heal == "always" or (heal == "auto" and not report.before.is_clean_solid)
    if wants_repair:
        try:
            repaired = kernel.heal(shape, tolerance)
            report.after = kernel.diagnose(repaired)
            if _better(report.after, report.before) or (heal == "always" and report.after.valid):
                shape, report.healed = repaired, True
        except KernelError as exc:
            report.notes.append(f"The repair pass failed ({exc}).")

    if merge and fmt == "stl" and report.final.valid and report.final.solids > 0:
        try:
            rebuilt, done, skipped = kernel.mesh_to_features(shape)
            if done:
                shape = rebuilt
                report.notes.append("Rebuilt from the mesh as true geometry: " + _tally(done) + ".")
            if skipped:
                report.notes.append("Left as facets (no clean fit): " + _tally(skipped) + ".")
        except KernelError as exc:
            report.notes.append(f"Holes and rounds were left as facets ({exc}).")

    if merge and fmt != "stl" and report.final.valid and report.final.solids > 0:
        try:
            joined, removed = kernel.merge_faces(shape)
            if removed > 0:
                shape = joined
                report.notes.append(f"Joined split faces: {removed} fewer face{'s' if removed != 1 else ''} "
                                    "(same surfaces, volume and area unchanged).")
        except KernelError as exc:
            report.notes.append(f"Split faces were left as they were ({exc}).")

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


def _tally(items: list[str]) -> str:
    """"hole R3.3", "hole R3.3", "round R5" -> "2 x hole R3.3, round R5"."""
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return ", ".join(f"{n} x {k}" if n > 1 else k for k, n in counts.items())
