# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Slot, corner fillet, midpoint and symmetric constraints."""
import math

import pytest

from forgecad.core.errors import CommandError, ProfileError
from forgecad.document.session import Session
from forgecad.sketch.constraints import ORIGIN
from forgecad.sketch.profiles import extract_regions
from forgecad.sketch.sketch import Sketch


def pt(sk, pid):
    return (sk.points[pid].x, sk.points[pid].y)


def test_slot_area_and_any_direction():
    sk = Sketch()
    sk.add_slot(0, 0, 30, 0, 10)
    assert extract_regions(sk)[0].area == pytest.approx(300 + math.pi * 25)
    diag = Sketch()
    diag.add_slot(5, 5, 25, 25, 6)
    assert extract_regions(diag)[0].area == pytest.approx(math.hypot(20, 20) * 6 + math.pi * 9)
    with pytest.raises(ProfileError):
        Sketch().add_slot(0, 0, 0, 0, 5)


def test_fillet_corner_of_rectangle():
    sk = Sketch()
    ids = sk.add_rectangle(0, 0, 40, 30)
    corner = sk.lines[ids[0]].p1                     # (0, 0)
    sk.fillet_corner(corner, 5)
    (region,) = extract_regions(sk)
    assert region.area == pytest.approx(1200 - (25 - math.pi * 25 / 4))
    assert sk.analysis().solved                      # horizontal/vertical constraints still hold
    for c in list(sk.points):
        if sk.points[c].x == 0 and sk.points[c].y == 0:
            pytest.fail("corner point should be gone")


def test_fillet_corner_errors_leave_sketch_unchanged():
    sk = Sketch()
    ids = sk.add_rectangle(0, 0, 10, 10)
    corner = sk.lines[ids[0]].p1
    before = sk.to_dict()
    with pytest.raises(ProfileError, match="does not fit"):
        sk.fillet_corner(corner, 20)
    assert sk.to_dict() == before
    lone = Sketch()
    lid = lone.add_line(0, 0, 10, 0)
    with pytest.raises(ProfileError):
        lone.fillet_corner(lone.lines[lid].p1, 1)


def test_fillet_acute_corner_of_triangle():
    sk = Sketch()
    sk.add_line(0, 0, 40, 0)
    sk.add_line(40, 0, 0, 30)
    sk.add_line(0, 30, 0, 0)
    sk.fillet_corner(sk.find_point(40, 0), 3)
    assert extract_regions(sk)[0].area < 600


def test_midpoint_and_symmetric_constraints():
    sk = Sketch()
    lid = sk.add_line(0, 0, 20, 4)
    c = sk.add_circle(7, 9, 1)
    centre = sk.circles[c].center
    sk.add_constraint("midpoint", [centre, lid])
    a, b = pt(sk, sk.lines[lid].p1), pt(sk, sk.lines[lid].p2)
    assert pt(sk, centre) == pytest.approx(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    axis = sk.add_line(0, -10, 0, 10)
    sk.add_constraint("vertical", [axis])
    sk.add_constraint("coincident", [sk.lines[axis].p1, ORIGIN])
    l2 = sk.add_line(3, 20, 9, 25)
    p1, p2 = sk.lines[l2].p1, sk.lines[l2].p2
    sk.add_constraint("symmetric", [p1, p2, axis])
    q1, q2 = pt(sk, p1), pt(sk, p2)
    assert q1[0] == pytest.approx(-q2[0], abs=1e-8) and q1[1] == pytest.approx(q2[1], abs=1e-8)


def test_commands(fake_kernel):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_slot", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 20, "y2": 0, "width": 6})
    rect = s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid,
                           "x1": -20, "y1": -20, "x2": 40, "y2": 20})["entity_ids"]
    corner = s.document.find(sid).sketch.lines[rect[0]].p1
    s.execute_dict({"command": "sketch_fillet_corner", "sketch_id": sid, "point_id": corner, "radius": 4})
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 2})["feature_id"]
    expected = (60 * 40 - (16 - math.pi * 4)) - (120 + math.pi * 9)
    assert s.document.find(eid).signature.volume == pytest.approx(expected * 2)
    with pytest.raises(CommandError):
        s.execute_dict({"command": "sketch_fillet_corner", "sketch_id": sid, "point_id": "p999", "radius": 1})


def test_sketch_offset_command(fake_kernel):
    from forgecad.document.session import Session
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    result = s.execute_dict({"command": "sketch_offset", "sketch_id": sid, "distance": 3, "join": "sharp"})
    assert result["loops"] == 1 and len(result["entity_ids"]) == 4
    from forgecad.sketch.profiles import extract_regions
    areas = sorted(r.area for r in extract_regions(s.document.find(sid).sketch))
    assert areas == pytest.approx([46 * 36 - 1200.0])          # one region: the ring between the loops
    s.undo()
    assert len(s.document.find(sid).sketch.lines) == 4
    with pytest.raises(Exception):
        s.execute_dict({"command": "sketch_offset", "sketch_id": sid, "distance": -30})
