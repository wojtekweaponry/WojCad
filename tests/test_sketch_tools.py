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


# --- three-point and tangent arcs, trim and extend ------------------------------------------
def _arc(sk, aid):
    a = sk.arcs[aid]
    c, s, e = sk.points[a.center], sk.points[a.start], sk.points[a.end]
    return (c.x, c.y), (s.x, s.y), (e.x, e.y)


def test_three_point_arc_either_way_round():
    sk = Sketch()
    aid = sk.add_arc_3pt(10, 0, 0, 10, -10, 0)            # over the top: counter-clockwise
    c, s, e = _arc(sk, aid)
    assert c == pytest.approx((0, 0)) and s == pytest.approx((10, 0)) and e == pytest.approx((-10, 0))
    bid = sk.add_arc_3pt(10, 20, 0, 10, -10, 20)          # under: runs from the last point
    c, s, e = _arc(sk, bid)
    assert c == pytest.approx((0, 20)) and s == pytest.approx((-10, 20)) and e == pytest.approx((10, 20))
    with pytest.raises(ProfileError):
        sk.add_arc_3pt(0, 0, 1, 1, 2, 2)


def test_tangent_arc_continues_a_line_smoothly():
    sk = Sketch()
    lid = sk.add_line(0, 0, 20, 0)
    aid = sk.add_tangent_arc(lid, 30, 10)                 # quarter turn to the left
    c, s, e = _arc(sk, aid)
    assert c == pytest.approx((20, 10)) and s == pytest.approx((20, 0)) and e == pytest.approx((30, 10))
    rid = sk.add_tangent_arc(aid, 40, 20)                 # S-bend off the arc's end, turning right
    c, s, e = _arc(sk, rid)
    assert e == pytest.approx((30, 10)) and s == pytest.approx((40, 20)) and c == pytest.approx((40, 10))
    with pytest.raises(ProfileError):
        sk.add_tangent_arc(lid, -10, 0)                   # straight back along the line: no arc
    # a closed slot drawn with lines and tangent arcs is a valid profile
    sk = Sketch()
    a = sk.add_line(0, 0, 30, 0)
    b = sk.add_tangent_arc(a, 30, 10)
    c2 = sk.add_line(30, 10, 0, 10)
    sk.add_tangent_arc(c2, 0, 0)
    region, = extract_regions(sk)
    assert region.area == pytest.approx(30 * 10 + math.pi * 25)
    del b


def test_trim_lines_between_crossings():
    sk = Sketch()
    h = sk.add_line(0, 0, 30, 0)
    sk.add_line(10, -5, 10, 5)
    sk.add_line(20, -5, 20, 5)
    left, right = sk.trim(h, 15, 0)                       # cut out the middle piece
    ends = sorted(sorted(((sk.points[sk.lines[i].p1].x), sk.points[sk.lines[i].p2].x)) for i in (left, right))
    assert ends == [[0, 10], [20, 30]]
    kept = sk.trim(right, 25, 0)                          # the end piece goes
    assert kept == [] and right not in sk.lines


def test_trim_circle_and_arc():
    sk = Sketch()
    cid = sk.add_circle(0, 0, 10)
    sk.add_line(-20, 0, 20, 0)
    aid, = sk.trim(cid, 0, -10)                           # remove the lower half
    c, s, e = _arc(sk, aid)
    assert s == pytest.approx((10, 0), abs=1e-9) and e == pytest.approx((-10, 0), abs=1e-9) and cid not in sk.circles
    sk.add_line(5, -20, 5, 20)
    sk.add_line(-5, -20, -5, 20)
    pieces = sk.trim(aid, 0, 10)                          # notch the top: two arcs remain
    assert len(pieces) == 2
    h = math.sqrt(75)
    spans = sorted((*_arc(sk, p)[1], *_arc(sk, p)[2]) for p in pieces)
    assert spans[0] == pytest.approx((-5, h, -10, 0), abs=1e-9)
    assert spans[1] == pytest.approx((10, 0, 5, h), abs=1e-9)
    with pytest.raises(ProfileError):
        Sketch().trim("c9", 0, 0)


def test_extend_line_to_line_and_circle():
    sk = Sketch()
    lid = sk.add_line(0, 0, 10, 0)
    sk.add_line(25, -5, 25, 5)
    pid = sk.extend(lid)
    assert (sk.points[pid].x, sk.points[pid].y) == pytest.approx((25, 0))
    sk2 = Sketch()
    l2 = sk2.add_line(0, 0, 0, 3)
    sk2.add_circle(0, 20, 5)
    pid = sk2.extend(l2)
    assert sk2.points[pid].y == pytest.approx(15)
    with pytest.raises(ProfileError):
        Sketch().extend("l1")
    sk3 = Sketch()
    l3 = sk3.add_line(0, 0, 10, 0)
    with pytest.raises(ProfileError, match="Nothing lies ahead"):
        sk3.extend(l3)


