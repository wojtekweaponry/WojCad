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

from forgecad.kernel.types import Plane, Pt2, Region, Shape, ShapeDiagnosis, ShapeSignature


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
