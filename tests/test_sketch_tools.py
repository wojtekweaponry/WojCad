# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Lines, arcs, polygons, point editing, and profiles containing arcs."""
import math

import pytest

from forgecad.core.errors import CommandError, ProfileError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.kernel.types import PathLoop, PolyLoop, Seg
from forgecad.sketch.profiles import extract_regions
from forgecad.sketch.sketch import Sketch


def slot(sk, length=40.0, r=5.0):
    """Obround slot: two lines and two half-circle arcs, drawn the way a user would."""
    sk.add_line(0, -r, length, -r)
    sk.add_arc(length, 0, length, -r, length, r)
    sk.add_line(length, r, 0, r)
    sk.add_arc(0, 0, 0, r, 0, -r)


def test_seg_geometry():
    quarter = Seg((1, 0), (0, 1), (0, 0), True)
    assert quarter.sweep == pytest.approx(math.pi / 2) and quarter.radius == pytest.approx(1)
    assert quarter.point_at(0.5) == pytest.approx((math.sqrt(0.5), math.sqrt(0.5)))
    back = quarter.reversed()
    assert back.sweep == pytest.approx(-math.pi / 2) and back.point_at(1.0) == pytest.approx((1, 0))
    big = Seg((1, 0), (0, -1), (0, 0), True)
    assert big.sweep == pytest.approx(1.5 * math.pi)


def test_slot_profile_has_exact_area():
    sk = Sketch()
    slot(sk)
    assert len(sk.points) == 6  # 4 shared end points + 2 arc centres
    (region,) = extract_regions(sk)
    assert isinstance(region.outer, PathLoop) and region.outer.signed_area > 0
    assert region.area == pytest.approx(40 * 10 + math.pi * 25, rel=1e-12)


def test_d_shape_line_and_arc_between_same_points():
    sk = Sketch()
    sk.add_line(-10, 0, 10, 0)
    sk.add_arc(0, 0, 10, 0, -10, 0)
    (region,) = extract_regions(sk)
    assert region.area == pytest.approx(math.pi * 100 / 2)


def test_slot_inside_plate_is_a_hole_and_arcs_cannot_touch():
    sk = Sketch()
    sk.add_rectangle(-10, -20, 60, 20)
    slot(sk)
    (region,) = extract_regions(sk)
    assert len(region.holes) == 1
    assert region.area == pytest.approx(70 * 40 - (400 + math.pi * 25))
    bad = Sketch()
    bad.add_rectangle(-10, -20, 60, 5)     # top edge tangent to the slot's straight side
    slot(bad)
    with pytest.raises(ProfileError, match="touch"):
        extract_regions(bad)


def test_polygon():
    sk = Sketch()
    ids = sk.add_polygon(0, 0, 10, 0, 6)
    assert len(ids) == 6 and len(sk.points) == 6
    (region,) = extract_regions(sk)
    assert isinstance(region.outer, PolyLoop)
    assert region.area == pytest.approx(3 * math.sqrt(3) / 2 * 100)
    for bad in (2, 129, 6.0, True):
        with pytest.raises(ProfileError):
            Sketch().add_polygon(0, 0, 10, 0, bad)


def test_polyline_shares_points_and_closes():
    sk = Sketch()
    sk.add_line(0, 0, 10, 0)
    sk.add_line(10, 0, 10, 10)
    sk.add_line(10, 10, 0, 0)
    assert len(sk.points) == 3
    assert extract_regions(sk)[0].area == pytest.approx(50)


@pytest.mark.parametrize("args", [(0, 0, 0, 0, 5, 5), (0, 0, 5, 0, 0, 0), (0, 0, 5, 0, 10, 0)])
def test_degenerate_arcs_rejected(args):
    sk = Sketch()
    with pytest.raises(ProfileError):
        sk.add_arc(*args)
    assert sk.is_empty() and not sk.points


def test_arc_end_is_projected_onto_the_circle():
    sk = Sketch()
    aid = sk.add_arc(0, 0, 10, 0, 0, 3)   # end given at the wrong radius
    end = sk.points[sk.arcs[aid].end]
    assert (end.x, end.y) == pytest.approx((0, 10))


def test_moving_points_moves_shared_corners_and_keeps_arcs_round():
    sk = Sketch()
    slot(sk)
    corner = sk.find_point(40, -5)
    sk.move_point(corner, 50, -5)          # drags the arc start; the arc end follows round
    arc = next(a for a in sk.arcs.values() if a.start == corner)
    c, s, e = (sk.points[arc.center], sk.points[arc.start], sk.points[arc.end])
    assert math.hypot(e.x - c.x, e.y - c.y) == pytest.approx(math.hypot(s.x - c.x, s.y - c.y))
    line = next(ln for ln in sk.lines.values() if corner in (ln.p1, ln.p2))
    assert (sk.points[corner].x, sk.points[corner].y) == (50, -5) and line


