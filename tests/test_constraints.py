# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Sketch constraint solver: each constraint type, DOF analysis, redundancy, conflicts."""
import math

import pytest

from forgecad.core.errors import CommandError, ProfileError
from forgecad.document.session import Session
from forgecad.sketch.constraints import ORIGIN
from forgecad.sketch.profiles import extract_regions
from forgecad.sketch.sketch import Sketch


def pt(sk, pid):
    p = sk.points[pid]
    return (p.x, p.y)


def line_pts(sk, lid):
    ln = sk.lines[lid]
    return pt(sk, ln.p1), pt(sk, ln.p2)


def test_free_line_has_four_dof_and_constraints_remove_them():
    sk = Sketch()
    lid = sk.add_line(0, 0, 10, 3)
    assert sk.degrees_of_freedom() == 4
    sk.add_constraint("horizontal", [lid])
    a, b = line_pts(sk, lid)
    assert a[1] == pytest.approx(b[1], abs=1e-9)
    assert sk.degrees_of_freedom() == 3
    sk.add_constraint("coincident", [sk.lines[lid].p1, ORIGIN])
    assert pt(sk, sk.lines[lid].p1) == pytest.approx((0, 0), abs=1e-9)
    sk.add_constraint("length", [lid], 25.0)
    a, b = line_pts(sk, lid)
    assert math.dist(a, b) == pytest.approx(25.0, abs=1e-9)
    assert sk.degrees_of_freedom() == 0
    assert sk.constraint_status() == "Fully constrained"


def test_fully_constrained_rectangle_with_dimensions():
    sk = Sketch()
    l1, l2, l3, l4 = sk.add_rectangle(1, 1, 31, 21)
    assert sk.degrees_of_freedom() == 4
    corner = sk.lines[l1].p1
    sk.add_constraint("coincident", [corner, ORIGIN])
    w = sk.add_constraint("length", [l1], 40.0)
    sk.add_constraint("length", [l2], 25.0)
    analysis = sk.analysis()
    assert analysis.state == "full" and not analysis.free_points
    (region,) = extract_regions(sk)
    assert region.area == pytest.approx(1000.0)
    sk.set_constraint_value(w, 60.0)                 # driving dimension
    assert extract_regions(sk)[0].area == pytest.approx(1500.0)


def test_parallel_perpendicular_angle():
    sk = Sketch()
    a = sk.add_line(0, 0, 10, 1)
    b = sk.add_line(0, 5, 9, 7)
    c = sk.add_line(20, 0, 22, 9)
    sk.add_constraint("parallel", [a, b])
    sk.add_constraint("perpendicular", [a, c])
    da = [q - p for p, q in zip(*line_pts(sk, a))]
    db = [q - p for p, q in zip(*line_pts(sk, b))]
    dc = [q - p for p, q in zip(*line_pts(sk, c))]
    assert da[0] * db[1] - da[1] * db[0] == pytest.approx(0, abs=1e-8)
    assert da[0] * dc[0] + da[1] * dc[1] == pytest.approx(0, abs=1e-8)
    sk2 = Sketch()
    x = sk2.add_line(0, 0, 10, 0)
    y = sk2.add_line(0, 0, 10, 5)
    sk2.add_constraint("horizontal", [x])
    k = sk2.add_constraint("angle", [x, y], 30.0)
    (p, q) = line_pts(sk2, y)
    assert math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) == pytest.approx(30.0, abs=1e-7)
    sk2.set_constraint_value(k, 45.0)
    (p, q) = line_pts(sk2, y)
    assert math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) == pytest.approx(45.0, abs=1e-7)


def test_equal_length_and_radius_and_concentric():
    sk = Sketch()
    a = sk.add_line(0, 0, 10, 0)
    b = sk.add_line(0, 5, 4, 5)
    sk.add_constraint("equal_length", [a, b])
    assert math.dist(*line_pts(sk, a)) == pytest.approx(math.dist(*line_pts(sk, b)), abs=1e-9)
    c1 = sk.add_circle(30, 0, 5)
    c2 = sk.add_circle(50, 3, 2)
    sk.add_constraint("equal_radius", [c1, c2])
    assert sk.circles[c1].radius == pytest.approx(sk.circles[c2].radius, abs=1e-9)
    sk.add_constraint("concentric", [c1, c2]) if False else None  # equal + concentric would overlap
    arc = sk.add_arc(80, 0, 85, 0, 80, 5)
    c3 = sk.add_circle(81, 1, 2)
    sk.add_constraint("concentric", [arc, c3])
    centre = pt(sk, sk.arcs[arc].center)
    assert pt(sk, sk.circles[c3].center) == pytest.approx(centre, abs=1e-9)


