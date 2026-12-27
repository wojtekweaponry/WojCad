# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Cut/add extrusions, revolve, Booleans and construction geometry (analytic kernel)."""
import math

import pytest

from forgecad.commands.modeling import SetSuppressed
from forgecad.core.errors import CommandError, KernelError, ProfileError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.kernel.interface import check_revolve_input
from forgecad.kernel.types import CircleLoop, PolyLoop, Region
from forgecad.sketch.profiles import extract_regions
from forgecad.sketch.sketch import Sketch


def run(s, **kw):
    return s.execute_dict(kw)


def box(s, x0=0, y0=0, w=40, h=30, d=10, plane="XY"):
    sid = run(s, command="create_sketch", plane=plane)["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=x0, y1=y0, x2=x0 + w, y2=y0 + h)
    return run(s, command="create_extrude", sketch_id=sid, distance=d)["feature_id"]


def test_cut_makes_a_pocket_and_hides_the_original_body(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    base = box(s)
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=5)
    cut = run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)["feature_id"]
    f = s.document.find(cut)
    assert f.status is FeatureStatus.OK and f.name.startswith("Cut")
    assert f.signature.volume == pytest.approx(12000 - math.pi * 25 * 10)
    assert [b.id for b in s.document.bodies()] == [cut]          # the plate is now the cut body
    assert s.export(str(tmp_path / "p.step")).ok
    s.execute(SetSuppressed(feature_id=cut, suppressed=True))   # suppressing brings the plate back
    assert [b.id for b in s.document.bodies()] == [base]


def test_add_to_body_and_edit_upstream(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=100, y1=0, x2=110, y2=10)
    boss = run(s, command="create_extrude", sketch_id=sid, distance=5, operation="add", target=base)["feature_id"]
    assert s.document.find(boss).signature.volume == pytest.approx(12000 + 500)
    run(s, command="set_feature_params", feature_id=base, params={"distance": 20})
    assert s.document.find(boss).signature.volume == pytest.approx(24000 + 500)   # downstream rebuilt


def test_cut_without_valid_target_rejected(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_circle", sketch_id=sid, cx=5, cy=5, radius=1)
    for bad in ({"operation": "cut"}, {"operation": "cut", "target": "f999"},
                {"operation": "cut", "target": sid}, {"operation": "blend", "target": base}):
        with pytest.raises(CommandError):
            run(s, command="create_extrude", sketch_id=sid, distance=5, **bad)
    run(s, command="create_extrude", sketch_id=sid, distance=5, operation="cut", target=base)
    with pytest.raises(CommandError):     # the plate was consumed by the cut
        run(s, command="create_extrude", sketch_id=sid, distance=5, operation="cut", target=base)


def test_revolve_washer_by_pappus(fake_kernel):
    s = Session(fake_kernel)
    sid = run(s, command="create_sketch", plane="XZ")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=5, y1=0, x2=15, y2=20)
    rid = run(s, command="create_revolve", sketch_id=sid, axis="Y", angle=360)["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK
    assert f.signature.volume == pytest.approx(math.pi * (15 ** 2 - 5 ** 2) * 20)
    run(s, command="set_feature_params", feature_id=rid, params={"angle": 90})
    assert s.document.find(rid).signature.volume == pytest.approx(math.pi * (15 ** 2 - 5 ** 2) * 20 / 4)
    b = s.document.find(rid).signature.bbox
    assert b[0] == pytest.approx(0, abs=1e-6) and b[3] == pytest.approx(15, abs=1e-6)


def test_revolve_about_a_construction_line(fake_kernel):
    s = Session(fake_kernel)
    sid = run(s, command="create_sketch")["feature_id"]
    axis = run(s, command="sketch_add_line", sketch_id=sid, x1=0, y1=-50, x2=0, y2=50)["entity_ids"][0]
    run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=0, radius=5)
    # Before marking it construction, the loose axis line makes the profile open.
    rid = run(s, command="create_revolve", sketch_id=sid, axis=axis)["feature_id"]
    assert s.document.find(rid).status is FeatureStatus.FAILED
    run(s, command="sketch_set_construction", sketch_id=sid, entity_ids=[axis])
    torus = math.pi * 25 * 2 * math.pi * 20
    assert s.document.find(rid).status is FeatureStatus.OK
    assert s.document.find(rid).signature.volume == pytest.approx(torus, rel=1e-6)