def test_invalid_move_is_rolled_back():
    sk = Sketch()
    sk.add_line(0, 0, 10, 0)
    p2 = sk.find_point(10, 0)
    before = sk.to_dict()
    with pytest.raises(ProfileError):
        sk.move_point(p2, 0, 0)            # zero-length line
    assert sk.to_dict() == before
    with pytest.raises(ProfileError):
        sk.move_point("nope", 1, 1)


def test_arcs_survive_save_format_and_old_files_still_load():
    sk = Sketch()
    slot(sk)
    copy = Sketch.from_dict(sk.to_dict())
    assert copy.to_dict() == sk.to_dict()
    old = sk.to_dict()
    old.pop("arcs")
    old["lines"] = old["lines"][:1]
    Sketch.from_dict(old)                  # files from 0.1.0 have no "arcs" key


def test_corrupt_arc_in_file_rejected():
    sk = Sketch()
    sk.add_arc(0, 0, 10, 0, 0, 10)
    data = sk.to_dict()
    data["points"] = [[pid, x, y * (1.5 if i == 1 else 1)] for i, (pid, x, y) in enumerate(data["points"])]
    with pytest.raises(ProfileError):
        Sketch.from_dict(data)


def test_slot_commands_extrude_and_edit(fake_kernel):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    run = lambda **kw: s.execute_dict({"sketch_id": sid, **kw})
    run(command="sketch_add_line", x1=0, y1=-5, x2=40, y2=-5)
    run(command="sketch_add_arc", cx=40, cy=0, sx=40, sy=-5, ex=40, ey=5)
    run(command="sketch_add_line", x1=40, y1=5, x2=0, y2=5)
    run(command="sketch_add_arc", cx=0, cy=0, sx=0, sy=5, ex=0, ey=-5)
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    assert s.document.find(eid).signature.volume == pytest.approx((400 + math.pi * 25) * 10)

    sk = s.document.find(sid).sketch
    run(command="sketch_move_point", point_id=sk.find_point(0, -5), x=0, y=-6)  # shared corner: line and arc move together
    assert s.document.find(eid).status in (FeatureStatus.OK, FeatureStatus.FAILED)
    s.undo()
    assert s.document.find(eid).signature.volume == pytest.approx((400 + math.pi * 25) * 10)

    cid = run(command="sketch_add_circle", cx=20, cy=0, radius=2)["entity_ids"][0]
    run(command="sketch_set_circle_radius", circle_id=cid, radius=3)
    assert s.document.find(eid).signature.volume == pytest.approx((400 + math.pi * 25 - math.pi * 9) * 10)
    run(command="sketch_add_polygon", cx=100, cy=0, vx=110, vy=0, sides=6)
    assert s.document.find(eid).signature.solids == 2
    for bad in ({"command": "sketch_set_circle_radius", "circle_id": cid, "radius": 0},
                {"command": "sketch_move_point", "point_id": "p999", "x": 0, "y": 0},
                {"command": "sketch_add_polygon", "cx": 0, "cy": 0, "vx": 1, "vy": 0, "sides": 2},
                {"command": "sketch_remove_entities", "entity_ids": ["a999"]}):
        with pytest.raises(CommandError):
            run(**bad)
    arc_id = next(iter(s.document.find(sid).sketch.arcs))
    run(command="sketch_remove_entities", entity_ids=[arc_id])
    assert s.document.find(eid).status is FeatureStatus.FAILED


def test_dragging_an_arc_end_keeps_the_dragged_position():
    """Regression (found by CI): the end point of an arc used to snap back onto the old circle."""
    sk = Sketch()
    slot(sk)
    end = sk.find_point(0, -5)        # end of the left arc, start of the bottom line
    sk.move_point(end, 0, -6)
    assert (sk.points[end].x, sk.points[end].y) == pytest.approx((0, -6))
    for arc in sk.arcs.values():
        c, s, e = (sk.points[arc.center], sk.points[arc.start], sk.points[arc.end])
        assert math.hypot(e.x - c.x, e.y - c.y) == pytest.approx(math.hypot(s.x - c.x, s.y - c.y), abs=1e-8)
    assert extract_regions(sk)
