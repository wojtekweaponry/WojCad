# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""STL export with verification, and a small independent STL reader.

The STL reader and mesh checks are pure Python on purpose: the exported file
is checked by code that shares nothing with the code that wrote it.

STL has no unit. ForgeCAD always writes millimetres, which is what slicers
and most CAM tools assume.
"""
from __future__ import annotations

import os
import struct
from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from forgecad.core.errors import ExchangeError, KernelError
from forgecad.exchange.report import ExportReport
from forgecad.exchange.step import prepare_export
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape

Vec = tuple[float, float, float]
Triangle = tuple[Vec, Vec, Vec]

# Mesh quality presets: (label, linear deflection mm, angular deflection rad)
STL_QUALITY = {
    "fine": ("Fine (0.01 mm)", 0.01, 0.1),
    "standard": ("Standard (0.05 mm)", 0.05, 0.2),
    "coarse": ("Coarse (0.2 mm)", 0.2, 0.5),
}


def read_stl(path: str) -> list[Triangle]:
    """Read a binary or ASCII STL file into a list of triangles."""
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if len(data) == 84 + 50 * count:
            tris = []
            for i in range(count):
                v = struct.unpack_from("<12f", data, 84 + 50 * i)
                tris.append(((v[3], v[4], v[5]), (v[6], v[7], v[8]), (v[9], v[10], v[11])))
            return tris
    text = data.decode("latin-1")
    if not text.lstrip().lower().startswith("solid"):
        raise ExchangeError(f"'{os.path.basename(path)}' is not an STL file.")
    verts = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0].lower() == "vertex":
            verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
    if len(verts) % 3:
        raise ExchangeError(f"'{os.path.basename(path)}' is a damaged ASCII STL file.")
    return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]


@dataclass(frozen=True)
class MeshStats:
    triangles: int
    volume: float
    area: float
    bbox: tuple[float, float, float, float, float, float]
    open_edges: int          # edges used by only one triangle (holes in the mesh)
    nonmanifold_edges: int   # edges used by more than two triangles
    flipped_edges: int       # edges where neighbouring triangles disagree on orientation
    degenerate: int          # zero-area triangles


def mesh_stats(tris: Sequence[Triangle]) -> MeshStats:
    volume = area = 0.0
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    undirected: Counter = Counter()
    directed: Counter = Counter()
    degenerate = 0
    for a, b, c in tris:
        volume += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                   + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        cx, cy, cz = u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]
        tri_area = 0.5 * (cx * cx + cy * cy + cz * cz) ** 0.5
        area += tri_area
        if tri_area <= 1e-12:
            degenerate += 1
        for p in (a, b, c):
            for k in range(3):
                lo[k] = min(lo[k], p[k])
                hi[k] = max(hi[k], p[k])
        for p, q in ((a, b), (b, c), (c, a)):
            if p == q:
                continue
            undirected[frozenset((p, q))] += 1
            directed[(p, q)] += 1
    open_edges = sum(1 for n in undirected.values() if n == 1)
    nonmanifold = sum(1 for n in undirected.values() if n > 2)
    flipped = sum(1 for n in directed.values() if n > 1)
    bbox = tuple(lo + hi) if tris else (0.0,) * 6
    return MeshStats(len(tris), volume, area, bbox, open_edges, nonmanifold, flipped, degenerate)


def export_stl(kernel: GeometryKernel, shapes: Sequence[Shape], path: str,
               quality: str = "fine") -> ExportReport:
    if quality not in STL_QUALITY:
        raise ExchangeError(f"Unknown STL quality '{quality}'.")
    _, linear, angular = STL_QUALITY[quality]
    shape = prepare_export(kernel, shapes)
    model = kernel.signature(shape)
    report = ExportReport(path=path, fmt="STL", unit="mm", model=model)
    if model.solids == 0:
        raise ExchangeError("STL export needs at least one solid.")
    try:
        kernel.export_stl(shape, path, linear, angular)
    except KernelError as exc:
        raise ExchangeError(str(exc)) from exc
    try:
        stats = mesh_stats(read_stl(path))
    except (OSError, ExchangeError, struct.error, ValueError) as exc:
        report.problems.append(f"The exported file could not be read back ({exc}).")
        return report

    if stats.triangles == 0:
        report.problems.append("The file contains no triangles.")
    if stats.open_edges or stats.nonmanifold_edges:
        report.problems.append(f"The mesh is not watertight ({stats.open_edges} open and "
                               f"{stats.nonmanifold_edges} non-manifold edge(s)).")
    if stats.flipped_edges:
        report.problems.append(f"{stats.flipped_edges} edge(s) join triangles facing opposite ways.")
    if stats.volume <= 0:
        report.problems.append("The mesh encloses no volume or is inside out.")
    # A faceted surface lies within `linear` of the true surface, so its volume
    # can differ by at most about area x deflection.
    allowed = 1.5 * model.area * linear + 1e-6 * model.volume
    if abs(stats.volume - model.volume) > allowed:
        report.problems.append(f"Mesh volume {stats.volume:.3f} mm^3 differs from the model's "
                               f"{model.volume:.3f} mm^3 by more than the mesh tolerance allows.")
    worst = max(abs(a - b) for a, b in zip(model.bbox, stats.bbox))
    if worst > 1.5 * linear + 1e-3:
        report.problems.append(f"Mesh bounding box differs from the model by {worst:.4f} mm.")
    if stats.degenerate:
        report.warnings.append(f"{stats.degenerate} zero-area triangle(s).")
    report.verified = True
    report.facts = (f"{stats.triangles} triangles, watertight, volume {stats.volume:.3f} mm^3 "
                    f"(model {model.volume:.3f}), millimetres.")
    return report
