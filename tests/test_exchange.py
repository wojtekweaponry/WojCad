# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""STL, IGES and batch export (kernel-independent parts, on the analytic kernel)."""
import math
import os
import struct

import pytest

from forgecad.commands.modeling import AddCircle, AddRectangle, CreateExtrude, CreateSketch
from forgecad.core.errors import CommandError, ExchangeError
from forgecad.document.session import Session, format_from_extension
from forgecad.exchange.batch import batch_export, find_documents, summarize
from forgecad.exchange.iges import detect_iges_length_unit
from forgecad.exchange.stl import mesh_stats, read_stl


def make_box(session, w=40.0, h=30.0, d=10.0, hole=False):
    sid = session.execute(CreateSketch(plane="XY"))["feature_id"]
    session.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=w, y2=h))
    if hole:
        session.execute(AddCircle(sketch_id=sid, cx=w / 2, cy=h / 2, radius=5))
    return session.execute(CreateExtrude(sketch_id=sid, distance=d))["feature_id"]


# --- STL -------------------------------------------------------------------
def unit_cube_ascii():
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    out = ["solid cube"]
    for t in f:
        out += ["facet normal 0 0 0", "outer loop"] + [f"vertex {v[i][0]} {v[i][1]} {v[i][2]}" for i in t]
        out += ["endloop", "endfacet"]
    return "\n".join(out + ["endsolid cube"])


def test_ascii_stl_reader_and_mesh_stats(tmp_path):
    path = tmp_path / "cube.stl"
    path.write_text(unit_cube_ascii())
    stats = mesh_stats(read_stl(str(path)))
    assert stats.triangles == 12
    assert stats.volume == pytest.approx(1.0) and stats.area == pytest.approx(6.0)
    assert (stats.open_edges, stats.nonmanifold_edges, stats.flipped_edges) == (0, 0, 0)
    assert stats.bbox == (0, 0, 0, 1, 1, 1)


def test_mesh_stats_detects_holes_and_flips():
    v = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    good = [(v[0], v[2], v[1]), (v[0], v[1], v[3]), (v[1], v[2], v[3]), (v[0], v[3], v[2])]
    s = mesh_stats(good)
    assert s.volume == pytest.approx(1 / 6) and s.open_edges == 0 and s.flipped_edges == 0
    assert mesh_stats(good[1:]).open_edges == 3
    flipped = [good[0], (v[0], v[3], v[1]), good[2], good[3]]
    assert mesh_stats(flipped).flipped_edges > 0


def test_rejects_non_stl(tmp_path):
    path = tmp_path / "x.stl"
    path.write_text("hello")
    with pytest.raises(ExchangeError):
        read_stl(str(path))


