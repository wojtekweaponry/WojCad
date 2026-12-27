# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Fillet/chamfer and pattern/mirror: validation and plumbing (analytic kernel).
Exact geometry is checked against OCCT in test_occt_kernel.py."""
import pytest

from forgecad.core.errors import CommandError, KernelError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.kernel.interface import check_edge_selector, edge_matches


def run(s, **kw):
    return s.execute_dict(kw)


def box(s):
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=40, y2=30)
    return run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]


def test_edge_selector_logic():
    vertical = ("line", (0.0, 0.0, 1.0), (0, 0, 0, 0, 0, 10))
    top = ("line", (1.0, 0.0, 0.0), (0, 30, 10, 40, 30, 10))
    rim = ("circle", (0, 0, 0), (15, 10, 10, 25, 20, 10))
    assert edge_matches({"select": "parallel", "axis": "Z"}, *vertical)
    assert not edge_matches({"select": "parallel", "axis": "Z"}, *top)
    assert edge_matches({"select": "at", "axis": "Z", "value": 10}, *top)
    assert edge_matches({"select": "at", "axis": "Z", "value": 10}, *rim)
    assert not edge_matches({"select": "at", "axis": "Z", "value": 10}, *vertical)
    assert edge_matches({"select": "circular"}, *rim) and not edge_matches({"select": "circular"}, *top)
    assert edge_matches({"select": "all", "within": [-1, -1, -1, 1, 1, 11]}, *vertical)
    assert not edge_matches({"select": "all", "within": [-1, -1, -1, 1, 1, 5]}, *vertical)
    for bad in ({"select": "some"}, {"select": "parallel"}, {"select": "at", "axis": "Z"},
                {"select": "all", "within": [1, 2]}, "all"):
        with pytest.raises(KernelError):
            check_edge_selector(bad)


def test_fillet_and_chamfer_features(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    fid = run(s, command="create_fillet", target=base, size=2,
              edges={"select": "parallel", "axis": "Z"})["feature_id"]
    f = s.document.find(fid)
    assert f.status is FeatureStatus.OK and [b.id for b in s.document.bodies()] == [fid]
    run(s, command="set_feature_params", feature_id=fid, params={"size": 50})
    assert s.document.find(fid).status is FeatureStatus.FAILED      # too large: reported, last shape kept
    assert s.document.find(fid).result_is_stale
    s.undo()
    cid = run(s, command="create_fillet", target=fid, size=1, chamfer=True,
              edges={"select": "at", "axis": "Z", "value": 10})["feature_id"]
    assert s.document.find(cid).name.startswith("Chamfer")
    for bad in ({"target": "f999"}, {"target": cid, "size": 0}, {"target": cid, "edges": {"select": "x"}}):
        with pytest.raises(CommandError):
            run(s, command="create_fillet", **{"size": 1, **bad})


@pytest.mark.parametrize("kind, options, bbox_x1", [
    ("linear", {"dx": 50, "dy": 0, "dz": 0, "count": 3}, 140),
    ("mirror", {"plane": "YZ"}, 40),
    ("circular", {"axis": "Z", "count": 4, "angle": 360}, 40),
])
def test_patterns(fake_kernel, kind, options, bbox_x1):
    s = Session(fake_kernel)
    base = box(s)
    pid = run(s, command="create_pattern", target=base, kind=kind, options=options)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.bbox[3] == pytest.approx(bbox_x1)


@pytest.mark.parametrize("kind, options", [
    ("linear", {"dx": 0, "dy": 0, "dz": 0, "count": 3}), ("linear", {"dx": 5, "dy": 0, "dz": 0, "count": 1}),
    ("circular", {"axis": "W", "count": 3}), ("circular", {"axis": "Z", "count": 3, "angle": 0}),
    ("mirror", {"plane": "AB"}), ("spiral", {}),
])
def test_bad_patterns_rejected(fake_kernel, kind, options):
    s = Session(fake_kernel)
    base = box(s)
    with pytest.raises(CommandError):
        run(s, command="create_pattern", target=base, kind=kind, options=options)
