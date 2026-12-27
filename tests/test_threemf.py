# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""3MF export (fake kernel meshes are boxes; real kernel in test_occt_kernel.py)."""
import zipfile

import pytest

from forgecad.document.session import Session
from forgecad.exchange.threemf import read_3mf


def two_boxes(fake_kernel):
    s = Session(fake_kernel)
    for x in (0, 100):
        sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
        s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid,
                        "x1": x, "y1": 0, "x2": x + 40, "y2": 30})
        s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})
    return s


def test_3mf_export_is_verified(fake_kernel, tmp_path):
    s = two_boxes(fake_kernel)
    path = str(tmp_path / "parts.3mf")
    report = s.export(path)
    assert report.ok, report.summary()
    assert "2 bodies, 24 triangles" in report.summary()
    objs = read_3mf(path)
    assert [n for n, _ in objs] == ["Extrude1", "Extrude2"]
    with zipfile.ZipFile(path) as zf:
        assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= set(zf.namelist())
        assert b'unit="millimeter"' in zf.read("3D/3dmodel.model")


def test_3mf_refuses_broken_mesh(fake_kernel, tmp_path):
    s = two_boxes(fake_kernel)
    fake_kernel.stl_drop_triangle = True
    report = s.export(str(tmp_path / "bad.3mf"))
    assert not report.ok and "watertight" in report.summary()


def test_batch_accepts_3mf():
    from forgecad.exchange.batch import FORMAT_EXTENSIONS
    assert FORMAT_EXTENSIONS["3mf"] == ".3mf"