def test_stl_export_verified(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_box(s)
    report = s.export(str(tmp_path / "box.stl"))
    assert report.ok, report.summary()
    assert report.fmt == "STL" and "watertight" in report.summary()
    data = (tmp_path / "box.stl").read_bytes()
    assert struct.unpack_from("<I", data, 80)[0] == 12


def test_stl_verification_catches_distortion_and_holes(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_box(s)
    fake_kernel.stl_scale = 1.1
    report = s.export(str(tmp_path / "a.stl"))
    assert not report.ok and any("volume" in p for p in report.problems)
    fake_kernel.stl_scale = 1.0
    fake_kernel.stl_drop_triangle = True
    report = s.export(str(tmp_path / "b.stl"))
    assert not report.ok and any("watertight" in p for p in report.problems)


def test_unknown_stl_quality(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_box(s)
    with pytest.raises(ExchangeError):
        s.export(str(tmp_path / "a.stl"), quality="ultra")


# --- IGES ------------------------------------------------------------------
def iges_global(fields: str) -> str:
    return "\n".join(fields[i:i + 72].ljust(72) + f"G{i // 72 + 1:7d}" for i in range(0, len(fields), 72))


def test_iges_unit_detection_handles_hollerith_and_custom_delimiters():
    mm = iges_global("1H,,1H;,4Hpart,10Hname,with;,3Hsys,3H1.0,32,38,6,308,15,4Hpart,1.0,2,2HMM,1,0.1;")
    assert detect_iges_length_unit(mm) == "mm"
    inch = iges_global("1H//1H#/4Hpart/8Hpart.igs/3Hsys/3H1.0/32/38/6/308/15/4Hpart/1.0/1/4HINCH/1/0.1#")
    assert detect_iges_length_unit(inch) == "inch"
    assert detect_iges_length_unit("no global section") is None


@pytest.mark.parametrize("unit", ["mm", "inch"])
def test_iges_export_verified(fake_kernel, tmp_path, unit):
    s = Session(fake_kernel)
    make_box(s, hole=True)
    report = s.export(str(tmp_path / "part.igs"), unit=unit)
    assert report.ok, report.summary()
    assert report.fmt == "IGES" and f"units {unit}" in report.summary()


def test_iges_without_solids_is_a_note_not_a_failure(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_box(s)
    fake_kernel.iges_as_surfaces = True
    report = s.export(str(tmp_path / "part.iges"))
    assert report.ok and any("without solids" in w for w in report.warnings)


def test_iges_import_command(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    eid = make_box(s, hole=True)
    path = str(tmp_path / "part.igs")
    assert s.export(path).ok
    other = Session(fake_kernel)
    iid = other.execute_dict({"command": "import_file", "path": path})["feature_id"]
    assert other.document.find(iid).signature.volume == pytest.approx(s.document.find(eid).signature.volume)
    for bad in (str(tmp_path / "x.dwg"), str(tmp_path / "missing.igs")):
        with pytest.raises(CommandError):
            other.execute_dict({"command": "import_file", "path": bad})


def test_format_from_extension():
    assert [format_from_extension(p) for p in ("a.STEP", "b.stp", "c.iges", "d.IGS", "e.stl")] == \
        ["step", "step", "iges", "iges", "stl"]
    with pytest.raises(ExchangeError):
        format_from_extension("a.dxf")


# --- batch -----------------------------------------------------------------
def save_parts(kernel, folder, count=3):
    os.makedirs(folder, exist_ok=True)
    paths = []
    for i in range(count):
        s = Session(kernel)
        make_box(s, w=10.0 + i)
        paths.append(s.save(os.path.join(folder, f"part{i}.fcad")))
    return paths


@pytest.mark.parametrize("fmt, ext", [("step", ".step"), ("iges", ".igs"), ("stl", ".stl")])
def test_batch_export_all_formats(fake_kernel, tmp_path, fmt, ext):
    save_parts(fake_kernel, tmp_path / "src")
    sources = find_documents(str(tmp_path / "src"))
    assert len(sources) == 3
    results = batch_export(sources, str(tmp_path / "out"), fake_kernel, fmt)
    assert all(r.ok for r in results), summarize(results)
    assert sorted(os.listdir(tmp_path / "out")) == [f"part{i}{ext}" for i in range(3)]


def test_batch_skips_bad_documents_and_continues(fake_kernel, tmp_path):
    src = tmp_path / "src"
    save_parts(fake_kernel, src, 2)
    (src / "broken.fcad").write_text("{not json")
    empty = Session(fake_kernel)
    empty.save(str(src / "empty.fcad"))
    calls = []
    results = batch_export(find_documents(str(src)), str(tmp_path / "out"), fake_kernel,
                           progress=lambda d, t, n: calls.append((d, t, n)) or True)
    by_name = {os.path.basename(r.source): r for r in results}
    assert by_name["part0.fcad"].ok and by_name["part1.fcad"].ok
    assert not by_name["broken.fcad"].ok and not by_name["empty.fcad"].ok
    assert "2 of 4" in summarize(results)
    assert calls[-1] == (4, 4, "")
    # Existing outputs are not overwritten unless asked.
    again = batch_export(find_documents(str(src)), str(tmp_path / "out"), fake_kernel)
    assert not any(r.ok for r in again)
    assert "already exists" in {os.path.basename(r.source): r for r in again}["part0.fcad"].message
    assert all(r.ok for r in batch_export([str(src / "part0.fcad")], str(tmp_path / "out"),
                                          fake_kernel, overwrite=True))


def test_batch_skips_documents_that_rebuild_differently(fake_kernel, tmp_path):
    save_parts(fake_kernel, tmp_path / "src", 1)
    fake_kernel.volume_scale = 1.01
    (result,) = batch_export(find_documents(str(tmp_path / "src")), str(tmp_path / "out"), fake_kernel)
    assert not result.ok and "differently" in result.message


def test_batch_cancel_and_recursive_search(fake_kernel, tmp_path):
    save_parts(fake_kernel, tmp_path / "src" / "sub", 2)
    assert find_documents(str(tmp_path / "src")) == []
    sources = find_documents(str(tmp_path / "src"), recursive=True)
    assert len(sources) == 2
    results = batch_export(sources, str(tmp_path / "out"), fake_kernel, progress=lambda d, t, n: d < 1)
    assert len(results) == 1


def test_plate_volume_reference():
    # Keeps the documented reference value in the README honest.
    assert (40 * 30 - math.pi * 25) * 10 == pytest.approx(11214.602, abs=1e-3)
