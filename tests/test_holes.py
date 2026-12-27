# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Hole feature and sketch plane offsets (analytic kernel)."""
import math

import pytest

from forgecad.core.errors import CommandError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.features.hole_standards import METRIC, hole_defaults


def run(s, **kw):
    return s.execute_dict(kw)


def plate_with_marks(s, marks=((10, 10), (30, 20))):
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=40, y2=30)
    base = run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]
    top = run(s, command="create_sketch", plane="XY", offset=10)["feature_id"]
    for x, y in marks:
        run(s, command="sketch_add_circle", sketch_id=top, cx=x, cy=y, radius=1)
    return base, top


def test_table_values():
    assert hole_defaults("M6")["diameter"] == 6.6
    assert hole_defaults("M6", fit="close")["diameter"] == 6.4
    assert hole_defaults("M6", "tapped")["diameter"] == 5.0
    assert hole_defaults("M10", "tapped")["diameter"] == 8.5
    assert all(len(v) == 7 for v in METRIC.values())


def test_offset_sketch_plane(fake_kernel):
    s = Session(fake_kernel)
    sid = run(s, command="create_sketch", plane="XY", offset=10)["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=10, y2=10)
    eid = run(s, command="create_extrude", sketch_id=sid, distance=5)["feature_id"]
    assert s.document.find(eid).signature.bbox[2::3] == pytest.approx((10, 15))
    run(s, command="set_feature_params", feature_id=sid, params={"offset": -3})
    assert s.document.find(eid).signature.bbox[2::3] == pytest.approx((-3, 2))


def test_through_clearance_holes(fake_kernel):
    s = Session(fake_kernel)
    base, top = plate_with_marks(s)
    hid = run(s, command="create_hole", sketch_id=top, target=base, size="M6", depth=10)["feature_id"]
    f = s.document.find(hid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.count == 2 and f.label == "M6 clearance (normal)"
    assert f.signature.volume == pytest.approx(12000 - 2 * math.pi * 3.3 ** 2 * 10, rel=1e-9)


def test_counterbore_and_countersink_profiles(fake_kernel):
    s = Session(fake_kernel)
    base, top = plate_with_marks(s, ((20, 15),))
    hid = run(s, command="create_hole", sketch_id=top, target=base, kind="counterbore",
              size="M6", depth=10)["feature_id"]
    f = s.document.find(hid)
    expected = math.pi * (5.5 ** 2 * 6.4 + 3.3 ** 2 * (10 - 6.4))
    assert f.signature.volume == pytest.approx(12000 - expected, rel=1e-9)
    s.undo()
    hid = run(s, command="create_hole", sketch_id=top, target=base, kind="countersink",
              size="M6", depth=10)["feature_id"]
    f = s.document.find(hid)
    sink = (6.72 - 3.3) / math.tan(math.radians(45))
    cone = math.pi * sink / 3 * (6.72 ** 2 + 6.72 * 3.3 + 3.3 ** 2)
    assert f.signature.volume == pytest.approx(12000 - cone - math.pi * 3.3 ** 2 * (10 - sink), rel=1e-6)


@pytest.mark.parametrize("args", [
    {"size": "M7"}, {"size": "", "diameter": None}, {"size": "M6", "fit": "snug"},
    {"size": "M6", "purpose": "pressed"}, {"target": "f999", "size": "M6"},
    {"size": "M6", "kind": "counterbore", "counterbore_diameter": 3.0},
    {"size": "M6", "kind": "slot"},
])
def test_bad_holes_rejected(fake_kernel, args):
    s = Session(fake_kernel)
    base, top = plate_with_marks(s)
    with pytest.raises(CommandError):
        run(s, command="create_hole", **{"sketch_id": top, "target": base, **args})


def test_hole_needs_circles(fake_kernel):
    s = Session(fake_kernel)
    base, _ = plate_with_marks(s)
    empty = run(s, command="create_sketch")["feature_id"]
    hid = run(s, command="create_hole", sketch_id=empty, target=base, diameter=5.0)["feature_id"]
    assert s.document.find(hid).status is FeatureStatus.FAILED
    assert "no circles" in s.document.find(hid).message


def test_through_all_counterbore_depth_is_measured_from_the_surface(fake_kernel):
    """Regression (found by CI): the lead-in of through-all holes made counterbores 1 mm shallow."""
    s = Session(fake_kernel)
    base, top = plate_with_marks(s, ((20, 15),))
    hid = run(s, command="create_hole", sketch_id=top, target=base, kind="counterbore", size="M6")["feature_id"]
    f = s.document.find(hid)
    pts = f.profile(50.0, lead=1.0)
    assert pts == [(0.0, 0.0), (5.5, 0.0), (5.5, 7.4), (3.3, 7.4), (3.3, 51.0), (0.0, 51.0)]
