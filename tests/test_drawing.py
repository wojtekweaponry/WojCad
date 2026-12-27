# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Drawing views laid out and written as DXF + SVG (fake kernel; OCCT views in test_occt_kernel.py)."""
import pytest

pytest.importorskip("ezdxf")

from forgecad.document.session import Session  # noqa: E402
from forgecad.exchange.drawing import bounds, clean, layout, write_drawing  # noqa: E402
from forgecad.exchange.dxf import read_dxf  # noqa: E402


def rect(x0, y0, x1, y1):
    c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [("line", c[i], c[(i + 1) % 4]) for i in range(4)]


def test_clean_removes_duplicates_and_covered_hidden_lines():
    vis = rect(0, 0, 10, 5) + rect(0, 0, 10, 5) + [("line", (1, 1), (1, 1))]
    hid = [("line", (10, 0), (0, 0)), ("line", (3, 0), (3, 5))]
    v, h = clean(vis, hid)
    assert len(v) == 4 and h == [("line", (3, 0), (3, 5))]


def test_third_angle_layout():
    views = {"front": (rect(0, 0, 40, 10), []), "top": (rect(0, 0, 40, 30), []),
             "right": (rect(0, 0, 30, 10), [])}
    placed = layout(views, gap=20)
    f, t, r = (placed[v][2] for v in ("front", "top", "right"))
    assert f == pytest.approx((0, 0, 40, 10))
    assert t == pytest.approx((0, 30, 40, 60))          # above the front view
    assert r == pytest.approx((60, 0, 90, 10))          # right of the front view
    assert bounds(placed["top"][0]) == pytest.approx(t)


def test_write_drawing_dxf_and_svg(tmp_path):
    views = {"front": (rect(0, 0, 40, 10), [("line", (15, 0), (15, 10))]),
             "top": (rect(0, 0, 40, 30) + [("circle", (20, 15), 5)], [])}
    path = str(tmp_path / "d.dxf")
    report = write_drawing(views, path, title="Plate", svg_path=str(tmp_path / "d.svg"))
    assert report["visible"] == 9 and report["hidden"] == 1
    assert (tmp_path / "d.svg").read_text().lstrip().startswith("<?xml")
    import ezdxf
    doc = ezdxf.readfile(path)
    assert doc.layers.get("HIDDEN").dxf.linetype == "HIDDEN_MM"
    assert sum(1 for e in doc.modelspace() if e.dxftype() == "DIMENSION") == 4
    assert read_dxf(path)["skipped"].get("TEXT") == 3


def test_session_drawing(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})
    report = s.export_drawing(str(tmp_path / "part.dxf"), views=("front", "top", "right"))
    assert report["views"] == ["front", "top", "right"] and report["visible"] == 12
    assert (tmp_path / "part.svg").exists()


def test_polylines_count_once(tmp_path):
    poly = ("poly", [(0, 0), (5, 2), (10, 0), (15, 3)])
    report = write_drawing({"iso": ([poly, ("line", (0, 0), (15, 0))], [])}, str(tmp_path / "p.dxf"))
    assert report["visible"] == 2
