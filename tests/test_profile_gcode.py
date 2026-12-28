# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Profile-cutting G-code: planning, writing and independent read-back."""
import math

import pytest

from forgecad.cam.profile import CutSettings, plan, signed_area, simulate, write_gcode
from forgecad.core.errors import ExchangeError
from forgecad.document.session import Session
from forgecad.exchange.dxf import sketch_entities
from forgecad.sketch.sketch import Sketch


def plate():
    sk = Sketch()
    sk.add_rectangle(0, 0, 100, 60)
    sk.add_circle(20, 30, 5)
    sk.add_slot(50, 30, 80, 30, 8)
    return sketch_entities(sk)


def test_plan_orders_holes_first_and_orients():
    contours, notes = plan(plate())
    assert [c.is_hole for c in contours] == [True, True, False]
    for c in contours:
        assert (signed_area(c.path) > 0) == c.is_hole      # holes CCW, outline CW
    assert not notes


def test_written_program_is_checked(tmp_path):
    path = str(tmp_path / "plate.nc")
    report = write_gcode(plate(), path, CutSettings(feed=3000, pierce_delay=0.4, lead_in=2))
    slot = 2 * 30 + math.pi * 8
    exact = 320 + 2 * math.pi * 5 + slot
    lead_total = 2 + 2 + 2.0                              # hole lead-in clamped to <= 0.5 x size
    assert report["pierces"] == 3
    assert exact < report["cut_length"] <= exact + lead_total + 1e-6
    x0, y0, x1, y1 = report["extents"]
    assert -2.001 <= x0 <= 0 and -2.001 <= y0 <= 0 and x1 == pytest.approx(100) and y1 == pytest.approx(60)
    text = open(path).read()
    lines = text.splitlines()
    assert "SIMULATOR" in text and lines.count("M3") == 3 and lines.count("M5") == 3
    assert "G3 " in text and "G2 " not in text      # arcs here are all in holes, cut CCW
    assert lines[-1] == "M30"


def test_simulator_catches_bad_programs():
    s = CutSettings()
    bad_arc = "G0 X0 Y0\nM3\nG2 X10 Y0 I4 J0\nM5\n"
    assert any("radius" in e for e in simulate(bad_arc, s)["errors"])
    rapid_on = "M3\nG0 X10 Y0\nM5\n"
    assert any("rapid" in e for e in simulate(rapid_on, s)["errors"])
    left_on = "M3\nG1 X10 Y0 F100\n"
    assert any("torch on" in e for e in simulate(left_on, s)["errors"])
    good = "G0 X10 Y0\nM3\nG3 X-10 Y0 I-10 J0 F100\nG3 X10 Y0 I10 J0\nM5\n"
    r = simulate(good, s)
    assert not r["errors"] and r["cut_length"] == pytest.approx(2 * math.pi * 10)


def test_open_paths_and_settings():
    contours, notes = plan([("line", (0, 0), (10, 0)), ("line", (10, 0), (10, 5))])
    assert len(contours) == 1 and not contours[0].closed and notes
    with pytest.raises(ExchangeError):
        CutSettings(feed=0).check()
    with pytest.raises(ExchangeError):
        CutSettings(torch_on="M3; rm").check()
    with pytest.raises(ExchangeError):
        plan([])


def test_nested_part_inside_hole(tmp_path):
    sk = Sketch()
    sk.add_rectangle(0, 0, 100, 100)
    sk.add_rectangle(20, 20, 80, 80)      # hole
    sk.add_circle(50, 50, 10)             # a part inside the hole
    contours, _ = plan(sketch_entities(sk))
    assert [c.depth for c in contours] == [2, 1, 0]
    write_gcode(sketch_entities(sk), str(tmp_path / "n.nc"))


def test_session_sketch_gcode(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 50, "y2": 20})
    report = s.export_gcode("sketch", str(tmp_path / "s.nc"), sketch_id=sid)
    assert report["pierces"] == 1


def test_outline_arcs_are_clockwise(tmp_path):
    sk = Sketch()
    sk.add_slot(0, 0, 40, 0, 10)            # a slot-shaped part: its end arcs are on the outline
    path = str(tmp_path / "slot.nc")
    write_gcode(sketch_entities(sk), path)
    text = open(path).read()
    assert "G2 " in text and "G3 " not in text


def test_kerf_compensation_on_occt(tmp_path):
    pytest.importorskip("OCP")
    from forgecad.kernel.occt_kernel import OcctKernel
    k = OcctKernel()
    entities = plate()                    # 100 x 60 outline, R5 hole, 30 x 8 slot
    report = write_gcode(entities, str(tmp_path / "k.nc"), CutSettings(kerf=1.6, lead_in=0), offsetter=k.offset_contour)
    from forgecad.cam.profile import region_area
    kerf = 0.8
    outline = 2 * (100 + 60) + 2 * math.pi * kerf        # perimeter of the grown rectangle (round corners)
    hole = 2 * math.pi * (5 - kerf)
    slot = 2 * 30 + 2 * math.pi * (4 - kerf)
    assert report["cut_length"] == pytest.approx(outline + hole + slot, rel=1e-6)
    assert "Kerf compensation: path offset 0.8 mm" in open(tmp_path / "k.nc").read()
    with pytest.raises(ExchangeError, match="narrower than"):
        write_gcode(entities, str(tmp_path / "x.nc"), CutSettings(kerf=12), offsetter=k.offset_contour)
    with pytest.raises(ExchangeError, match="needs the geometry kernel"):
        write_gcode(entities, str(tmp_path / "y.nc"), CutSettings(kerf=1))
    assert region_area(k.offset_contour(entities[:4], 2.0))[0] == pytest.approx(100 * 60 + 2 * 320 / 2 * 2 + math.pi * 4)
