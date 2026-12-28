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


def test_round_modes_and_tool_pack_plumbing(fake_kernel):
    from forgecad.kernel.interface import check_round_mode
    check_round_mode(False, "variable", 1.0, 2.0)
    check_round_mode(True, "distance_angle", 1.0, 45.0)
    for bad in ((False, "two_distances", 1.0, 2.0), (True, "variable", 1.0, 2.0), (True, "distance_angle", 1.0, 90.0),
                (True, "two_distances", 1.0, 0.0), (False, "", 0.0, 0.0), (True, "wavy", 1.0, 1.0)):
        with pytest.raises(KernelError):
            check_round_mode(*bad)
    s = Session(fake_kernel)
    b = box(s)
    fid = run(s, command="create_fillet", target=b, size=2.0, chamfer=True, mode="two_distances", size2=1.0)["feature_id"]
    feature = s.document.find(fid)
    assert feature.status == FeatureStatus.OK and feature.params_to_dict()["mode"] == "two_distances"
    assert [p.name for p in feature.param_specs()] == ["size", "size2"]
    s.undo()
    plain = s.document.find(run(s, command="create_fillet", target=b, size=2.0)["feature_id"])
    assert "mode" not in plain.params_to_dict()        # old documents and scripts are unchanged
    s.undo()
    with pytest.raises(CommandError):
        run(s, command="create_fillet", target=b, size=2.0, mode="variable", size2=-1.0)
    scaled = s.document.find(run(s, command="create_scale_body", target=b, factor=0.5)["feature_id"])
    assert scaled.result.native["volume"] == pytest.approx(1500.0) and scaled.result.native["bbox"][3] == 20
    s.undo()
    with pytest.raises(CommandError):
        run(s, command="create_scale_body", target=b, factor=1.0)
    cut = s.document.find(run(s, command="create_plane_cut", target=b, plane="YZ", offset=10.0, keep="below")["feature_id"])
    assert cut.result.native["volume"] == pytest.approx(3000.0)
    s.undo()
    with pytest.raises(CommandError):
        run(s, command="create_plane_cut", target=b, plane="AB", offset=1.0, keep="below")
    with pytest.raises(CommandError):
        run(s, command="create_pattern", target=b, kind="linear", options={"dx": 50, "dy": 0, "dz": 0, "count": 2,
                                                                           "count2": 3, "dx2": 0, "dy2": 0, "dz2": 0})
    image = s.document.find(run(s, command="create_pattern", target=b, kind="mirror",
                                options={"plane": "YZ", "offset": 50.0, "keep": False})["feature_id"])
    assert image.result.native["bbox"][0] == 60 and image.result.native["bbox"][3] == 100
