"""The geometry kernel interface.

Everything above this layer (features, documents, commands, exchange, UI)
depends only on this abstract class and on kernel/types.py. The OCCT
implementation lives in occt_kernel.py; tests of the upper layers use a
small analytic stand-in.

Contract for every method that returns a Shape: it either returns a shape the
kernel believes is correct, or raises KernelError. It never returns a shape it
knows to be wrong.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

import math

from forgecad.core.errors import KernelError
from forgecad.kernel.types import Plane, Pt2, Region, Shape, ShapeDiagnosis, ShapeSignature


def check_revolve_input(regions: Sequence[Region], axis_point: Pt2, axis_dir: Pt2, angle_deg: float) -> None:
    """Shared validation: profile present, sensible angle, all on one side of the axis."""
    if not regions:
        raise KernelError("Nothing to revolve: the profile has no closed regions.")
    if not (isinstance(angle_deg, (int, float)) and 0.0 < angle_deg <= 360.0):
        raise KernelError("The revolve angle must be more than 0 and at most 360 degrees.")
    n = math.hypot(*axis_dir)
    if n < 1e-12:
        raise KernelError("The revolve axis has no direction.")
    d = (axis_dir[0] / n, axis_dir[1] / n)
    sides = set()
    for region in regions:
        for p in region.boundary_points():
            side = d[0] * (p[1] - axis_point[1]) - d[1] * (p[0] - axis_point[0])
            if abs(side) > 1e-7:
                sides.add(side > 0)
    if len(sides) > 1:
        raise KernelError("The profile crosses the revolve axis. It must lie entirely on one side "
                          "(touching the axis is fine).")


def revolve_volume(regions: Sequence[Region], axis_point: Pt2, unit_dir: Pt2, angle_rad: float) -> float:
    """Pappus: volume = area x distance of centroid from the axis x angle."""
    total = 0.0
    for region in regions:
        c = region.centroid
        dist = abs(unit_dir[0] * (c[1] - axis_point[1]) - unit_dir[1] * (c[0] - axis_point[0]))
        total += region.area * dist * angle_rad
    return total


class GeometryKernel(ABC):
    name: str = "abstract"

    @abstractmethod
    def version(self) -> str: ...

    # --- construction -----------------------------------------------------
    @abstractmethod
    def extrude(self, plane: Plane, regions: Sequence[Region], start: float, length: float) -> Shape:
        """Sweep the regions along the plane normal.

        The profile is placed at `start` (signed offset along the normal) and
        swept `length` (> 0) in the +normal direction. Must verify the result.
        """

    @abstractmethod
    def revolve(self, plane: Plane, regions: Sequence[Region], axis_point: Pt2, axis_dir: Pt2,
                angle_deg: float) -> Shape:
        """Revolve the regions about an axis lying in the sketch plane (sketch
        coordinates), counter-clockwise about axis_dir by angle_deg (0 < a <= 360).
        The regions must lie on one side of the axis. Must verify the result."""

    @abstractmethod
    def boolean(self, operation: str, target: Shape, tools: Sequence[Shape]) -> Shape:
        """operation: "union" | "subtract" | "intersect". Must verify the result."""

    @abstractmethod
    def wireframe(self, plane: Plane, segments: Sequence[tuple[Pt2, Pt2]],
                  circles: Sequence[tuple[float, float, float]],
                  arcs: Sequence[tuple[Pt2, Pt2, Pt2]] = ()) -> Shape | None:
        """Display geometry for a sketch (not a solid). None if there is nothing.
        Arcs are (centre, start, end), counter-clockwise."""

    @abstractmethod
    def compound(self, shapes: Sequence[Shape]) -> Shape: ...

    # --- interrogation ----------------------------------------------------
    @abstractmethod
    def check(self, shape: Shape) -> list[str]:
        """Return a list of validity problems; empty means valid."""

    @abstractmethod
    def signature(self, shape: Shape) -> ShapeSignature: ...

    @abstractmethod
    def diagnose(self, shape: Shape) -> ShapeDiagnosis: ...

    @abstractmethod
    def heal(self, shape: Shape, tolerance: float) -> Shape:
        """Repair imported geometry: fix defects, sew loose faces within `tolerance`
        (mm), and turn closed shells into solids. May return the shape unchanged."""

    # --- persistence and exchange ----------------------------------------
    @abstractmethod
    def serialize(self, shape: Shape) -> str:
        """Lossless text form of a shape (used for imported, non-parametric bodies)."""

    @abstractmethod
    def deserialize(self, data: str) -> Shape: ...

    @abstractmethod
    def export_step(self, shape: Shape, path: str, unit: str) -> None: ...

    @abstractmethod
    def import_step(self, path: str) -> Shape:
        """Read a STEP file; the returned shape is in millimetres."""

    @abstractmethod
    def export_iges(self, shape: Shape, path: str, unit: str) -> None: ...

    @abstractmethod
    def import_iges(self, path: str) -> Shape:
        """Read an IGES file; the returned shape is in millimetres."""

    @abstractmethod
    def export_stl(self, shape: Shape, path: str, linear_deflection: float,
                   angular_deflection: float) -> None:
        """Triangulate and write a binary STL in millimetres."""
