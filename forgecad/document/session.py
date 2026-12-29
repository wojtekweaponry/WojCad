# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""A Session ties one document to a kernel and a command bus.

This is the application-level API. The GUI is a thin client of it, the
headless verification script uses nothing else, and a future AI or scripting
module will drive the same object.
"""
from __future__ import annotations

import os

from typing import Any, Callable

import forgecad.commands  # noqa: F401  (registers commands)
from forgecad.commands.base import Command, CommandBus
from forgecad.core.errors import ExchangeError, ForgeCadError
from forgecad.document.document import Document
from forgecad.document.persistence import load_document, save_document
from forgecad.exchange.iges import export_iges
from forgecad.exchange.report import ExportReport
from forgecad.exchange.step import export_step
from forgecad.exchange.stl import export_stl
from forgecad.features.engine import RecomputeReport, recompute
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import compare_signatures


class Session:
    def __init__(self, kernel: GeometryKernel, document: Document | None = None):
        self.kernel = kernel
        self.document = document or Document()
        self.bus = CommandBus(self.document, kernel)
        self.load_warnings: list[str] = []
        self.last_publish = None   # result of the export set written by the last save, if any
        self._listeners: list[Callable[[], None]] = []

    # --- change notification ---------------------------------------------
    def subscribe(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in self._listeners:
            callback()

    # --- modeling ---------------------------------------------------------
    @property
    def report(self) -> RecomputeReport:
        return self.bus.last_report

    def execute(self, command: Command) -> dict[str, Any]:
        try:
            return self.bus.execute(command)
        finally:
            self._notify()

    def execute_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.bus.execute_dict(data)
        finally:
            self._notify()

    def undo(self) -> None:
        self.bus.undo()
        self._notify()

    def redo(self) -> None:
        self.bus.redo()
        self._notify()

    # --- files ------------------------------------------------------------
    def save(self, path: str | None = None) -> str:
        target = path or self.document.path
        if not target:
            raise ExchangeError("Choose a file name to save this document.")
        save_document(self.document, target)
        self.last_publish = None
        if self.document.properties.get("publish", {}).get("on_save"):
            # the save itself has succeeded; a failed export is reported, never undoes it
            try:
                self.last_publish = self.publish()
            except ExchangeError as exc:
                self.last_publish = str(exc)
        self._notify()
        return target

    def publish(self, settings=None):
        """Write the export set (several formats at once, verified, backed up)."""
        from forgecad.exchange.publish import publish
        return publish(self, settings)

    @classmethod
    def open(cls, path: str, kernel: GeometryKernel) -> "Session":
        """Open a document, rebuild it from its history and verify the rebuild."""
        document, saved = load_document(path)
        session = cls(kernel, document)
        session.bus.last_report = recompute(document, kernel, session.bus.cache)
        for feature in document.features:
            expected = saved.get(feature.id)
            if expected is None or feature.signature is None:
                continue
            problems, _ = compare_signatures(expected, feature.signature,
                                             rel_tol=1e-6, len_tol=1e-4, strict_topology=True)
            if problems:
                session.load_warnings.append(
                    f"'{feature.name}' rebuilt differently from when it was saved: " + " ".join(problems))
        return session

    def body_colours(self, bodies) -> list:
        """Each body's colour (r, g, b in 0..1) or None, from the document."""
        from forgecad.commands.modeling import parse_colour
        table = self.document.properties.get("colours", {})
        return [parse_colour(table.get(f.id)) if table.get(f.id) else None for f in bodies]

    def export(self, path: str, fmt: str | None = None, unit: str | None = None,
               quality: str = "fine") -> ExportReport:
        """Export all valid bodies, verified. Format comes from `fmt` or the file extension."""
        fmt = (fmt or format_from_extension(path)).lower()
        bodies = self.document.valid_bodies()
        if not bodies:
            raise ExchangeError("There is no valid solid body to export.")
        stale = [f.name for f in self.document.bodies() if f not in bodies]
        shapes = [f.result for f in bodies]
        unit = unit or self.document.units
        if fmt == "step":
            names = [f.name for f in bodies] if all(n.isascii() for n in (f.name for f in bodies)) else None
            colours = self.body_colours(bodies)
            report = export_step(self.kernel, shapes, path, unit, names or ([f"Body{i + 1}" for i in range(len(bodies))]
                                                                         if any(colours) else None), colours)
        elif fmt == "iges":
            report = export_iges(self.kernel, shapes, path, unit)
        elif fmt == "stl":
            report = export_stl(self.kernel, shapes, path, quality)
        elif fmt == "3mf":
            from forgecad.exchange.threemf import export_3mf
            report = export_3mf(self.kernel, shapes, [f.name for f in bodies], path, quality)
        elif fmt == "3dm":
            from forgecad.exchange.rhino import export_3dm
            report = export_3dm(self.kernel, shapes, [f.name for f in bodies], path, quality)
        else:
            raise ExchangeError(f"Unsupported export format '{fmt}'.")
        if stale:
            report.warnings.append("Not exported because they are failed or blocked: " + ", ".join(stale) + ".")
        return report

    def export_section_dxf(self, path: str, plane: str = "XY", offset: float = 0.0) -> dict:
        """Cut every valid body with a standard plane (moved `offset` mm) and write the
        cut outline as a verified DXF in the plane's coordinates."""
        from forgecad.exchange.dxf import write_dxf
        from forgecad.kernel.types import STANDARD_PLANES
        if plane not in STANDARD_PLANES:
            raise ExchangeError(f"Unknown plane '{plane}'.")
        bodies = self.document.valid_bodies()
        if not bodies:
            raise ExchangeError("There is no valid solid body to cut.")
        cut_plane = STANDARD_PLANES[plane].offset(offset)
        curves = []
        for body in bodies:
            try:
                curves += self.kernel.section_curves(body.result, cut_plane)
            except ForgeCadError:
                continue            # this body is not cut by the plane
        if not curves:
            raise ExchangeError(f"The {plane} plane at offset {offset:g} mm does not cut any body.")
        return write_dxf(curves, path, layer="SECTION")

    def export_drawing(self, path: str, views=("front", "top", "right", "iso"),
                       svg: bool = True, dimensions: bool = True) -> dict:
        """Shop drawing of all valid bodies: hidden-line views in third-angle layout,
        as a verified DXF (and a printable 1:1 SVG next to it)."""
        from forgecad.exchange.drawing import write_drawing
        bodies = [b.result for b in self.document.valid_bodies()]
        if not bodies:
            raise ExchangeError("There is no valid solid body to draw.")
        projected = {v: self.kernel.projected_view(bodies, v) for v in views}
        svg_path = os.path.splitext(path)[0] + ".svg" if svg else None
        return write_drawing(projected, path, title=self.document.name, svg_path=svg_path,
                             dimensions=dimensions)

    def export_gcode(self, source: str, path: str, settings=None, sketch_id: str = "",
                     plane: str = "XY", offset: float = 0.0, face=None) -> dict:
        """Profile-cutting G-code (plasma/laser/waterjet) from a sketch, a section
        of the bodies, or a picked flat face. See cam/profile.py."""
        from forgecad.cam.profile import write_gcode
        from forgecad.exchange.dxf import sketch_entities
        from forgecad.features.builtin import SketchFeature
        from forgecad.kernel.types import STANDARD_PLANES
        if source == "sketch":
            feature = self.document.find(sketch_id)
            if not isinstance(feature, SketchFeature):
                raise ExchangeError("Choose a sketch to cut.")
            entities = sketch_entities(feature.sketch)
        elif source == "section":
            entities = []
            for body in self.document.valid_bodies():
                try:
                    entities += self.kernel.section_curves(body.result, STANDARD_PLANES[plane].offset(offset))
                except ForgeCadError:
                    continue
        elif source == "face":
            entities = self.kernel.face_profile(face)[1]
        else:
            raise ExchangeError(f"Unknown G-code source '{source}'.")
        return write_gcode(entities, path, settings, title=self.document.name, offsetter=self.kernel.offset_contour)

    def export_rough_gcode(self, path: str, tool=None, settings=None, quality: str = "fine", after=None) -> dict:
        """3D roughing G-code (step-down levels clearing the stock box down to the part, an
        allowance left for finishing; see cam/roughing.py). `after` (cutter, settings) of an
        earlier roughing pass makes it a rest-machining pass. Checked for gouges, for the
        stock left and for how much stock any cut goes down through, and read back."""
        import os
        import tempfile
        from forgecad.cam.roughing import RoughSettings, check, rough, write_gcode
        from forgecad.cam.surface import Tool
        from forgecad.exchange.stl import export_stl, read_stl
        tool = tool or Tool("flat", 6.0)
        settings = settings or RoughSettings()
        bodies = self.document.valid_bodies()
        if not bodies:
            raise ExchangeError("There is no valid solid body to machine.")
        with tempfile.TemporaryDirectory() as tmp:
            stl_path = os.path.join(tmp, "part.stl")
            stl = export_stl(self.kernel, [b.result for b in bodies], stl_path, quality)
            if not stl.ok:
                raise ExchangeError("The part could not be meshed for machining: " + " ".join(stl.problems))
            triangles = read_stl(stl_path)
        levels = rough(triangles, tool, settings, after)
        if not levels:
            raise ExchangeError("Nothing to rough: the earlier cutter left nothing this one can reach." if after
                                else "Nothing to rough: the stock top is at the part.")
        verdict = check(triangles, tool, levels, settings, after)
        if verdict["gouge"] > 1e-6:
            raise ExchangeError(f"The roughing would cut {verdict['gouge']:.4f} mm into the finishing allowance; "
                                "not written.")
        if verdict["deepest_entry"] > settings.stepdown + settings.rest_min + 1e-6:
            raise ExchangeError(f"A cut would go down through {verdict['deepest_entry']:.3f} mm of stock at once, "
                                "more than the step-down; not written.")
        report = write_gcode(levels, path, tool, settings, title=self.document.name)
        report.update(verdict)
        report["notes"] = list(settings.notes)
        report["summary"] = (f"3D {'rest ' if after else ''}roughing G-code: {report['levels']} levels, "
                             f"{report['cuts']} cuts, "
                             f"{report['length']:.0f} mm of cutting (about {report['minutes']:.1f} min at "
                             f"{settings.feed:g} mm/min); {settings.allowance:g} mm left for finishing, at most "
                             f"{verdict['left']:.2f} mm on sloped walls. " + " ".join(settings.notes)
                             + f" Read back and checked: {path}")
        return report

    def export_raster_gcode(self, path: str, tool=None, settings=None, quality: str = "fine") -> dict:
        """3D raster finishing G-code over every valid body (ball or flat end mill, drop
        cutter on the verified STL mesh; see cam/surface.py). The path is checked for
        gouges against the mesh and the written file is read back."""
        import os
        import tempfile
        from forgecad.cam.surface import RasterSettings, Tool, gouges, raster, write_gcode
        from forgecad.exchange.stl import export_stl, read_stl
        tool = tool or Tool()
        settings = settings or RasterSettings()
        bodies = self.document.valid_bodies()
        if not bodies:
            raise ExchangeError("There is no valid solid body to machine.")
        with tempfile.TemporaryDirectory() as tmp:
            stl_path = os.path.join(tmp, "part.stl")
            stl = export_stl(self.kernel, [b.result for b in bodies], stl_path, quality)
            if not stl.ok:
                raise ExchangeError("The part could not be meshed for machining: " + " ".join(stl.problems))
            triangles = read_stl(stl_path)
        passes = raster(triangles, tool, settings)
        worst = gouges(triangles, tool, passes)
        if worst > 1e-6:
            raise ExchangeError(f"The toolpath would cut {worst:.4f} mm into the part; not written.")
        report = write_gcode(passes, path, tool, settings, title=self.document.name)
        report["summary"] = (f"3D finishing G-code: {report['passes']} passes, {report['points']} points, "
                             f"{report['length']:.0f} mm of cutting (about {report['minutes']:.1f} min at "
                             f"{settings.feed:g} mm/min); checked for gouges and read back.")
        return report

    def export_flat_pattern(self, body_id: str, face: dict, path: str, k_factor: float = 0.33) -> dict:
        """Sheet-metal flat pattern of a body, seen from the picked face's side,
        as a verified DXF (see exchange/flat_pattern.py)."""
        from forgecad.exchange.flat_pattern import write_flat_pattern
        body = self.document.find(body_id)
        if body is None or body.result is None:
            raise ExchangeError("Choose a valid body.")
        pattern = self.kernel.flat_pattern(body.result, face, k_factor)
        return write_flat_pattern(pattern, path, title=body.name)

    def hole_patterns(self, body_id: str) -> tuple[list[dict], list[dict]]:
        """(holes, patterns) of a body: every hole and how they group into bolt circles,
        rows and grids (see core/hole_patterns.py); patterns carry a "summary" line."""
        from forgecad.core.hole_patterns import describe, find_patterns
        body = self.document.find(body_id)
        if body is None or body.result is None:
            raise ExchangeError("Choose a valid body.")
        holes = self.kernel.holes(body.result)
        patterns = find_patterns(holes)
        for p in patterns:
            p["summary"] = describe(p)
        return holes, patterns

    def find_feature(self, body_id: str, face: dict) -> dict:
        """The hole or round boss one face of a body belongs to (see
        GeometryKernel.find_feature), plus a plain-language "summary"."""
        body = self.document.find(body_id)
        if body is None or body.result is None:
            raise ExchangeError("Choose a valid body.")
        found = self.kernel.find_feature(body.result, face)
        found["summary"] = describe_feature(found)
        return found

    def export_sketch_dxf(self, sketch_id: str, path: str) -> dict:
        from forgecad.exchange.dxf import sketch_entities, write_dxf
        from forgecad.features.builtin import SketchFeature
        feature = self.document.find(sketch_id)
        if not isinstance(feature, SketchFeature):
            raise ExchangeError("Choose a sketch to export.")
        return write_dxf(sketch_entities(feature.sketch), path)

    def export_face_dxf(self, face, path: str) -> dict:
        from forgecad.exchange.dxf import write_dxf
        _plane, curves = self.kernel.face_profile(face)
        return write_dxf(curves, path, layer="PROFILE")

    def export_step(self, path: str, unit: str | None = None) -> ExportReport:
        return self.export(path, "step", unit)