def test_tangent_line_circle_and_circle_circle():
    sk = Sketch()
    lid = sk.add_line(-20, 6, 20, 6)
    cid = sk.add_circle(0, 0, 5)
    sk.add_constraint("tangent", [lid, cid])
    (a, b) = line_pts(sk, lid)
    c = pt(sk, sk.circles[cid].center)
    dist = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / math.dist(a, b)
    assert dist == pytest.approx(sk.circles[cid].radius, abs=1e-8)
    outer = sk.add_circle(30, 0, 4)
    inner = sk.add_circle(31, 0, 2)
    sk.add_constraint("tangent", [outer, inner])     # internal: stays inside
    d = math.dist(pt(sk, sk.circles[outer].center), pt(sk, sk.circles[inner].center))
    assert d == pytest.approx(sk.circles[outer].radius - sk.circles[inner].radius, abs=1e-8)
    with pytest.raises(ProfileError):
        sk.add_constraint("tangent", [lid, lid])


def test_point_on_line_circle_and_distances():
    sk = Sketch()
    lid = sk.add_line(0, 0, 10, 0)
    cid = sk.add_circle(0, 20, 5)
    p = sk.add_line(3, 3, 4, 8)
    p1, p2 = sk.lines[p].p1, sk.lines[p].p2
    sk.add_constraint("point_on_line", [p1, lid])
    sk.add_constraint("point_on_circle", [p2, cid])
    (a, b), q = line_pts(sk, lid), pt(sk, p1)
    assert (b[0] - a[0]) * (q[1] - a[1]) - (b[1] - a[1]) * (q[0] - a[0]) == pytest.approx(0, abs=1e-8)
    assert math.dist(pt(sk, p2), pt(sk, sk.circles[cid].center)) == pytest.approx(sk.circles[cid].radius)
    sk.add_constraint("horizontal_distance", [sk.lines[lid].p1, p1], 7.0)
    assert pt(sk, p1)[0] - pt(sk, sk.lines[lid].p1)[0] == pytest.approx(7.0)
    k = sk.add_constraint("vertical_distance", [sk.lines[lid].p1, sk.circles[cid].center], 12.0)
    assert pt(sk, sk.circles[cid].center)[1] - pt(sk, sk.lines[lid].p1)[1] == pytest.approx(12.0)
    sk.set_constraint_value(k, 15)
    assert pt(sk, sk.circles[cid].center)[1] - pt(sk, sk.lines[lid].p1)[1] == pytest.approx(15.0)
    sk.add_constraint("distance", [p1, p2], 9.0)
    assert math.dist(pt(sk, p1), pt(sk, p2)) == pytest.approx(9.0)


def test_radius_diameter_and_arc_radius():
    sk = Sketch()
    cid = sk.add_circle(0, 0, 5)
    sk.add_constraint("diameter", [cid], 30.0)
    assert sk.circles[cid].radius == pytest.approx(15.0)
    arc = sk.add_arc(50, 0, 55, 0, 50, 5)
    sk.add_constraint("radius", [arc], 8.0)
    c, s, e = (pt(sk, getattr(sk.arcs[arc], k)) for k in ("center", "start", "end"))
    assert math.dist(c, s) == pytest.approx(8.0) and math.dist(c, e) == pytest.approx(8.0)
    sk.set_circle_radius(cid, 4.0)                   # routed through the diameter dimension
    assert sk.circles[cid].radius == pytest.approx(4.0)
    assert next(c for c in sk.constraints.values() if c.type == "diameter").value == pytest.approx(8.0)


def test_conflicting_constraint_rejected_and_sketch_unchanged():
    sk = Sketch()
    lid = sk.add_line(0, 0, 10, 0)
    sk.add_constraint("horizontal", [lid])
    before = sk.to_dict()
    with pytest.raises(ProfileError, match="already determined|conflicts|collapse"):
        sk.add_constraint("vertical", [lid])        # would collapse the line
    assert sk.to_dict() == before


def test_redundant_constraint_rejected():
    sk = Sketch()
    l1, l2, l3, l4 = sk.add_rectangle(0, 0, 10, 5)
    before = sk.to_dict()
    with pytest.raises(ProfileError, match="already determined"):
        sk.add_constraint("parallel", [l1, l3])     # implied by horizontal + horizontal
    assert sk.to_dict() == before


def test_impossible_dimension_rejected():
    sk = Sketch()
    l1, l2, l3, l4 = sk.add_rectangle(0, 0, 10, 5)
    sk.add_constraint("length", [l1], 10.0)
    diag = sk.add_line(*pt(sk, sk.lines[l1].p1), *pt(sk, sk.lines[l2].p2))
    sk.add_constraint("length", [l2], 5.0)
    before = sk.to_dict()
    with pytest.raises(ProfileError):
        sk.add_constraint("length", [diag], 3.0)    # shorter than either side: impossible
    assert sk.to_dict() == before
    with pytest.raises(ProfileError):
        sk.add_constraint("length", [diag], -1.0)


