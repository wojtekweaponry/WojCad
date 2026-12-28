# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Direct editing: push/pull and remove faces with face rules (analytic kernel).
Exact geometry is checked on the real kernel in test_occt_kernel.py."""
import math

import pytest

from forgecad.core.errors import CommandError, KernelError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.kernel.interface import check_face_selector, face_matches


def run(s, **kw):
    return s.execute_dict(kw)


def box(s, hole=False):
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=40, y2=30)
    if hole:
        run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=5)
    return run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]


def test_face_rule_logic():
    top = ("plane", (0, 0, 1.0), 0.0, (0, 0, 10, 40, 30, 10))
    side = ("plane", (1.0, 0, 0), 0.0, (40, 0, 0, 40, 30, 10))
    bore = ("cylinder", (0, 0, 1.0), 5.0, (15, 10, 0, 25, 20, 10))
    assert face_matches({"select": "plane", "normal": "Z", "value": 10}, *top)
    assert not face_matches({"select": "plane", "normal": "Z", "value": 0}, *top)
    assert face_matches({"select": "plane", "normal": "X"}, *side)
    assert face_matches({"select": "cylinder", "radius": 5}, *bore)
    assert not face_matches({"select": "cylinder", "radius": 3.3}, *bore)
    assert face_matches({"select": "cylinder", "axis": "Z"}, *bore)
    assert not face_matches({"select": "cylinder", "axis": "X"}, *bore)
    for bad in ({"select": "sphere"}, {"select": "plane"}, {"select": "plane", "normal": "Q"},
                {"select": "cylinder", "radius": "big"}, {"select": "cylinder", "within": [1]}):
        with pytest.raises(KernelError):
            check_face_selector(bad)


def test_push_pull_top_face(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    pid = run(s, command="create_push_pull", target=base,
              faces={"select": "plane", "normal": "Z", "value": 10}, distance=5)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK and f.signature.volume == pytest.approx(18000)
    run(s, command="set_feature_params", feature_id=pid, params={"distance": -4})
    assert s.document.find(pid).signature.volume == pytest.approx(7200)
    assert [b.id for b in s.document.bodies()] == [pid]
    for bad in ({"distance": 0}, {"faces": {"select": "sphere"}}, {"target": "f99"}):
        with pytest.raises(CommandError):
            run(s, command="create_push_pull", **{"target": pid, "faces": {"select": "plane", "normal": "Z"},
                                                  "distance": 1, **bad})


def test_remove_faces_fills_a_hole(fake_kernel):
    s = Session(fake_kernel)
    base = box(s, hole=True)
    rid = run(s, command="create_remove_faces", target=base, faces={"select": "cylinder", "radius": 5})["feature_id"]
    assert s.document.find(rid).signature.volume == pytest.approx(12000)
    plain = box(s)
    rid2 = run(s, command="create_remove_faces", target=plain, faces={"select": "cylinder"})["feature_id"]
    assert s.document.find(rid2).status is FeatureStatus.FAILED        # nothing to remove: reported
    assert math.isfinite(s.document.find(rid).signature.volume)


def test_cone_and_torus_rules():
    cone = ("cone", (0.0, 0.0, 1.0), 0.0, (0, 0, 0, 10, 10, 3), 45.0)
    assert face_matches({"select": "cone", "angle": 45}, *cone)
    assert face_matches({"select": "cone", "axis": "Z"}, *cone)
    assert not face_matches({"select": "cone", "angle": 41}, *cone)
    assert not face_matches({"select": "cylinder"}, *cone)
    torus = ("torus", (0.0, 0.0, 1.0), 2.0, (0, 0, 0, 10, 10, 3))
    assert face_matches({"select": "torus", "radius": 2}, *torus)
    assert not face_matches({"select": "torus", "radius": 3}, *torus)
    for bad in ({"select": "cone", "angle": "steep"}, {"select": "torus", "axis": "W"}):
        with pytest.raises(KernelError):
            check_face_selector(bad)


def test_stretch_feature_on_fake(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    sid = run(s, command="create_stretch", target=base, faces={"select": "plane", "normal": "X", "value": 40},
              dx=10)["feature_id"]
    f = s.document.find(sid)
    assert f.status is FeatureStatus.OK and f.signature.volume == pytest.approx(50 * 30 * 10)
    run(s, command="set_feature_params", feature_id=sid, params={"dx": -10.0})
    assert s.document.find(sid).signature.volume == pytest.approx(30 * 30 * 10)
    for bad in ({"dx": 0}, {"band": -1}, {"rx": 120}, {"continuity": "G3"}):
        with pytest.raises(CommandError):
            run(s, command="create_stretch", **{"target": sid, "faces": {"select": "plane", "normal": "X"},
                                                "dx": 1, **bad})


def test_edit_cut_feature_on_fake(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    eid = run(s, command="edit_cut", target=base, face={"select": "plane", "normal": "X", "value": 20},
              grow_length=5)["feature_id"]
    assert s.document.find(eid).signature.volume == pytest.approx(12000 + 2000 - 300 * 10)
    with pytest.raises(CommandError):
        run(s, command="edit_cut", target=eid, face={"select": "plane", "normal": "X"})          # nothing to change
