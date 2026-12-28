# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Rhino .3dm export through rhino3dm (MIT), with verification.

The rhino3dm package cannot build trimmed NURBS boundary representations, so each
body is written as a named, closed triangle mesh in millimetres (as lossy as STL,
but Rhino opens it with units and names). Meshing goes through the verified STL
path; the written file is opened again with rhino3dm and every mesh's triangle
count, volume and closedness are compared with what was meant to be written.
Import of .3dm surfaces and solids is exact NURBS (kernel/occt_3dm.py).
"""
from __future__ import annotations

import os
import tempfile
from typing import Sequence

from forgecad.core.errors import ExchangeError
from forgecad.exchange.report import ExportReport
from forgecad.exchange.stl import export_stl, mesh_stats, read_stl
from forgecad.exchange.threemf import _indexed
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape


def _rhino():
    try:
        import rhino3dm
    except ImportError as exc:
        raise ExchangeError("Rhino .3dm files need the rhino3dm package (pip install rhino3dm).") from exc
    return rhino3dm


def read_3dm_meshes(path: str) -> list[tuple[str, list]]:
    """Independent reader: [(object name, triangles in mm)] for every mesh in a .3dm file."""
    rhino3dm = _rhino()
    try:
        model = rhino3dm.File3dm.Read(path)
    except Exception:  # rhino3dm raises plain OS / runtime errors
        model = None
    if model is None:
        raise ExchangeError(f"'{os.path.basename(path)}' could not be read as a Rhino .3dm file.")
    unit = str(model.Settings.ModelUnitSystem).split(".")[-1]
    scale = {"Millimeters": 1.0, "Centimeters": 10.0, "Meters": 1000.0, "Inches": 25.4}.get(unit)
    if scale is None:
        raise ExchangeError(f"Unexpected .3dm unit '{unit}'.")
    out = []
    for obj in model.Objects:
        mesh = obj.Geometry
        if not isinstance(mesh, rhino3dm.Mesh):
            continue
        verts = [(mesh.Vertices[i].X * scale, mesh.Vertices[i].Y * scale, mesh.Vertices[i].Z * scale)
                 for i in range(len(mesh.Vertices))]
        tris = []
        for i in range(mesh.Faces.Count):
            face = mesh.Faces[i]
            a, b, c, d = face
            tris.append((verts[a], verts[b], verts[c]))
            if d != c:
                tris.append((verts[a], verts[c], verts[d]))
        out.append((obj.Attributes.Name or "", tris))
    return out


def export_3dm(kernel: GeometryKernel, shapes: Sequence[Shape], names: Sequence[str], path: str,
               quality: str = "fine") -> ExportReport:
    rhino3dm = _rhino()
    if not shapes:
        raise ExchangeError("There is no valid solid body to export.")
    report = ExportReport(path=path, fmt="3DM", unit="mm", model=None)
    model = rhino3dm.File3dm()
    model.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Millimeters
    meant = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, (shape, name) in enumerate(zip(shapes, names)):
            stl_path = os.path.join(tmp, f"body{i}.stl")
            stl = export_stl(kernel, [shape], stl_path, quality)
            if not stl.ok:
                report.problems.append(f"Body '{name}': " + " ".join(stl.problems))
                return report
            verts, faces = _indexed(read_stl(stl_path))
            mesh = rhino3dm.Mesh()
            for x, y, z in verts:
                mesh.Vertices.Add(float(x), float(y), float(z))
            for a, b, c in faces:
                mesh.Faces.AddFace(a, b, c)
            mesh.Normals.ComputeNormals()
            attributes = rhino3dm.ObjectAttributes()
            attributes.Name = name
            model.Objects.AddMesh(mesh, attributes)
            meant.append((name, mesh_stats([(verts[a], verts[b], verts[c]) for a, b, c in faces])))
    try:
        written = model.Write(path, 7)
    except Exception as exc:  # rhino3dm raises plain runtime errors
        raise ExchangeError(f"Could not write '{path}': {exc}.") from exc
    if not written or not os.path.isfile(path):
        raise ExchangeError(f"Could not write '{path}'.")

    try:
        back = read_3dm_meshes(path)
    except ExchangeError as exc:
        report.problems.append(str(exc))
        return report
    if [n for n, _t in back] != [n for n, _s in meant]:
        report.problems.append("The bodies read back do not match the bodies written.")
        return report
    total_v, total_t = 0.0, 0
    for (name, want), (_n, tris) in zip(meant, back):
        got = mesh_stats(tris)
        if got.triangles != want.triangles or abs(got.volume - want.volume) > 1e-6 * max(1.0, abs(want.volume)):
            report.problems.append(f"Body '{name}' changed when read back ({got.triangles} vs "
                                   f"{want.triangles} triangles).")
        if got.open_edges or got.nonmanifold_edges or got.volume <= 0:
            report.problems.append(f"Body '{name}' is not a closed, outward-facing mesh in the file.")
        total_v += got.volume
        total_t += got.triangles
    report.verified = True
    report.facts = (f"{len(meant)} bod{'y' if len(meant) == 1 else 'ies'} as meshes, {total_t} triangles, "
                    f"volume {total_v:.3f} mm³ read back with rhino3dm")
    return report