def test_new_tools_as_commands(fake_kernel):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]

    def sk():
        return s.document.find(sid).sketch
    lid = s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 20, "y2": 0})["entity_ids"][0]
    aid = s.execute_dict({"command": "sketch_add_tangent_arc", "sketch_id": sid, "from_id": lid, "x": 30, "y": 10})["entity_ids"][0]
    assert aid in sk().arcs
    three = s.execute_dict({"command": "sketch_add_arc_3pt", "sketch_id": sid,
                            "x1": 0, "y1": 30, "x2": 10, "y2": 40, "x3": 20, "y3": 30})["entity_ids"][0]
    assert three in sk().arcs
    v = s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": 40, "y1": -5, "x2": 40, "y2": 5})["entity_ids"][0]
    stub = s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": 45, "y1": 2, "x2": 44, "y2": 2})["entity_ids"][0]
    pid = s.execute_dict({"command": "sketch_extend", "sketch_id": sid, "line_id": stub})["point_id"]
    assert sk().points[pid].x == pytest.approx(40.0)          # reached the vertical line
    left = s.execute_dict({"command": "sketch_trim", "sketch_id": sid, "entity_id": v, "x": 40, "y": 4})["entity_ids"]
    assert left == [v] and max(sk().points[sk().lines[v].p1].y, sk().points[sk().lines[v].p2].y) == pytest.approx(2.0)
    s.undo()
    assert len(sk().lines[v].__dict__) and sk().points[sk().lines[v].p2].y == pytest.approx(5.0)
    with pytest.raises(CommandError):
        s.execute_dict({"command": "sketch_extend", "sketch_id": sid, "line_id": "nope"})


def test_inferred_constraints_while_drawing():
    sk = Sketch()
    a = sk.add_line(0, 0, 40, 1, auto_constrain=True)          # 1.4 degrees off: made horizontal
    pa, pb = sk.points[sk.lines[a].p1], sk.points[sk.lines[a].p2]
    assert pa.y == pytest.approx(pb.y) and [c.type for c in sk.constraints.values()] == ["horizontal"]
    b = sk.add_line(pb.x, pb.y, pb.x + 0.5, pb.y + 30, auto_constrain=True)   # nearly vertical
    assert sk.points[sk.lines[b].p2].x == pytest.approx(sk.points[sk.lines[b].p1].x)
    c = sk.add_line(sk.points[sk.lines[b].p2].x, sk.points[sk.lines[b].p2].y, 10, 10, auto_constrain=True)
    kinds = [k.type for k in sk.constraints.values()]
    assert kinds == ["horizontal", "vertical"]                  # a free slant: nothing implied
    # square to a joined slanted line
    sk2 = Sketch()
    s1 = sk2.add_line(0, 0, 30, 20, auto_constrain=True)
    s2 = sk2.add_line(30, 20, 30 - 20 * 0.99, 20 + 30, auto_constrain=True)
    assert [k.type for k in sk2.constraints.values()] == ["perpendicular"]
    a1, b1 = sk2.points[sk2.lines[s1].p1], sk2.points[sk2.lines[s1].p2]
    p, q = sk2.points[sk2.lines[s2].p1], sk2.points[sk2.lines[s2].p2]
    assert (b1.x - a1.x) * (q.x - p.x) + (b1.y - a1.y) * (q.y - p.y) == pytest.approx(0.0, abs=1e-6)
    # an end landing on another line stays on it
    sk3 = Sketch()
    sk3.add_line(0, 0, 0, 40)
    t = sk3.add_line(20, 13, 0, 13.0, auto_constrain=True)
    assert sorted(k.type for k in sk3.constraints.values()) == ["horizontal", "point_on_line"]
    del c, s1, t


def test_mirror_half_profile_closes():
    sk = Sketch()
    axis = sk.add_line(0, -5, 0, 50)
    sk.construction.add(axis)
    sk.add_line(0, 0, 20, 0)
    sk.add_line(20, 0, 20, 30)
    sk.add_tangent_arc(list(sk.lines)[-1], 10, 40)
    sk.add_line(10, 40, 0, 40)
    half = [i for i in list(sk.lines) + list(sk.arcs) if i != axis]
    new = sk.mirror(half, axis)
    assert len(new) == 4
    region, = extract_regions(sk)
    assert region.area == pytest.approx(2 * (20 * 30 + math.pi * 100 / 4 + 10 * 10), rel=1e-9)
    with pytest.raises(ProfileError):
        sk.mirror(half, "c1")


def test_length_entry_with_units():
    from forgecad.core.expressions import ExpressionError, parse_length
    assert parse_length("3/8in") == pytest.approx(9.525)
    assert parse_length('3/8"') == pytest.approx(9.525)
    assert parse_length("1 1/2 in") == pytest.approx(38.1)
    assert parse_length("10 + 2in") == pytest.approx(60.8)
    assert parse_length("2cm") == pytest.approx(20.0)
    assert parse_length("w / 2", {"w": 40}) == pytest.approx(20.0)
    for bad in ("", "1 1/0 in", "abc"):
        with pytest.raises(ExpressionError):
            parse_length(bad)
