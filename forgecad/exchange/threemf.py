# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""3MF export for 3D printing, with verification.

3MF is a zip package holding an XML triangle mesh with a declared unit
(millimetre here), one named object per body. Slicers (PrusaSlicer, Cura,
Bambu Studio, OrcaSlicer) open it directly and, unlike STL, it keeps units and
body names.

Meshing goes through the verified STL path (exchange/stl.py), so every body
mesh is watertight-checked first. The written package is then opened again
with a separate parser and each object's triangle count, volume and
watertightness are compared with what was meant to be written.
"""
from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Sequence

from forgecad.core.errors import ExchangeError
from forgecad.exchange.report import ExportReport
from forgecad.exchange.stl import export_stl, mesh_stats, read_stl
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import Shape

NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                  '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                  '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                  '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                  '</Types>')
_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
         'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')


def _indexed(tris):
    index: dict = {}
    verts, faces = [], []
    for tri in tris:
        ids = []
        for v in tri:
            i = index.get(v)
            if i is None:
                i = index[v] = len(verts)
                verts.append(v)
            ids.append(i)
        if len(set(ids)) == 3:
            faces.append(ids)
    return verts, faces


def _model_xml(objects: list[tuple[str, list, list]]) -> bytes:
    ET.register_namespace("", NS)
    model = ET.Element(f"{{{NS}}}model", {"unit": "millimeter", "{http://www.w3.org/XML/1998/namespace}lang": "en-US"})
    ET.SubElement(model, f"{{{NS}}}metadata", {"name": "Application"}).text = "ForgeCAD"
    resources = ET.SubElement(model, f"{{{NS}}}resources")
    build = ET.SubElement(model, f"{{{NS}}}build")
    for n, (name, verts, faces) in enumerate(objects, start=1):
        obj = ET.SubElement(resources, f"{{{NS}}}object", {"id": str(n), "type": "model", "name": name})
        mesh = ET.SubElement(obj, f"{{{NS}}}mesh")
        vs = ET.SubElement(mesh, f"{{{NS}}}vertices")
        for x, y, z in verts:
            ET.SubElement(vs, f"{{{NS}}}vertex", {"x": repr(float(x)), "y": repr(float(y)), "z": repr(float(z))})
        ts = ET.SubElement(mesh, f"{{{NS}}}triangles")
        for a, b, c in faces:
            ET.SubElement(ts, f"{{{NS}}}triangle", {"v1": str(a), "v2": str(b), "v3": str(c)})
        ET.SubElement(build, f"{{{NS}}}item", {"objectid": str(n)})
    return ET.tostring(model, encoding="utf-8", xml_declaration=True)


def read_3mf(path: str) -> list[tuple[str, list]]:
    """Independent reader: [(object name, triangles)] in millimetres."""
    scale = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
    try:
        with zipfile.ZipFile(path) as zf:
            root = ET.fromstring(zf.read("3D/3dmodel.model"))
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ExchangeError(f"'{os.path.basename(path)}' could not be read as a 3MF file ({exc}).") from exc
    k = scale.get(root.get("unit", "millimeter"))
    if k is None:
        raise ExchangeError(f"Unknown 3MF unit '{root.get('unit')}'.")
    out = []
    for obj in root.iter(f"{{{NS}}}object"):
        verts = [(float(v.get("x")) * k, float(v.get("y")) * k, float(v.get("z")) * k)
                 for v in obj.iter(f"{{{NS}}}vertex")]
        tris = [(verts[int(t.get("v1"))], verts[int(t.get("v2"))], verts[int(t.get("v3"))])
                for t in obj.iter(f"{{{NS}}}triangle")]
        out.append((obj.get("name", ""), tris))
    return out


def export_3mf(kernel: GeometryKernel, shapes: Sequence[Shape], names: Sequence[str], path: str,
               quality: str = "fine") -> ExportReport:
    if not shapes:
        raise ExchangeError("There is no valid solid body to export.")
    objects = []
    report = ExportReport(path=path, fmt="3MF", unit="mm", model=None)
    with tempfile.TemporaryDirectory() as tmp:
        for i, (shape, name) in enumerate(zip(shapes, names)):
            stl_path = os.path.join(tmp, f"body{i}.stl")
            stl = export_stl(kernel, [shape], stl_path, quality)
            if not stl.ok:
                report.problems.append(f"Body '{name}': " + " ".join(stl.problems))
                return report
            verts, faces = _indexed(read_stl(stl_path))
            objects.append((name, verts, faces))
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
            zf.writestr("_rels/.rels", _RELS)
            zf.writestr("3D/3dmodel.model", _model_xml(objects))
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc

    try:
        back = read_3mf(path)
    except ExchangeError as exc:
        report.problems.append(str(exc))
        return report
    if [n for n, _t in back] != [o[0] for o in objects]:
        report.problems.append("The bodies read back do not match the bodies written.")
        return report
    total_v, total_t = 0.0, 0
    for (name, verts, faces), (_n, tris) in zip(objects, back):
        meant = mesh_stats([(verts[a], verts[b], verts[c]) for a, b, c in faces])
        got = mesh_stats(tris)
        if got.triangles != meant.triangles or abs(got.volume - meant.volume) > 1e-6 * max(1.0, abs(meant.volume)):
            report.problems.append(f"Body '{name}' changed when read back ({got.triangles} vs "
                                   f"{meant.triangles} triangles).")
        if got.open_edges or got.nonmanifold_edges or got.volume <= 0:
            report.problems.append(f"Body '{name}' is not a closed, outward-facing mesh in the file.")
        total_v += got.volume
        total_t += got.triangles
    report.verified = True
    report.facts = (f"{len(objects)} bod{'y' if len(objects) == 1 else 'ies'}, {total_t} triangles, "
                    f"mesh volume {total_v:.3f} mm^3, millimetres.")
    return report