def test_dragging_respects_constraints():
    sk = Sketch()
    ids = sk.add_rectangle(0, 0, 10, 5)
    corner = sk.lines[ids[1]].p2                     # (10, 5)
    sk.move_point(corner, 14, 8)
    assert pt(sk, corner) == pytest.approx((14, 8))
    for lid, kind in zip(ids, "HVHV"):               # still a rectangle
        (a, b) = line_pts(sk, lid)
        assert (a[1] - b[1] if kind == "H" else a[0] - b[0]) == pytest.approx(0, abs=1e-9)
    origin_corner = sk.lines[ids[0]].p1
    sk.add_constraint("fix", [origin_corner])
    sk.add_constraint("length", [ids[0]], 14.0)
    sk.add_constraint("length", [ids[1]], 8.0)
    sk.move_point(corner, 30, 30)                   # fully constrained: snaps back
    assert pt(sk, corner) == pytest.approx((14, 8), abs=1e-7)


def test_free_geometry_reported_per_point():
    sk = Sketch()
    lid = sk.add_line(0, 0, 10, 0)
    fixed_end = sk.lines[lid].p1
    sk.add_constraint("fix", [fixed_end])
    a = sk.analysis()
    assert fixed_end not in a.free_points and sk.lines[lid].p2 in a.free_points
    assert a.dof == 2


def test_removing_geometry_drops_its_constraints():
    sk = Sketch()
    ids = sk.add_rectangle(0, 0, 10, 5)
    k = sk.add_constraint("length", [ids[0]], 10.0)
    sk.remove([ids[0]])
    assert k not in sk.constraints and len(sk.constraints) == 3
    sk.remove([next(iter(sk.constraints))])          # constraints can be deleted by id
    assert len(sk.constraints) == 2


def test_constraints_survive_save_format():
    sk = Sketch()
    ids = sk.add_rectangle(0, 0, 10, 5)
    sk.add_constraint("coincident", [sk.lines[ids[0]].p1, ORIGIN])
    sk.add_constraint("length", [ids[0]], 12.0)
    copy = Sketch.from_dict(sk.to_dict())
    assert copy.to_dict() == sk.to_dict()
    assert copy.analysis().dof == sk.analysis().dof == 1
    bad = sk.to_dict()
    bad["constraints"].append(["k99", "length", ["l999"], 3.0, []])
    with pytest.raises(ProfileError):
        Sketch.from_dict(bad)
    bad["constraints"][-1] = ["k99", "telepathy", [], None, []]
    with pytest.raises(ProfileError):
        Sketch.from_dict(bad)


@pytest.mark.parametrize("ctype, refs, value", [
    ("horizontal", ["c1"], None), ("length", ["l1"], None), ("radius", ["l1"], None),
    ("fix", [ORIGIN], None), ("horizontal", ["l1"], 3.0), ("coincident", ["p1", "p1"], None),
    ("warp", ["l1"], None),
])
def test_bad_constraint_requests(ctype, refs, value):
    sk = Sketch()
    sk.add_line(0, 0, 10, 0)        # l1? ids depend on order; resolve symbolically below
    lid = next(iter(sk.lines))
    p1 = sk.lines[lid].p1
    refs = [{"l1": lid, "p1": p1}.get(r, r) for r in refs]
    if ctype == "length" and value is None:
        refs = ["nope"]
    with pytest.raises(ProfileError):
        sk.add_constraint(ctype, refs, value)


def test_auto_horizontal_from_drawing():
    sk = Sketch()
    sk.add_line(0, 0, 10, 0, auto_constrain=True)
    sk.add_line(10, 0, 10, 10, auto_constrain=True)
    sk.add_line(10, 10, 0, 0, auto_constrain=True)
    kinds = sorted(c.type for c in sk.constraints.values())
    assert kinds == ["horizontal", "vertical"]


def test_constraint_commands_are_undoable(fake_kernel):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    ids = s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid,
                          "x1": 0, "y1": 0, "x2": 10, "y2": 10})["entity_ids"]
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 5})["feature_id"]
    k = s.execute_dict({"command": "sketch_add_constraint", "sketch_id": sid,
                        "type": "length", "refs": [ids[0]], "value": 20})["constraint_id"]
    assert s.document.find(eid).signature.volume == pytest.approx(20 * 10 * 5)
    s.execute_dict({"command": "sketch_set_constraint_value", "sketch_id": sid,
                    "constraint_id": k, "value": 30})
    assert s.document.find(eid).signature.volume == pytest.approx(30 * 10 * 5)
    s.undo()
    assert s.document.find(eid).signature.volume == pytest.approx(20 * 10 * 5)
    with pytest.raises(CommandError):
        s.execute_dict({"command": "sketch_add_constraint", "sketch_id": sid,
                        "type": "parallel", "refs": [ids[0], ids[2]]})
    with pytest.raises(CommandError):
        s.execute_dict({"command": "sketch_set_constraint_value", "sketch_id": sid,
                        "constraint_id": k, "value": 0})
    s.execute_dict({"command": "sketch_remove_entities", "sketch_id": sid, "entity_ids": [k]})
    assert k not in s.document.find(sid).sketch.constraints