_EXTENSIONS = {".step": "step", ".stp": "step", ".iges": "iges", ".igs": "iges", ".stl": "stl", ".3mf": "3mf", ".3dm": "3dm"}


def format_from_extension(path: str) -> str:
    import os
    ext = os.path.splitext(path)[1].lower()
    if ext not in _EXTENSIONS:
        raise ExchangeError(f"Cannot tell the file format from '{os.path.basename(path)}'. "
                            "Use .step, .stp, .iges, .igs, .stl, .3mf or .3dm.")
    return _EXTENSIONS[ext]


def _mm(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".")


def describe_feature(found: dict) -> str:
    """'Hole: Ø6.6 mm through, Ø11 x 6.4 mm deep counterbore (3 faces).'"""
    info = found.get("info", {})
    faces = f"({found.get('count', 0)} face{'s' if found.get('count', 0) != 1 else ''})"
    if found.get("kind") == "boss":
        return f"Round boss: Ø{_mm(info.get('diameter', 0.0))} mm {faces}."
    if info.get("through"):
        text = f"Hole: Ø{_mm(info['diameter'])} mm through ({_mm(info['depth'])} mm)"
    else:
        bottom = {"flat": "flat bottom", "cone": f"{_mm(info.get('tip_angle', 0.0))}° drill-point bottom"}
        text = f"Hole: Ø{_mm(info['diameter'])} mm, {_mm(info['depth'])} mm deep, {bottom.get(info.get('bottom'), 'blind')}"
    for stage in info.get("stages", []) + info.get("end_stages", []):
        if stage.get("type") == "counterbore":
            text += f", Ø{_mm(stage['diameter'])} x {_mm(stage['depth'])} mm counterbore"
        elif stage.get("type") == "countersink":
            angle = f" {_mm(stage['angle'])}°" if "angle" in stage else ""
            text += f", Ø{_mm(stage['diameter'])} mm{angle} countersink"
    return text + f" {faces}."