def test_revolve_rejects_profile_across_axis(fake_kernel):
    s = Session(fake_kernel)
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=-5, y1=0, x2=5, y2=10)
    rid = run(s, command="create_revolve", sketch_id=sid, axis="Y")["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.FAILED and "crosses the revolve axis" in f.message
    with pytest.raises(CommandError):
        run(s, command="create_revolve", sketch_id=sid, axis="Z")
    with pytest.raises(CommandError):
        run(s, command="create_revolve", sketch_id=sid, axis="Y", angle=0)


def test_check_revolve_input_directly():
    region = Region(PolyLoop(((0, 0), (10, 0), (10, 5), (0, 5))))
    check_revolve_input([region], (0, 0), (0, 1), 180)       # touching the axis is fine
    with pytest.raises(KernelError):
        check_revolve_input([region], (5, 0), (0, 1), 360)
    with pytest.raises(KernelError):
        check_revolve_input([region], (0, 0), (0, 0), 360)
    with pytest.raises(KernelError):
        check_revolve_input([region], (0, 0), (0, 1), 400)
    assert Region(CircleLoop(3, 4, 1)).centroid == (3, 4)


@pytest.mark.parametrize("op, expected", [("union", 12000 + 500), ("subtract", 12000 - 500),
                                          ("intersect", 500)])
def test_boolean_bodies(fake_kernel, op, expected):
    s = Session(fake_kernel)
    a = box(s)
    b = box(s, x0=5, y0=5, w=10, h=10, d=5) if op != "union" else box(s, x0=100, w=10, h=10, d=5)
    bid = run(s, command="create_boolean", operation=op, target=a, tools=[b])["feature_id"]
    assert s.document.find(bid).signature.volume == pytest.approx(expected)
    assert [f.id for f in s.document.bodies()] == [bid]
    for bad in ({"operation": "melt", "target": a, "tools": [b]},
                {"operation": "union", "target": a, "tools": []},
                {"operation": "union", "target": a, "tools": [a]}):
        with pytest.raises(CommandError):
            run(s, command="create_boolean", **bad)


def test_construction_geometry_is_ignored_by_profiles():
    sk = Sketch()
    sk.add_rectangle(0, 0, 10, 10)
    line = sk.add_line(-5, 5, 15, 5)          # would cross the rectangle
    with pytest.raises(ProfileError):
        extract_regions(sk)
    sk.set_construction([line])
    assert extract_regions(sk)[0].area == pytest.approx(100)
    assert Sketch.from_dict(sk.to_dict()).construction == {line}
    sk.set_construction([line], False)
    with pytest.raises(ProfileError):
        extract_regions(sk)
    only = Sketch()
    c = only.add_circle(0, 0, 3)
    only.set_construction([c])
    with pytest.raises(ProfileError, match="construction"):
        extract_regions(only)
    with pytest.raises(ProfileError):
        only.set_construction(["nope"])


def test_feature_history_saves_and_reloads(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    base = box(s)
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=5)
    run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)
    path = str(tmp_path / "pocket.fcad")
    s.save(path)
    again = Session.open(path, fake_kernel)
    assert again.load_warnings == [] and again.report.ok
    assert [b.id for b in again.document.bodies()] == [b.id for b in s.document.bodies()]


def test_through_all_cut_and_two_sided(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    sid = run(s, command="create_sketch", offset=5)["feature_id"]          # mid-height sketch
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=10, y1=10, x2=20, y2=20)
    cut = run(s, command="create_extrude", sketch_id=sid, distance=1, operation="cut",
              target=base, through_all=True)["feature_id"]
    f = s.document.find(cut)
    assert f.status is FeatureStatus.OK
    s2 = Session(fake_kernel)
    sk = run(s2, command="create_sketch")["feature_id"]
    run(s2, command="sketch_add_rectangle", sketch_id=sk, x1=0, y1=0, x2=10, y2=10)
    e = run(s2, command="create_extrude", sketch_id=sk, distance=5, distance2=3)["feature_id"]
    assert s2.document.find(e).signature.bbox[2::3] == pytest.approx((-3, 5))
    with pytest.raises(CommandError):
        run(s2, command="create_extrude", sketch_id=sk, distance=5, through_all=True)   # needs a target
    with pytest.raises(CommandError):
        run(s2, command="create_extrude", sketch_id=sk, distance=5, distance2=2, symmetric=True)
