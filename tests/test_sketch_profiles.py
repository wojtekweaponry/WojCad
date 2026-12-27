# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Sketch model and profile extraction (pure Python, no kernel)."""
import math

import pytest

from forgecad.core.errors import ProfileError
from forgecad.kernel.types import CircleLoop, PolyLoop
from forgecad.sketch.profiles import extract_regions
from forgecad.sketch.sketch import Sketch


def test_rectangle_is_one_ccw_region():
    sk = Sketch()
    sk.add_rectangle(10, 5, -10, -5)  # corners given in "wrong" order on purpose
    (region,) = extract_regions(sk)
    assert isinstance(region.outer, PolyLoop) and not region.holes
    assert region.area == pytest.approx(200.0)
    pts = region.outer.points
    signed = sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4)) / 2
    assert signed > 0  # counter-clockwise


def test_circle_inside_rectangle_becomes_hole():
    sk = Sketch()
    sk.add_rectangle(0, 0, 40, 30)
    sk.add_circle(20, 15, 5)
    (region,) = extract_regions(sk)
    assert len(region.holes) == 1 and isinstance(region.holes[0], CircleLoop)
    assert region.area == pytest.approx(1200 - math.pi * 25)


def test_island_inside_hole_and_separate_shapes():
    sk = Sketch()
    sk.add_rectangle(0, 0, 100, 100)
    sk.add_circle(50, 50, 30)      # hole
    sk.add_rectangle(45, 45, 55, 55)  # island inside the hole
    sk.add_circle(200, 0, 10)      # separate
    regions = extract_regions(sk)
    assert len(regions) == 3
    assert sorted(len(r.holes) for r in regions) == [0, 0, 1]
    assert sum(r.area for r in regions) == pytest.approx(10000 - math.pi * 900 + 100 + math.pi * 100)


def test_separately_drawn_lines_weld_into_a_loop():
    sk = Sketch()
    sk.add_line(0, 0, 10, 0)
    sk.add_line(10, 0, 0, 10)
    sk.add_line(0, 10, 0, 0)
    (region,) = extract_regions(sk)
    assert region.area == pytest.approx(50.0)


def test_empty_sketch_rejected():
    with pytest.raises(ProfileError, match="empty"):
        extract_regions(Sketch())


def test_open_profile_rejected_with_location_and_ids():
    sk = Sketch()
    ids = sk.add_rectangle(0, 0, 10, 10)
    sk.remove([ids[0]])
    with pytest.raises(ProfileError, match="open") as err:
        extract_regions(sk)
    assert err.value.entity_ids


def test_branching_profile_rejected():
    sk = Sketch()
    sk.add_rectangle(0, 0, 10, 10)
    sk.add_line(10, 10, 20, 20)
    with pytest.raises(ProfileError, match="branches|open"):
        extract_regions(sk)


def test_self_crossing_profile_rejected():
    sk = Sketch()
    for a, b in [((0, 0), (10, 10)), ((10, 10), (10, 0)), ((10, 0), (0, 10)), ((0, 10), (0, 0))]:
        sk.add_line(*a, *b)
    with pytest.raises(ProfileError, match="crosses"):
        extract_regions(sk)


@pytest.mark.parametrize("cx, r", [(0, 5), (15, 5), (30, 20)])  # crossing an edge, tangent inside, crossing from outside
def test_overlapping_or_touching_shapes_rejected(cx, r):
    sk = Sketch()
    sk.add_rectangle(0, 0, 20, 20)
    sk.add_circle(cx, 10, r)
    with pytest.raises(ProfileError, match="touch or overlap"):
        extract_regions(sk)


def test_overlapping_circles_and_duplicates_rejected():
    sk = Sketch()
    sk.add_circle(0, 0, 10)
    sk.add_circle(15, 0, 10)
    with pytest.raises(ProfileError):
        extract_regions(sk)
    sk2 = Sketch()
    sk2.add_circle(0, 0, 10)
    sk2.add_circle(0, 0, 10)
    with pytest.raises(ProfileError):
        extract_regions(sk2)


@pytest.mark.parametrize("call", [
    lambda s: s.add_rectangle(0, 0, 0, 10),
    lambda s: s.add_circle(0, 0, 0),
    lambda s: s.add_circle(0, 0, -3),
    lambda s: s.add_circle(float("nan"), 0, 1),
    lambda s: s.add_line(1, 1, 1, 1),
    lambda s: s.add_rectangle(0, 0, float("inf"), 5),
])
def test_degenerate_geometry_rejected_and_sketch_untouched(call):
    sk = Sketch()
    with pytest.raises(ProfileError):
        call(sk)
    assert sk.is_empty() and not sk.points


def test_remove_prunes_orphan_points():
    sk = Sketch()
    cid = sk.add_circle(0, 0, 5)
    sk.add_rectangle(0, 0, 1, 1)
    assert sk.remove([cid, "nope"]) == 1
    assert len(sk.points) == 4 and not sk.circles


def test_sketch_roundtrip_and_ids_stay_unique():
    sk = Sketch()
    sk.add_rectangle(0, 0, 40, 30)
    sk.add_circle(20, 15, 5)
    copy = Sketch.from_dict(sk.to_dict())
    assert copy.to_dict() == sk.to_dict()
    new_id = copy.add_circle(1, 1, 1)
    assert new_id not in sk.circles and new_id not in sk.lines and new_id not in sk.points


def test_constraint_status_is_honest():
    sk = Sketch()
    assert sk.constraint_status() == "Empty sketch"
    sk.add_rectangle(0, 0, 10, 10)   # comes with horizontal/vertical constraints
    sk.add_circle(5, 5, 2)
    assert sk.degrees_of_freedom() == (4 * 2 - 4) + 3
    assert "Under-constrained - 7" in sk.constraint_status()
