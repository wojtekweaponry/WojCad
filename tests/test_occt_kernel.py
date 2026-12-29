# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Real-geometry tests against OCCT. Skipped automatically if OCP is not installed.

These cover the Milestone 1 geometry path end to end: solid creation, validity,
exact volumes, parametric recompute, native save/reopen, and STEP export with
reimport verification in both millimetres and inches.
"""
import math

import numpy as np

import pytest

from forgecad.commands.modeling import (AddCircle, AddRectangle, CreateExtrude, CreateSketch,
                                        RemoveSketchEntities, SetFeatureParams)
from forgecad.core.errors import CommandError, KernelError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.kernel.types import STANDARD_PLANES, CircleLoop, PolyLoop, Region, Shape, compare_signatures

pytest.importorskip("OCP", reason="OCCT bindings (cadquery-ocp) are not installed")

RECT = PolyLoop(((0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)))
HOLE = CircleLoop(20.0, 15.0, 5.0)
PLATE_VOLUME = (40 * 30 - math.pi * 25) * 10


def make_plate(session):
    sid = session.execute(CreateSketch(plane="XY"))["feature_id"]
    session.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=40, y2=30))
    session.execute(AddCircle(sketch_id=sid, cx=20, cy=15, radius=5))
    eid = session.execute(CreateExtrude(sketch_id=sid, distance=10))["feature_id"]
    return sid, eid


def test_box_is_valid_with_exact_measurements(occt_kernel):
    shape = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT)], 0.0, 10.0)
    assert occt_kernel.check(shape) == []
    sig = occt_kernel.signature(shape)
    assert sig.volume == pytest.approx(12000.0, rel=1e-9)
    assert sig.area == pytest.approx(2 * (40 * 30 + 40 * 10 + 30 * 10), rel=1e-9)
    assert sig.bbox == pytest.approx((0, 0, 0, 40, 30, 10), abs=1e-6)
    assert (sig.solids, sig.faces, sig.edges, sig.vertices) == (1, 6, 12, 8)


def test_plate_with_hole(occt_kernel):
    shape = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT, (HOLE,))], 0.0, 10.0)
    sig = occt_kernel.signature(shape)
    assert occt_kernel.check(shape) == []
    assert sig.volume == pytest.approx(PLATE_VOLUME, rel=1e-9)
    assert (sig.solids, sig.faces) == (1, 7)  # 4 sides, 2 caps, 1 cylindrical bore


def test_cylinder(occt_kernel):
    shape = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(CircleLoop(0, 0, 12.5))], 0.0, 40.0)
    sig = occt_kernel.signature(shape)
    assert sig.volume == pytest.approx(math.pi * 12.5**2 * 40, rel=1e-9)
    assert (sig.solids, sig.faces) == (1, 3)


@pytest.mark.parametrize("plane, start, bbox", [
    ("XY", -10.0, (0, 0, -10, 40, 30, 0)),
    ("XZ", 0.0, (0, -10, 0, 40, 0, 30)),
    ("YZ", -5.0, (-5, 0, 0, 5, 40, 30)),
])
def test_planes_and_offsets(occt_kernel, plane, start, bbox):
    shape = occt_kernel.extrude(STANDARD_PLANES[plane], [Region(RECT)], start, 10.0)
    sig = occt_kernel.signature(shape)
    assert sig.bbox == pytest.approx(bbox, abs=1e-6)
    assert sig.volume == pytest.approx(12000.0, rel=1e-9)  # positive: solid is not inside-out


def test_separate_regions_make_separate_solids(occt_kernel):
    regions = [Region(RECT), Region(CircleLoop(100, 0, 10))]
    sig = occt_kernel.signature(occt_kernel.extrude(STANDARD_PLANES["XY"], regions, 0.0, 5.0))
    assert sig.solids == 2
    assert sig.volume == pytest.approx((1200 + math.pi * 100) * 5, rel=1e-9)


def test_invalid_extrusion_input_raises(occt_kernel):
    with pytest.raises(KernelError):
        occt_kernel.extrude(STANDARD_PLANES["XY"], [], 0.0, 10.0)
    with pytest.raises(KernelError):
        occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT)], 0.0, 0.0)


def test_brep_serialization_roundtrip(occt_kernel):
    shape = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT, (HOLE,))], 0.0, 10.0)
    back = occt_kernel.deserialize(occt_kernel.serialize(shape))
    assert occt_kernel.check(back) == []
    assert compare_signatures(occt_kernel.signature(shape), occt_kernel.signature(back),
                              strict_topology=True) == ([], [])


def test_parametric_recompute_and_failure_handling(occt_kernel):
    s = Session(occt_kernel)
    sid, eid = make_plate(s)
    body = s.document.find(eid)
    assert body.status is FeatureStatus.OK and body.signature.volume == pytest.approx(PLATE_VOLUME, rel=1e-9)
    s.execute(SetFeatureParams(feature_id=eid, params={"distance": 25}))
    assert s.document.find(eid).signature.volume == pytest.approx(PLATE_VOLUME * 2.5, rel=1e-9)
    s.execute(AddCircle(sketch_id=sid, cx=5, cy=5, radius=2))  # upstream edit
    assert s.document.find(eid).signature.volume == pytest.approx((1200 - math.pi * 29) * 25, rel=1e-9)
    line = next(iter(s.document.find(sid).sketch.lines))
    s.execute(RemoveSketchEntities(sketch_id=sid, entity_ids=[line]))
    failed = s.document.find(eid)
    assert failed.status is FeatureStatus.FAILED and failed.result is not None and failed.result_is_stale
    s.undo()
    assert s.document.find(eid).status is FeatureStatus.OK


def test_native_save_and_reopen(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    _, eid = make_plate(s)
    path = str(tmp_path / "plate.fcad")
    s.save(path)
    reopened = Session.open(path, occt_kernel)
    assert reopened.load_warnings == [] and reopened.report.ok
    assert compare_signatures(s.document.find(eid).signature, reopened.document.find(eid).signature,
                              strict_topology=True) == ([], [])
    assert reopened.document.to_dict() == s.document.to_dict()


@pytest.mark.parametrize("unit", ["mm", "inch"])
def test_step_export_reimport_is_verified(occt_kernel, tmp_path, unit):
    s = Session(occt_kernel)
    _, eid = make_plate(s)
    path = str(tmp_path / f"plate_{unit}.step")
    report = s.export_step(path, unit)
    assert report.problems == [] and report.ok, report.summary()
    assert not any("length unit" in w for w in report.warnings), "unit declaration was not detected"
    assert report.reimported.solids == 1
    assert report.reimported.volume == pytest.approx(PLATE_VOLUME, rel=1e-6)  # always compared in mm
    assert report.reimported.bbox == pytest.approx((0, 0, 0, 40, 30, 10), abs=1e-4)

    other = Session(occt_kernel)
    iid = other.execute_dict({"command": "import_step", "path": path})["feature_id"]
    imported = other.document.find(iid)
    assert imported.status is FeatureStatus.OK
    assert compare_signatures(s.document.find(eid).signature, imported.signature)[0] == []
    saved = str(tmp_path / "imported.fcad")
    other.save(saved)
    assert Session.open(saved, occt_kernel).load_warnings == []


def test_importing_garbage_is_rejected(occt_kernel, tmp_path):
    bad = tmp_path / "bad.step"
    bad.write_text("this is not a STEP file", encoding="ascii")
    s = Session(occt_kernel)
    with pytest.raises(CommandError):
        s.execute_dict({"command": "import_step", "path": str(bad)})
    assert s.document.features == []


@pytest.mark.parametrize("quality", ["fine", "coarse"])
def test_stl_export_is_watertight_and_close_to_the_model(occt_kernel, tmp_path, quality):
    s = Session(occt_kernel)
    make_plate(s)
    report = s.export(str(tmp_path / f"plate_{quality}.stl"), quality=quality)
    assert report.ok, report.summary()


@pytest.mark.parametrize("unit", ["mm", "inch"])
def test_iges_export_and_import(occt_kernel, tmp_path, unit):
    s = Session(occt_kernel)
    _, eid = make_plate(s)
    path = str(tmp_path / f"plate_{unit}.igs")
    report = s.export(path, unit=unit)
    assert report.ok, report.summary()
    other = Session(occt_kernel)
    iid = other.execute_dict({"command": "import_file", "path": path})["feature_id"]
    imported = other.document.find(iid)
    assert imported.status is FeatureStatus.OK
    assert imported.signature.area == pytest.approx(s.document.find(eid).signature.area, rel=1e-5)


def test_batch_export_with_real_kernel(occt_kernel, tmp_path):
    from forgecad.exchange.batch import batch_export, find_documents, summarize
    for i, d in enumerate((5.0, 12.5)):
        s = Session(occt_kernel)
        _, eid = make_plate(s)
        s.execute(SetFeatureParams(feature_id=eid, params={"distance": d}))
        s.save(str(tmp_path / f"p{i}.fcad"))
    results = batch_export(find_documents(str(tmp_path)), str(tmp_path / "out"), occt_kernel, "step")
    assert len(results) == 2 and all(r.ok for r in results), summarize(results)


def test_diagnose_and_heal_a_valid_solid(occt_kernel):
    shape = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT, (HOLE,))], 0.0, 10.0)
    diag = occt_kernel.diagnose(shape)
    assert diag.is_clean_solid and diag.faces == 7 and diag.max_tolerance < 1e-3
    healed = occt_kernel.heal(shape, 0.01)
    assert occt_kernel.check(healed) == []
    assert occt_kernel.signature(healed).volume == pytest.approx(PLATE_VOLUME, rel=1e-9)


def test_loose_faces_are_sewn_back_into_a_solid(occt_kernel):
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound
    from forgecad.kernel.types import Shape

    box = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT)], 0.0, 10.0)
    builder, loose = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(loose)
    explorer = TopExp_Explorer(box.native, TopAbs_FACE)
    while explorer.More():                      # strip the solid down to six separate faces
        builder.Add(loose, explorer.Current())
        explorer.Next()
    faces = Shape(loose)
    before = occt_kernel.diagnose(faces)
    assert before.solids == 0 and before.free_faces == 6
    healed = occt_kernel.heal(faces, 0.01)
    after = occt_kernel.diagnose(healed)
    assert after.is_clean_solid, after.describe()
    assert occt_kernel.signature(healed).volume == pytest.approx(12000.0, rel=1e-6)


def test_slot_with_arcs_extrudes_exactly(occt_kernel):
    from forgecad.sketch.profiles import extract_regions
    from forgecad.sketch.sketch import Sketch
    sk = Sketch()
    sk.add_rectangle(-10, -20, 60, 20)
    sk.add_line(0, -5, 40, -5)
    sk.add_arc(40, 0, 40, -5, 40, 5)
    sk.add_line(40, 5, 0, 5)
    sk.add_arc(0, 0, 0, 5, 0, -5)
    sk.add_polygon(100, 0, 110, 0, 6)
    shape = occt_kernel.extrude(STANDARD_PLANES["XZ"], extract_regions(sk), 0.0, 8.0)
    sig = occt_kernel.signature(shape)
    assert occt_kernel.check(shape) == []
    expected = (70 * 40 - (400 + math.pi * 25) + 3 * math.sqrt(3) / 2 * 100) * 8
    assert sig.volume == pytest.approx(expected, rel=1e-9) and sig.solids == 2
    wire = occt_kernel.wireframe(STANDARD_PLANES["XY"], sk.segments(), sk.circle_tuples(), sk.arc_tuples())
    assert occt_kernel.signature(wire).edges == len(sk.lines) + len(sk.arcs)


# --- cut, revolve, Booleans on the real kernel --------------------------------
def _run(s, **kw):
    return s.execute_dict(kw)


def _box(s, x0=0.0, y0=0.0, w=40.0, h=30.0, d=10.0, plane="XY"):
    sid = _run(s, command="create_sketch", plane=plane)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=x0, y1=y0, x2=x0 + w, y2=y0 + h)
    return _run(s, command="create_extrude", sketch_id=sid, distance=d)["feature_id"]


def test_pocket_through_hole_matches_plate_with_hole(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=5)
    cut = _run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)["feature_id"]
    f = s.document.find(cut)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(PLATE_VOLUME, rel=1e-9)
    assert (f.signature.solids, f.signature.faces) == (1, 7)
    assert s.export(str(tmp_path / "pocket.step")).ok


def test_blind_pocket_and_boss(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=10, y1=10, x2=20, y2=20)
    # The sketch plane is z=0, the plate's bottom face: this pocket goes 4 mm up from the bottom.
    pocket = _run(s, command="create_extrude", sketch_id=sid, distance=4, operation="cut", target=base)["feature_id"]
    assert s.document.find(pocket).signature.volume == pytest.approx(12000 - 400, rel=1e-9)
    sid3 = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid3, cx=35, cy=25, radius=3)
    boss = _run(s, command="create_extrude", sketch_id=sid3, distance=15, operation="add", target=pocket)["feature_id"]
    f = s.document.find(boss)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - 400 + math.pi * 9 * 5, rel=1e-9)  # 5 mm above the top
    assert f.signature.solids == 1


def test_revolve_washer_and_partial(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XZ")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=5, y1=0, x2=15, y2=20)
    rid = _run(s, command="create_revolve", sketch_id=sid, axis="Y", angle=360)["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(math.pi * (225 - 25) * 20, rel=1e-9)
    assert f.signature.bbox == pytest.approx((-15, -15, 0, 15, 15, 20), abs=1e-6)
    _run(s, command="set_feature_params", feature_id=rid, params={"angle": 120})
    assert s.document.find(rid).signature.volume == pytest.approx(math.pi * 200 * 20 / 3, rel=1e-9)


def test_revolve_profile_with_arc_and_construction_axis(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch")["feature_id"]
    axis = _run(s, command="sketch_add_line", sketch_id=sid, x1=0, y1=-50, x2=0, y2=50,
                auto_constrain=False)["entity_ids"][0]
    _run(s, command="sketch_set_construction", sketch_id=sid, entity_ids=[axis])
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=0, radius=5)
    rid = _run(s, command="create_revolve", sketch_id=sid, axis=axis)["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(math.pi * 25 * 2 * math.pi * 20, rel=1e-6)   # torus


def test_revolved_cut(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s, x0=-20, y0=-20, w=40, h=40, d=10)
    sid = _run(s, command="create_sketch", plane="XZ")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=6, x2=5, y2=10)    # groove at top centre
    cut = _run(s, command="create_revolve", sketch_id=sid, axis="Y", operation="cut", target=base)["feature_id"]
    f = s.document.find(cut)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(16000 - math.pi * 25 * 4, rel=1e-9)


@pytest.mark.parametrize("op, expected", [("union", 12000 + 1000 - 500), ("subtract", 12000 - 500),
                                          ("intersect", 500)])
def test_real_booleans_with_overlap(occt_kernel, op, expected):
    s = Session(occt_kernel)
    a = _box(s)                                       # 40 x 30 x 10
    b = _box(s, x0=35, y0=5, w=10, h=10, d=10)        # overlaps a by 5 x 10 x 10 = 500 mm^3
    bid = _run(s, command="create_boolean", operation=op, target=a, tools=[b])["feature_id"]
    f = s.document.find(bid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(expected, rel=1e-9)
    assert f.signature.solids == 1


def test_disjoint_intersect_is_reported_not_returned(occt_kernel):
    s = Session(occt_kernel)
    a = _box(s)
    b = _box(s, x0=100)
    bid = _run(s, command="create_boolean", operation="intersect", target=a, tools=[b])["feature_id"]
    f = s.document.find(bid)
    assert f.status is FeatureStatus.FAILED and "no material" in f.message


# --- fillet, chamfer, patterns on the real kernel ----------------------------
def test_fillet_vertical_edges_exact_volume(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    fid = _run(s, command="create_fillet", target=base, size=2.0,
               edges={"select": "parallel", "axis": "Z"})["feature_id"]
    f = s.document.find(fid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.edge_count == 4
    assert f.signature.volume == pytest.approx(12000 - 4 * (4 - math.pi) * 10, rel=1e-6)
    assert f.signature.faces == 10


def test_chamfer_top_edges_and_oversize_fillet(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    cid = _run(s, command="create_fillet", target=base, size=1.0, chamfer=True,
               edges={"select": "at", "axis": "Z", "value": 10})["feature_id"]
    f = s.document.find(cid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.edge_count == 4 and f.signature.faces == 10
    assert 12000 - 0.5 * 140 < f.signature.volume < 12000
    _run(s, command="set_feature_params", feature_id=cid, params={"size": 20.0})
    assert s.document.find(cid).status is FeatureStatus.FAILED     # reported, never a wrong solid


def test_fillet_hole_rim(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=5)
    cut = _run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)["feature_id"]
    fid = _run(s, command="create_fillet", target=cut, size=1.0,
               edges={"select": "circular", "within": [0, 0, 9.9, 40, 30, 10.1]})["feature_id"]
    f = s.document.find(fid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.edge_count >= 1 and f.signature.volume < PLATE_VOLUME


@pytest.mark.parametrize("kind, options, volume, solids", [
    ("linear", {"dx": 20, "dy": 0, "dz": 0, "count": 3}, 3000, 3),     # separate copies
    ("linear", {"dx": 5, "dy": 0, "dz": 0, "count": 3}, 2000, 1),      # overlapping copies merge
    ("mirror", {"plane": "YZ"}, 2000, 2),
    ("circular", {"axis": "Z", "count": 4, "angle": 360}, 4000, 4),
])
def test_patterns_real(occt_kernel, kind, options, volume, solids):
    s = Session(occt_kernel)
    base = _box(s, x0=5 if kind == "mirror" else (10 if kind == "circular" else 0),
                y0=-5 if kind == "circular" else 0, w=10, h=10, d=10)
    pid = _run(s, command="create_pattern", target=base, kind=kind, options=options)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(volume, rel=1e-9)
    assert f.signature.solids == solids


# --- holes on the real kernel --------------------------------------------------
def _plate_marks(s, marks=((10, 10), (30, 20))):
    base = _box(s)
    top = _run(s, command="create_sketch", plane="XY", offset=10)["feature_id"]
    for x, y in marks:
        _run(s, command="sketch_add_circle", sketch_id=top, cx=x, cy=y, radius=1)
    return base, top


def test_through_all_m6_clearance_holes(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    base, top = _plate_marks(s)
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]   # depth 0
    f = s.document.find(hid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - 2 * math.pi * 3.3 ** 2 * 10, rel=1e-7)
    assert s.export(str(tmp_path / "holes.step")).ok


def test_counterbored_and_countersunk_holes(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind="counterbore", size="M6")["feature_id"]
    f = s.document.find(hid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - math.pi * (5.5 ** 2 * 6.4 + 3.3 ** 2 * 3.6), rel=1e-7)
    s.undo()
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind="countersink", size="M6",
               depth=10)["feature_id"]
    f = s.document.find(hid)
    assert f.status is FeatureStatus.OK, f.message
    sink = 6.72 - 3.3
    cone = math.pi * sink / 3 * (6.72 ** 2 + 6.72 * 3.3 + 3.3 ** 2)
    assert f.signature.volume == pytest.approx(12000 - cone - math.pi * 3.3 ** 2 * (10 - sink), rel=1e-6)


def test_stl_import_roundtrip_gives_a_solid(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    _box(s)
    path = str(tmp_path / "box.stl")
    assert s.export(path).ok
    other = Session(occt_kernel)
    result = other.execute_dict({"command": "import_file", "path": path})
    f = other.document.find(result["feature_id"])
    assert f.status is FeatureStatus.OK
    assert f.signature.solids == 1
    assert f.signature.volume == pytest.approx(12000, rel=1e-6)
    assert f.signature.faces == 6          # coplanar triangles merged back into planar faces


# --- direct editing on the real kernel -----------------------------------------
def test_push_pull_top_face_up_and_down(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    pid = _run(s, command="create_push_pull", target=base,
               faces={"select": "plane", "normal": "Z", "value": 10}, distance=5)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.face_count == 1 and f.signature.volume == pytest.approx(18000, rel=1e-9)
    assert f.signature.faces == 6 and f.signature.bbox[5] == pytest.approx(15, abs=1e-6)
    _run(s, command="set_feature_params", feature_id=pid, params={"distance": -4})
    f = s.document.find(pid)
    assert f.signature.volume == pytest.approx(7200, rel=1e-9) and f.signature.bbox[5] == pytest.approx(6, abs=1e-6)


def test_push_pull_side_face_with_hole_in_top(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=5)
    cut = _run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)["feature_id"]
    pid = _run(s, command="create_push_pull", target=cut,
               faces={"select": "plane", "normal": "X", "value": 40}, distance=10)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(PLATE_VOLUME + 30 * 10 * 10, rel=1e-9)


def test_remove_every_hole_of_one_size(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch")["feature_id"]
    for x in (10, 30):
        _run(s, command="sketch_add_circle", sketch_id=sid, cx=x, cy=15, radius=3)
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=20, cy=15, radius=2)
    cut = _run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)["feature_id"]
    rid = _run(s, command="create_remove_faces", target=cut, faces={"select": "cylinder", "radius": 3})["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.face_count == 2                                  # both R3 holes, the R2 hole stays
    assert f.signature.volume == pytest.approx(12000 - math.pi * 4 * 10, rel=1e-7)


# --- shell, loft, picking -> rules on the real kernel ---------------------------
def test_shell_open_top_exact(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sh = _run(s, command="create_shell", target=base, thickness=2.0,
              faces={"select": "plane", "normal": "Z", "value": 10})["feature_id"]
    f = s.document.find(sh)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - 36 * 26 * 8, rel=1e-7)


def test_loft_square_frustum_exact(occt_kernel):
    s = Session(occt_kernel)
    a = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=a, x1=-10, y1=-10, x2=10, y2=10)
    b = _run(s, command="create_sketch", offset=10)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=b, x1=-5, y1=-5, x2=5, y2=5)
    lid = _run(s, command="create_loft", sketches=[a, b], ruled=True)["feature_id"]
    f = s.document.find(lid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(10 / 3 * (400 + 100 + 200), rel=1e-7)
    assert f.signature.solids == 1


def test_loft_circle_to_square(occt_kernel):
    s = Session(occt_kernel)
    a = _run(s, command="create_sketch")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=a, cx=0, cy=0, radius=10)
    b = _run(s, command="create_sketch", offset=20)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=b, x1=-6, y1=-6, x2=6, y2=6)
    lid = _run(s, command="create_loft", sketches=[a, b])["feature_id"]
    f = s.document.find(lid)
    assert f.status is FeatureStatus.OK, f.message
    assert 144 * 20 < f.signature.volume < math.pi * 100 * 20


def test_picked_face_and_edge_become_exact_rules(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch")["feature_id"]
    for x in (10, 30):
        _run(s, command="sketch_add_circle", sketch_id=sid, cx=x, cy=15, radius=3)
    cut = _run(s, command="create_extrude", sketch_id=sid, distance=10, operation="cut", target=base)["feature_id"]
    body = s.document.find(cut).result
    faces = occt_kernel.subshapes(body, "face")
    edges = occt_kernel.subshapes(body, "edge")
    kinds = {}
    for face in faces:
        try:
            kind, rule = occt_kernel.selector_for(face)
        except KernelError:
            continue
        kinds.setdefault(rule["select"], []).append(rule)
    # Every picked face maps to a rule that selects exactly one face.
    for rules in kinds.values():
        for rule in rules:
            assert len(occt_kernel._select_faces(body, rule)) == 1
    top = next(r for r in kinds["plane"] if r.get("normal") == "Z" and abs(r.get("value", 0) - 10) < 1e-6)
    pp = _run(s, command="create_push_pull", target=cut, faces=top, distance=3)["feature_id"]
    assert s.document.find(pp).signature.volume == pytest.approx(
        12000 - 2 * math.pi * 9 * 10 + (1200 - 2 * math.pi * 9) * 3, rel=1e-7)
    hole = kinds["cylinder"][0]
    widened = {k: v for k, v in hole.items() if k != "within"}       # "same radius" related rule
    assert len(occt_kernel._select_faces(body, widened)) == 2
    kind, edge_rule = occt_kernel.selector_for(next(e for e in edges))
    assert kind == "edge"
    shape, count = occt_kernel.fillet(body, edge_rule, 0.5)
    assert count >= 1 and occt_kernel.check(shape) == []


def test_through_all_cut_from_mid_plane(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sid = _run(s, command="create_sketch", offset=5)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=10, y1=10, x2=20, y2=20)
    cut = _run(s, command="create_extrude", sketch_id=sid, distance=1, operation="cut",
               target=base, through_all=True)["feature_id"]
    f = s.document.find(cut)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - 100 * 10, rel=1e-9)


def test_measure_faces_edges_distance(occt_kernel):
    shape = occt_kernel.extrude(STANDARD_PLANES["XY"], [Region(RECT, (HOLE,))], 0.0, 10.0)
    faces = occt_kernel.subshapes(shape, "face")
    planes = []
    for f in faces:
        m = occt_kernel.measure([f])
        if "radius_1" in m:
            assert m["radius_1"] == pytest.approx(5.0)
        else:
            planes.append((f, m))
    tops = [f for f, m in planes if abs(m["area_1"] - (1200 - math.pi * 25)) < 1e-6]
    assert len(tops) == 2                                  # top and bottom faces
    both = occt_kernel.measure(tops)
    assert both["distance"] == pytest.approx(10.0) and both["angle_deg"] == pytest.approx(0.0, abs=1e-9)
    edge = occt_kernel.subshapes(shape, "edge")[0]
    assert occt_kernel.measure([edge])["length_1"] > 0


def test_draft_side_walls_exact(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    walls = {"any": [{"select": "plane", "normal": "X"}, {"select": "plane", "normal": "Y"}]}
    did = _run(s, command="create_draft", target=base, faces=walls, angle=5.0, pull="Z", neutral=0.0)["feature_id"]
    f = s.document.find(did)
    assert f.status is FeatureStatus.OK, f.message
    assert f.face_count == 4
    d = 10 * math.tan(math.radians(5))
    expected = 10 / 6 * (1200 + (40 - 2 * d) * (30 - 2 * d) + 4 * (40 - d) * (30 - d))
    assert f.signature.volume == pytest.approx(expected, rel=1e-6)


def test_named_step_export_two_bodies(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    _box(s)
    other = _run(s, command="create_sketch", offset=50)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=other, cx=0, cy=0, radius=5)
    _run(s, command="create_extrude", sketch_id=other, distance=5)
    path = str(tmp_path / "named.step")
    report = s.export(path)
    assert report.ok, report.summary()
    assert not any("names not found" in w for w in report.warnings), report.warnings
    assert report.reimported.solids == 2
    assert report.reimported.volume == pytest.approx(12000 + math.pi * 25 * 5, rel=1e-6)


def test_sweep_pipe_along_bent_path_exact(occt_kernel):
    s = Session(occt_kernel)
    prof = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=prof, cx=0, cy=0, radius=3)
    path = _run(s, command="create_sketch", plane="XZ")["feature_id"]
    _run(s, command="sketch_add_line", sketch_id=path, x1=0, y1=0, x2=0, y2=50, auto_constrain=False)
    _run(s, command="sketch_add_line", sketch_id=path, x1=0, y1=50, x2=30, y2=50, auto_constrain=False)
    corner = s.document.find(path).sketch.find_point(0, 50)
    _run(s, command="sketch_fillet_corner", sketch_id=path, point_id=corner, radius=10)
    sw = _run(s, command="create_sweep", profile=prof, path=path)["feature_id"]
    f = s.document.find(sw)
    assert f.status is FeatureStatus.OK, f.message
    length = 40 + 20 + math.pi / 2 * 10
    assert f.signature.volume == pytest.approx(math.pi * 9 * length, rel=1e-4)


# --- DXF of sections and faces on the real kernel -------------------------------
def test_section_and_face_dxf(occt_kernel, tmp_path):
    pytest.importorskip("ezdxf")
    from forgecad.exchange.dxf import read_dxf
    s = Session(occt_kernel)
    _, eid = make_plate(s)                                   # 40 x 30 x 10 with an R5 hole
    report = s.export_section_dxf(str(tmp_path / "mid.dxf"), "XY", 5.0)
    kinds = sorted(e[0] for e in read_dxf(str(tmp_path / "mid.dxf"))["entities"])
    assert kinds.count("line") == 4 and ("circle" in kinds or kinds.count("arc") >= 1)
    assert report["length"] == pytest.approx(140 + 2 * math.pi * 5, rel=1e-6)
    body = s.document.find(eid).result
    top = next(f for f in occt_kernel.subshapes(body, "face")
               if occt_kernel.selector_for(f)[1].get("value") == pytest.approx(10.0)
               and occt_kernel.selector_for(f)[1].get("normal") == "Z")
    face_report = s.export_face_dxf(top, str(tmp_path / "top.dxf"))
    assert face_report["length"] == pytest.approx(140 + 2 * math.pi * 5, rel=1e-6)


def test_move_body_on_occt(occt_kernel):
    s = Session(occt_kernel)
    _, eid = make_plate(s)
    mid = s.execute_dict({"command": "create_move_body", "target": eid, "dx": 100, "dy": 0, "dz": 5,
                          "axis": "X", "angle": 90})["feature_id"]
    f = s.document.find(mid)
    assert f.status.name == "OK"
    sig = occt_kernel.signature(f.result)
    assert sig.volume == pytest.approx(40 * 30 * 10 - math.pi * 25 * 10, rel=1e-9)
    # Rotating 90 deg about X maps (x, y, z) to (x, -z, y); then +100 in X and +5 in Z.
    assert sig.bbox == pytest.approx((100, -10, 5, 140, 0, 35), abs=1e-6)


def test_drawing_views_on_occt(occt_kernel, tmp_path):
    pytest.importorskip("ezdxf")
    from forgecad.exchange.drawing import clean
    from forgecad.exchange.dxf import _length
    s = Session(occt_kernel)
    _, eid = make_plate(s)                         # 40 x 30 x 10, R5 hole through Z at (20, 15)
    body = [s.document.find(eid).result]
    vis, hid = clean(*occt_kernel.projected_view(body, "top"))
    assert sum(_length(e) for e in vis) == pytest.approx(140 + 2 * math.pi * 5, rel=1e-6)
    vis, hid = clean(*occt_kernel.projected_view(body, "front"))
    assert sum(_length(e) for e in vis) == pytest.approx(100, rel=1e-6)
    xs = sorted({round(p[0], 6) for e in hid if e[0] == "line" for p in (e[1], e[2])})
    assert 15.0 in xs and 25.0 in xs                 # the hole's hidden outline
    vis, _ = occt_kernel.projected_view(body, "iso")
    assert vis
    report = s.export_drawing(str(tmp_path / "plate.dxf"))
    assert report["views"] == ["front", "top", "right", "iso"] and report["hidden"] >= 2
    assert (tmp_path / "plate.svg").stat().st_size > 1000


def test_3mf_on_occt(occt_kernel, tmp_path):
    from forgecad.exchange.threemf import read_3mf
    from forgecad.exchange.stl import mesh_stats
    s = Session(occt_kernel)
    make_plate(s)
    report = s.export(str(tmp_path / "plate.3mf"), quality="standard")
    assert report.ok, report.summary()
    ((name, tris),) = read_3mf(str(tmp_path / "plate.3mf"))
    stats = mesh_stats(tris)
    exact = 40 * 30 * 10 - math.pi * 25 * 10
    assert stats.open_edges == 0 and stats.volume == pytest.approx(exact, rel=2e-3)


def test_face_gcode_on_occt(occt_kernel, tmp_path):
    from forgecad.cam.profile import CutSettings
    s = Session(occt_kernel)
    _, eid = make_plate(s)
    body = s.document.find(eid).result
    top = next(f for f in occt_kernel.subshapes(body, "face")
               if occt_kernel.selector_for(f)[1].get("value") == pytest.approx(10.0)
               and occt_kernel.selector_for(f)[1].get("normal") == "Z")
    report = s.export_gcode("face", str(tmp_path / "top.nc"), CutSettings(lead_in=0), face=top)
    assert report["pierces"] == 2
    assert report["cut_length"] == pytest.approx(140 + 2 * math.pi * 5, rel=1e-6)


# --- push/pull up to a face (ported from Pliable) --------------------------------
def _stepped(s):
    """40 x 30 x 10 base with a 10 x 30 boss up to Z 25 at the left end."""
    sid = s.execute(CreateSketch(plane="XY"))["feature_id"]
    s.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=40, y2=30))
    base = s.execute(CreateExtrude(sketch_id=sid, distance=10))["feature_id"]
    sid2 = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    s.execute(AddRectangle(sketch_id=sid2, x1=0, y1=0, x2=10, y2=30))
    return s.execute_dict({"command": "create_extrude", "sketch_id": sid2, "distance": 15,
                           "operation": "add", "target": base})["feature_id"]


def test_pushpull_up_to_flat_faces_on_occt(occt_kernel):
    s = Session(occt_kernel)
    body = _stepped(s)
    assert occt_kernel.signature(s.document.find(body).result).volume == pytest.approx(12000 + 4500, rel=1e-9)
    up = s.execute_dict({"command": "create_push_pull", "target": body, "distance": 0,
                         "faces": {"select": "plane", "normal": "Z", "value": 10.0},
                         "up_to": {"select": "plane", "normal": "Z", "value": 25.0}})["feature_id"]
    f = s.document.find(up)
    assert f.status.name == "OK", f.message
    sig = occt_kernel.signature(f.result)
    assert sig.volume == pytest.approx(40 * 30 * 25, rel=1e-9) and sig.bbox[5] == pytest.approx(25)
    s.undo()
    down = s.execute_dict({"command": "create_push_pull", "target": body, "distance": 0,
                           "faces": {"select": "plane", "normal": "Z", "value": 25.0},
                           "up_to": {"select": "plane", "normal": "Z", "value": 10.0}})["feature_id"]
    f = s.document.find(down)
    assert f.status.name == "OK", f.message
    assert occt_kernel.signature(f.result).volume == pytest.approx(12000, rel=1e-9)


def test_pushpull_up_to_curved_face_on_occt(occt_kernel):
    """A post's side face pulled across a gap until it meets a curved wall (exact area by integration)."""
    s = Session(occt_kernel)
    sid = s.execute(CreateSketch(plane="XZ"))["feature_id"]
    pts = [(0, 0), (60, 0), (60, 30), (40, 30)]
    for a, b in zip(pts, pts[1:]):
        s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1]})
    s.execute_dict({"command": "sketch_add_arc", "sketch_id": sid, "cx": 47.5, "cy": 20,
                    "sx": 40, "sy": 30, "ex": 40, "ey": 10})
    pts = [(40, 10), (10, 10), (10, 30), (0, 30), (0, 0)]
    for a, b in zip(pts, pts[1:]):
        s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1]})
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 20})["feature_id"]
    before = occt_kernel.signature(s.document.find(eid).result).volume
    pid = s.execute_dict({"command": "create_push_pull", "target": eid, "distance": 0,
                          "faces": {"select": "plane", "normal": "X", "value": 10.0},
                          "up_to": {"select": "cylinder"}})["feature_id"]
    f = s.document.find(pid)
    assert f.status.name == "OK", f.message
    r = 12.5
    area = 20 * 37.5 - (10 * math.sqrt(r * r - 100) + r * r * math.asin(10 / r))
    assert occt_kernel.signature(f.result).volume == pytest.approx(before + 20 * area, rel=1e-6)


# --- push/pull of curved faces (ported from Pliable) ------------------------------
@pytest.mark.parametrize("distance, radius", [(1.0, 4.0), (-1.5, 6.5)])
def test_pushpull_hole_wall_on_occt(occt_kernel, distance, radius):
    s = Session(occt_kernel)
    _, eid = make_plate(s)                       # R5 through hole, 10 mm deep
    pid = s.execute_dict({"command": "create_push_pull", "target": eid, "distance": distance,
                          "faces": {"select": "cylinder"}})["feature_id"]
    f = s.document.find(pid)
    assert f.status.name == "OK", f.message
    assert occt_kernel.signature(f.result).volume == pytest.approx(12000 - math.pi * radius ** 2 * 10, rel=1e-6)


def test_pushpull_round_boss_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = s.execute(CreateSketch(plane="XY"))["feature_id"]
    s.execute(AddCircle(sketch_id=sid, cx=0, cy=0, radius=10))
    eid = s.execute(CreateExtrude(sketch_id=sid, distance=10))["feature_id"]
    pid = s.execute_dict({"command": "create_push_pull", "target": eid, "distance": 2.0,
                          "faces": {"select": "cylinder"}})["feature_id"]
    f = s.document.find(pid)
    assert f.status.name == "OK", f.message
    assert occt_kernel.signature(f.result).volume == pytest.approx(math.pi * 144 * 10, rel=1e-6)


# --- holes and bosses found without history (ported from Pliable) -----------------
def test_find_and_remove_counterbored_hole_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind="counterbore", size="M6")["feature_id"]
    body = s.document.find(hid).result
    for face in ({"select": "cylinder", "radius": 5.5}, {"select": "cylinder", "radius": 3.3},
                 {"select": "plane", "normal": "Z", "value": 3.6}):
        found = s.find_feature(hid, face)
        assert found["kind"] == "hole" and found["count"] == 3
        info = found["info"]
        assert info["kind"] == "counterbore" and info["through"]
        assert info["diameter"] == pytest.approx(6.6) and info["depth"] == pytest.approx(10.0)
        assert info["stages"][0]["diameter"] == pytest.approx(11.0)
        assert info["stages"][0]["depth"] == pytest.approx(6.4)
    assert found["summary"] == "Hole: Ø6.6 mm through (10 mm), Ø11 x 6.4 mm counterbore (3 faces)."
    with pytest.raises(KernelError):
        occt_kernel.find_feature(body, {"select": "plane", "normal": "Z", "value": 10.0})    # the plate's top
    rid = _run(s, command="create_remove_faces", target=hid, faces=found["faces"])["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000, rel=1e-9)


def test_find_blind_and_countersunk_holes_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind="countersink", size="M6",
               depth=8)["feature_id"]
    found = s.find_feature(hid, {"select": "cylinder"})
    info = found["info"]
    assert info["kind"] == "countersink" and not info["through"]
    assert info["diameter"] == pytest.approx(6.6) and info["stages"][0]["angle"] == pytest.approx(90.0)
    assert "countersink" in found["summary"]


def test_find_and_remove_round_boss_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sk = _run(s, command="create_sketch", plane="XY", offset=10)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sk, cx=20, cy=15, radius=6)
    boss = _run(s, command="create_extrude", sketch_id=sk, distance=8, operation="add", target=base)["feature_id"]
    found = s.find_feature(boss, {"select": "plane", "normal": "Z", "value": 18.0})     # from its top
    assert found["kind"] == "boss" and found["count"] == 2
    assert found["info"]["diameter"] == pytest.approx(12.0)
    assert found["summary"] == "Round boss: Ø12 mm (2 faces)."
    rid = _run(s, command="create_remove_faces", target=boss, faces=found["faces"])["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000, rel=1e-9)


def test_up_to_face_refuses_curved_faces_on_occt(occt_kernel):
    s = Session(occt_kernel)
    _, eid = make_plate(s)
    pid = s.execute_dict({"command": "create_push_pull", "target": eid, "distance": 0,
                          "faces": {"select": "cylinder"},
                          "up_to": {"select": "plane", "normal": "Z", "value": 10.0}})["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.FAILED and "flat faces only" in f.message


# --- sheet-metal flat patterns -----------------------------------------------------
def _profile_body(s, lines, arcs, width=30.0):
    sid = s.execute_dict({"command": "create_sketch", "plane": "XZ"})["feature_id"]
    for a, b in lines:
        s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1]})
    for c, st, en in arcs:
        s.execute_dict({"command": "sketch_add_arc", "sketch_id": sid, "cx": c[0], "cy": c[1],
                        "sx": st[0], "sy": st[1], "ex": en[0], "ey": en[1]})
    return s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": width})["feature_id"]


def _l_bracket(s, hole=True):
    """2 mm sheet, inner bend radius 3: base flange to x = 50, upright to z = 40, 30 wide."""
    body = _profile_body(s, [((5, 0), (50, 0)), ((50, 0), (50, 2)), ((50, 2), (5, 2)),
                             ((2, 5), (2, 40)), ((2, 40), (0, 40)), ((0, 40), (0, 5))],
                         [((5, 5), (2, 5), (5, 2)), ((5, 5), (0, 5), (5, 0))])
    if hole:
        bbox = occt_signature_bbox(s, body)
        h = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 2})["feature_id"]
        s.execute_dict({"command": "sketch_add_circle", "sketch_id": h, "cx": 30, "cy": (bbox[1] + bbox[4]) / 2,
                        "radius": 4})
        body = s.execute_dict({"command": "create_extrude", "sketch_id": h, "distance": 5, "operation": "cut",
                               "target": body, "through_all": True})["feature_id"]
    return body


def occt_signature_bbox(s, fid):
    return s.kernel.signature(s.document.find(fid).result).bbox


@pytest.mark.parametrize("k", [0.33, 0.5])
def test_flat_pattern_of_l_bracket_on_occt(occt_kernel, tmp_path, k):
    import ezdxf
    from forgecad.cam.profile import region_area
    s = Session(occt_kernel)
    body = _l_bracket(s)
    inner = {"select": "plane", "normal": "Z", "value": 2.0}
    p = occt_kernel.flat_pattern(s.document.find(body).result, inner, k)
    length = 45 + 35 + math.pi / 2 * (3 + 2 * k)
    assert p["thickness"] == pytest.approx(2.0)
    assert p["area"] == pytest.approx(30 * length - math.pi * 16, rel=1e-9)
    assert region_area(p["outline"])[0] == pytest.approx(p["area"], rel=1e-9)
    (bend,) = p["bends"]
    assert bend["direction"] == "UP" and bend["angle"] == pytest.approx(90) and bend["inner_radius"] == pytest.approx(3)
    assert bend["allowance"] == pytest.approx(math.pi / 2 * (3 + 2 * k))
    # Seen from the other side the same blank, with the bend going DOWN.
    outer = occt_kernel.flat_pattern(s.document.find(body).result, {"select": "plane", "normal": "Z", "value": 0.0}, k)
    assert outer["area"] == pytest.approx(p["area"], rel=1e-9) and outer["bends"][0]["direction"] == "DOWN"
    report = s.export_flat_pattern(body, inner, str(tmp_path / "flat.dxf"), k)
    assert report["size"] == pytest.approx((length, 30.0))
    doc = ezdxf.readfile(str(tmp_path / "flat.dxf"))
    assert {e.dxf.layer for e in doc.modelspace()} == {"OUTLINE", "BEND", "BEND_NOTES"}
    assert sum(1 for e in doc.modelspace() if e.dxftype() == "CIRCLE") == 1


def test_flat_pattern_of_z_bend_on_occt(occt_kernel):
    s = Session(occt_kernel)
    body = _profile_body(s, [((5, 0), (50, 0)), ((50, 0), (50, 2)), ((50, 2), (5, 2)), ((2, 5), (2, 35)),
                             ((-3, 40), (-40, 40)), ((-40, 40), (-40, 38)), ((-40, 38), (-3, 38)),
                             ((0, 35), (0, 5))],
                         [((5, 5), (2, 5), (5, 2)), ((-3, 35), (2, 35), (-3, 40)),
                          ((-3, 35), (0, 35), (-3, 38)), ((5, 5), (0, 5), (5, 0))])
    p = occt_kernel.flat_pattern(s.document.find(body).result, {"select": "plane", "normal": "Z", "value": 2.0}, 0.4)
    length = 45 + 30 + 37 + 2 * math.pi / 2 * (3 + 0.8)
    assert p["area"] == pytest.approx(30 * length, rel=1e-9)
    assert [b["direction"] for b in p["bends"]] == ["UP", "DOWN"]


def test_flat_pattern_refuses_non_sheet_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)
    sk = _run(s, command="create_sketch", plane="XY", offset=10)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sk, cx=20, cy=15, radius=6)
    boss = _run(s, command="create_extrude", sketch_id=sk, distance=8, operation="add", target=base)["feature_id"]
    with pytest.raises(KernelError, match="not plain bent sheet"):
        occt_kernel.flat_pattern(s.document.find(boss).result, {"select": "plane", "normal": "Z", "value": 10.0}, 0.33)
    plate = s.document.find(base).result          # a plain plate unfolds to itself
    p = occt_kernel.flat_pattern(plate, {"select": "plane", "normal": "Z", "value": 10.0}, 0.33)
    assert p["area"] == pytest.approx(1200) and p["thickness"] == pytest.approx(10) and not p["bends"]


# --- editing holes without history (rebuild ported from Pliable) ------------------
def test_edit_hole_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind="counterbore", size="M6")["feature_id"]
    eid = _run(s, command="edit_hole", target=hid, face={"select": "plane", "normal": "Z", "value": 3.6},
               head="countersink", head_diameter=12, head_angle=90)["feature_id"]
    f = s.document.find(eid)
    assert f.status is FeatureStatus.OK, f.message
    cone = math.pi * 2.7 / 3 * (36 + 6 * 3.3 + 3.3 ** 2)
    assert f.signature.volume == pytest.approx(12000 - cone - math.pi * 3.3 ** 2 * 7.3, rel=1e-9)
    found = s.find_feature(eid, {"select": "cone"})
    assert found["info"]["kind"] == "countersink" and found["info"]["diameter"] == pytest.approx(6.6)
    _run(s, command="set_feature_params", feature_id=eid,
         params={"diameter": 8.0, "head": "none", "through": "no", "depth": 6.0})
    f = s.document.find(eid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - math.pi * 16 * 6, rel=1e-9)


def test_edit_hole_refusals_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]
    body = s.document.find(hid).result
    cases = [({"select": "plane", "normal": "Z", "value": 10.0}, {"diameter": 8}),       # not a hole face
             ({"select": "cylinder"}, {"head": {"type": "counterbore", "diameter": 5, "depth": 2}}),   # narrower
             ({"select": "cylinder"}, {"through": False, "depth": 12}),                    # deeper than the plate
             ({"select": "cylinder"}, {"head": {"type": "countersink", "diameter": 30, "angle": 60}})]   # too deep
    for face, changes in cases:
        with pytest.raises(KernelError):
            occt_kernel.edit_hole(body, face, changes)


def _two_flange(s):
    """55 x 35 base (2 mm), a 25 mm wide flange bent about Y and a 35 mm wide one bent about X,
    both inner radius 3, stopping short of the corner (relief)."""
    base_sk = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=base_sk, x1=5, y1=-40, x2=60, y2=-5)
    base = _run(s, command="create_extrude", sketch_id=base_sk, distance=2)["feature_id"]

    def section(plane, offset, lines, arcs, width, target):
        sid = _run(s, command="create_sketch", plane=plane, offset=offset)["feature_id"]
        for a, b in lines:
            _run(s, command="sketch_add_line", sketch_id=sid, x1=a[0], y1=a[1], x2=b[0], y2=b[1])
        for c, st, en in arcs:
            _run(s, command="sketch_add_arc", sketch_id=sid, cx=c[0], cy=c[1], sx=st[0], sy=st[1], ex=en[0], ey=en[1])
        return _run(s, command="create_extrude", sketch_id=sid, distance=width, operation="add", target=target)["feature_id"]

    body = section("XZ", 10, [((5, 0), (8, 0)), ((8, 0), (8, 2)), ((8, 2), (5, 2)), ((2, 5), (2, 30)),
                              ((2, 30), (0, 30)), ((0, 30), (0, 5))],
                   [((5, 5), (2, 5), (5, 2)), ((5, 5), (0, 5), (5, 0))], 25, base)
    return section("YZ", 15, [((-8, 0), (-5, 0)), ((-8, 0), (-8, 2)), ((-8, 2), (-5, 2)), ((-2, 5), (-2, 25)),
                              ((-2, 25), (0, 25)), ((0, 25), (0, 5))],
                   [((-5, 5), (-5, 2), (-2, 5)), ((-5, 5), (-5, 0), (0, 5))], 35, body)


def test_flat_pattern_with_flanges_on_two_sides_on_occt(occt_kernel, tmp_path):
    from forgecad.cam.profile import region_area
    s = Session(occt_kernel)
    body = _two_flange(s)
    k = 0.33
    p = occt_kernel.flat_pattern(s.document.find(body).result, {"select": "plane", "normal": "Z", "value": 2.0}, k)
    assert p["area"] == pytest.approx(1925 + 625 + 700 + 60 * math.pi / 2 * (3 + 2 * k), rel=1e-9)
    assert region_area(p["outline"])[0] == pytest.approx(p["area"], rel=1e-9)
    assert [b["direction"] for b in p["bends"]] == ["UP", "UP"]
    (a0, a1), (b0, b1) = (b["line"][1:] for b in p["bends"])
    da, db = (a1[0] - a0[0], a1[1] - a0[1]), (b1[0] - b0[0], b1[1] - b0[1])
    assert abs(da[0] * db[0] + da[1] * db[1]) < 1e-9                  # the two bend lines are square
    assert sorted([math.hypot(*da), math.hypot(*db)]) == pytest.approx([25, 35])
    report = s.export_flat_pattern(body, {"select": "plane", "normal": "Z", "value": 2.0}, str(tmp_path / "f.dxf"), k)
    assert report["bends"] == 2


# --- stretch (ported from Pliable) -------------------------------------------------
def _long_plate(s):
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=60, y2=30)
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=10, cy=15, radius=5)
    return _run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]


@pytest.mark.parametrize("dx", [20.0, -25.0])
def test_stretch_keeps_the_hole_on_occt(occt_kernel, dx):
    s = Session(occt_kernel)
    e = _long_plate(s)
    st = _run(s, command="create_stretch", target=e, faces={"select": "plane", "normal": "X", "value": 60.0},
              dx=dx)["feature_id"]
    f = s.document.find(st)
    assert f.status is FeatureStatus.OK, f.message
    length = 60 + dx
    assert f.signature.volume == pytest.approx(length * 30 * 10 - math.pi * 25 * 10, rel=1e-9)
    assert f.signature.bbox == pytest.approx((0, 0, 0, length, 30, 10), abs=1e-6)
    hole = s.find_feature(st, {"select": "cylinder"})
    assert hole["info"]["diameter"] == pytest.approx(10) and hole["info"]["entry"][0] == pytest.approx(10)


def test_stretch_with_tilt_on_occt(occt_kernel):
    s = Session(occt_kernel)
    e = _long_plate(s)
    st = _run(s, command="create_stretch", target=e, faces={"select": "plane", "normal": "X", "value": 60.0},
              dx=10, rz=10)["feature_id"]
    f = s.document.find(st)
    assert f.status is FeatureStatus.OK, f.message
    assert occt_kernel.check(f.result) == []
    assert f.signature.bbox[3] > 69 and s.find_feature(st, {"select": "cylinder"})["info"]["entry"][0] == pytest.approx(10)


# --- resizing fillets and chamfers (ported from Pliable) --------------------------
def _corner_round(s, chamfer=False):
    base = _box(s)
    return _run(s, command="create_fillet", target=base, size=2.0, chamfer=chamfer,
                edges={"select": "parallel", "axis": "Z", "within": [39, 29, -1, 41, 31, 11]})["feature_id"]


def test_resize_fillet_on_occt(occt_kernel):
    s = Session(occt_kernel)
    fil = _corner_round(s)
    rid = _run(s, command="resize_round", target=fil, face={"select": "cylinder"}, size=5.0)["feature_id"]
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - (1 - math.pi / 4) * 25 * 10, rel=1e-9)
    _run(s, command="set_feature_params", feature_id=rid, params={"size": 0.0})
    assert s.document.find(rid).signature.volume == pytest.approx(12000, rel=1e-12)


def test_resize_chamfer_on_occt(occt_kernel):
    s = Session(occt_kernel)
    ch = _corner_round(s, chamfer=True)
    face = {"select": "plane", "normal": [1, 1, 0]}
    rid = _run(s, command="resize_round", target=ch, face=face, size=3.0, chamfer=True)["feature_id"]
    assert s.document.find(rid).signature.volume == pytest.approx(12000 - 0.5 * 9 * 10, rel=1e-9)
    _run(s, command="set_feature_params", feature_id=rid, params={"second": 1.0})
    f = s.document.find(rid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - 0.5 * 3 * 10, rel=1e-9)


def test_resize_fillet_chain_round_trip_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    for a, b in (((5, 0), (35, 0)), ((40, 5), (40, 25)), ((35, 30), (5, 30)), ((0, 25), (0, 5))):
        _run(s, command="sketch_add_line", sketch_id=sid, x1=a[0], y1=a[1], x2=b[0], y2=b[1])
    for c, st, en in (((35, 5), (35, 0), (40, 5)), ((35, 25), (40, 25), (35, 30)),
                      ((5, 25), (5, 30), (0, 25)), ((5, 5), (0, 5), (5, 0))):
        _run(s, command="sketch_add_arc", sketch_id=sid, cx=c[0], cy=c[1], sx=st[0], sy=st[1], ex=en[0], ey=en[1])
    plate = _run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]
    fil = _run(s, command="create_fillet", target=plate, size=1.0,
               edges={"select": "at", "axis": "Z", "value": 10.0})["feature_id"]
    v1 = s.document.find(fil).signature.volume
    big = _run(s, command="resize_round", target=fil, face={"select": "cylinder", "radius": 1.0, "within": [-1, -1, 8, 41, 1.01, 11]}, size=2.0)["feature_id"]
    f = s.document.find(big)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume < v1 - 1.0
    back = _run(s, command="resize_round", target=big,
                face={"select": "cylinder", "radius": 2.0, "within": [-1, -1, 7, 41, 2.01, 11]}, size=1.0)["feature_id"]
    assert s.document.find(back).signature.volume == pytest.approx(v1, rel=1e-9)


def test_resize_round_refusals_on_occt(occt_kernel):
    s = Session(occt_kernel)
    fil = _corner_round(s)
    body = s.document.find(fil).result
    with pytest.raises(KernelError):
        occt_kernel.resize_round(body, {"select": "plane", "normal": "Z", "value": 10.0}, 3.0)     # a flat face
    with pytest.raises(KernelError):
        occt_kernel.resize_round(body, {"select": "cylinder"}, 40.0)                               # far too big


# --- editing pockets and slots (ported from Pliable) ---------------------------------
def _pocket_plate(s, slot=False):
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=60, y2=40)
    if slot:
        _run(s, command="sketch_add_slot", sketch_id=sid, x1=20, y1=20, x2=40, y2=20, width=10)
    else:
        _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=20, y1=15, x2=40, y2=25)
    return _run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]


def test_edit_pocket_on_occt(occt_kernel):
    s = Session(occt_kernel)
    e = _pocket_plate(s)
    wall = {"select": "plane", "normal": "X", "value": 20.0}
    eid = _run(s, command="edit_cut", target=e, face=wall, grow=1.0)["feature_id"]
    assert s.document.find(eid).signature.volume == pytest.approx(24000 - (200 + 60 + math.pi) * 10, rel=1e-9)
    _run(s, command="set_feature_params", feature_id=eid, params={"grow": 0.0, "dx": 5.0, "depth": 4.0})
    f = s.document.find(eid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(24000 - 800, rel=1e-9)
    # The moved pocket's wall now sits at X = 25 (raises if there is no such face).
    occt_kernel._select_faces(f.result, {"select": "plane", "normal": "X", "value": 25.0})
    _run(s, command="set_feature_params", feature_id=eid,
         params={"dx": 0.0, "depth": 0.0, "grow_length": 5.0, "grow_width": -2.0})
    assert s.document.find(eid).signature.volume == pytest.approx(24000 - 30 * 6 * 10, rel=1e-9)


def test_edit_slot_and_refusals_on_occt(occt_kernel):
    s = Session(occt_kernel)
    e = _pocket_plate(s, slot=True)
    slot_area = 20 * 10 + math.pi * 25
    assert s.document.find(e).signature.volume == pytest.approx(24000 - slot_area * 10, rel=1e-9)
    eid = _run(s, command="edit_cut", target=e, face={"select": "plane", "normal": "Y", "value": 25.0},
               grow_length=5.0)["feature_id"]
    f = s.document.find(eid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(24000 - (slot_area + 10 * 10) * 10, rel=1e-9)
    body = s.document.find(e).result
    with pytest.raises(KernelError):
        occt_kernel.edit_cut(body, {"select": "plane", "normal": "Z", "value": 10.0}, {"grow": 1})   # the plate top
    s2 = Session(occt_kernel)
    _, plate = make_plate(s2)
    with pytest.raises(KernelError, match="Edit Hole"):
        occt_kernel.edit_cut(s2.document.find(plate).result, {"select": "cylinder"}, {"grow": 1})


# --- related faces and symmetric push/pull (ported from Pliable) -------------------
def test_related_faces_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s)                                   # two marks -> two M6 holes
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]
    body = s.document.find(hid).result
    wall = occt_kernel.selector_for(Shape(occt_kernel._select_faces(body, {"select": "cylinder"})[0][0]))[1]
    found = {r["id"]: r for r in occt_kernel.related_faces(body, wall)}
    assert found["equal_radius"]["count"] == 1
    pid = _run(s, command="create_push_pull", target=hid, faces=found["equal_radius"]["faces"], distance=1.0)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(12000 - 2 * math.pi * 2.3 ** 2 * 10, rel=1e-6)
    side = {"select": "plane", "normal": "X", "value": 0.0}
    found = {r["id"]: r for r in occt_kernel.related_faces(body, side)}
    assert "parallel" not in found and found["symmetric"]["count"] == 1      # the far end faces the other way


def test_symmetric_push_pull_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=-20, y1=-15, x2=20, y2=15)
    e = _run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]
    pid = _run(s, command="create_push_pull", target=e, faces={"select": "plane", "normal": "X", "value": 20.0},
               distance=5.0, symmetric=True)["feature_id"]
    f = s.document.find(pid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.name.startswith("Symmetric") and f.signature.bbox == pytest.approx((-25, -15, 0, 25, 15, 10), abs=1e-6)
    off = _run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]
    _run(s, command="create_move_body", target=off, dx=100.0)
    moved = s.document.bodies()[-1].id
    bad = _run(s, command="create_push_pull", target=moved, faces={"select": "plane", "normal": "X", "value": 120.0},
               distance=5.0, symmetric=True)["feature_id"]
    assert s.document.find(bad).status is FeatureStatus.FAILED      # no twin across any origin plane


# --- helical sweeps and threads (ported from Pliable) --------------------------------
def test_helical_sweep_spring_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XZ")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=10, cy=0, radius=1)
    hid = _run(s, command="create_helical_sweep", sketch_id=sid, axis="Y", pitch=4, turns=3.5)["feature_id"]
    f = s.document.find(hid)
    assert f.status is FeatureStatus.OK, f.message
    assert f.signature.volume == pytest.approx(math.pi * 2 * math.pi * 10 * 3.5, rel=1e-5)
    assert f.signature.bbox[5] - f.signature.bbox[2] == pytest.approx(3.5 * 4 + 2, abs=1e-3)
    _run(s, command="set_feature_params", feature_id=hid, params={"pitch": 1.5})        # coils would overlap
    assert s.document.find(hid).status is FeatureStatus.FAILED


def test_thread_hole_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M8", diameter=6.75)["feature_id"]
    before = s.document.find(hid).signature.volume
    tid = _run(s, command="thread_hole", target=hid, face={"select": "cylinder"}, size="M8")["feature_id"]
    f = s.document.find(tid)
    assert f.status is FeatureStatus.OK, f.message
    removed = before - f.signature.volume
    # An ISO groove over the 10 mm bore: about 0.33 mm^2 of profile in the wall at ~3.6 mm radius, 8 turns.
    assert 40 < removed < 90
    with pytest.raises(KernelError):
        occt_kernel.thread_hole(s.document.find(hid).result, {"select": "plane", "normal": "Z", "value": 10.0}, 1.25)


# --- measuring (ported from Pliable) ---------------------------------------------------
def test_measure_report_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s)
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind="counterbore", size="M6")["feature_id"]
    body = s.document.find(hid).result
    walls = [Shape(f) for f, _n in occt_kernel._select_faces(body, {"select": "cylinder", "radius": 3.3})]
    one = occt_kernel.measure_report(walls[:1], body)
    rows = {r["label"]: r["value"] for r in one["items"][0]["rows"]}
    assert one["items"][0]["title"] == "Cylinder" and rows["Diameter"] == pytest.approx(6.6)
    assert rows["Hole"] == "counterbore" and rows["Hole depth"] == "through"
    two = occt_kernel.measure_report(walls, body)
    summary = {r["label"]: r["value"] for r in two["summary"]}
    assert summary["Center distance"] == pytest.approx(math.hypot(20, 10))        # holes at (10,10) and (30,20)
    side = Shape(occt_kernel._select_faces(body, {"select": "plane", "normal": "X", "value": 0.0})[0][0])
    summary = {r["label"]: r["value"] for r in occt_kernel.measure_report([walls[0], side], body)["summary"]}
    assert summary["Center to face"] == pytest.approx(10.0)
    ends = [Shape(occt_kernel._select_faces(body, {"select": "plane", "normal": "X", "value": v})[0][0]) for v in (0.0, 40.0)]
    summary = {r["label"]: r["value"] for r in occt_kernel.measure_report(ends, body)["summary"]}
    assert summary["Distance"] == pytest.approx(40.0) and summary["Mid-plane at X"] == pytest.approx(20.0)
    rep = occt_kernel.body_report(body, 2700.0)
    rows = {r["label"]: r["value"] for r in rep["rows"]}
    assert rows["Mass"] == pytest.approx(rows["Volume"] * 2.7e-3) and rows["Size (X x Y x Z)"] == "40 x 30 x 10"
    from forgecad.core.measure_text import format_report
    assert "Center distance: 22.361 mm" in format_report(two)


# --- joining split faces (Pliable samesurface.py) ----------------------------------------
def _split_sphere_cavity():
    """Two slabs, each with half a spherical cavity whose frame starts a quarter turn apart:
    the kernel's own face merge leaves the two halves split."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    z, y = gp_Dir(0, 0, 1), gp_Dir(0, 1, 0)
    lower = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, 0), gp_Pnt(10, 10, 4)).Shape(),
                            BRepPrimAPI_MakeSphere(gp_Ax2(gp_Pnt(0, 0, 4), z), 3).Shape()).Shape()
    upper = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, 4), gp_Pnt(10, 10, 8)).Shape(),
                            BRepPrimAPI_MakeSphere(gp_Ax2(gp_Pnt(0, 0, 4), z, y), 3).Shape()).Shape()
    return Shape(BRepAlgoAPI_Fuse(lower, upper).Shape())


def test_merge_faces_joins_a_split_sphere_on_occt(occt_kernel):
    from OCP.TopAbs import TopAbs_FACE
    shape = _split_sphere_cavity()
    exact = 20 * 20 * 8 - 4 / 3 * math.pi * 27
    merged, removed = occt_kernel.merge_faces(shape)
    before = occt_kernel._count(shape.native, TopAbs_FACE)
    # split sides and two sphere halves -> a box with one spherical cavity: 6 + 1 faces
    assert occt_kernel._count(merged.native, TopAbs_FACE) == 7 and removed == before - 7 > 0
    assert occt_kernel._volume(merged.native) == pytest.approx(exact, rel=1e-9)
    assert occt_kernel.check(merged) == []
    again, none = occt_kernel.merge_faces(merged)
    assert none == 0 and again is merged


def test_import_joins_split_faces_and_clean_up_command_on_occt(occt_kernel, tmp_path):
    from OCP.TopAbs import TopAbs_FACE
    from forgecad.commands.modeling import CreateMergeFaces, ImportFile
    path = str(tmp_path / "split.step")
    occt_kernel.export_step(_split_sphere_cavity(), path, "mm")
    s = Session(occt_kernel)
    joined = s.execute(ImportFile(path))
    assert "Joined split faces" in joined["report"]
    assert occt_kernel._count(s.document.find(joined["feature_id"]).result.native, TopAbs_FACE) == 7
    raw = s.execute(ImportFile(path, merge=False))["feature_id"]
    assert occt_kernel._count(s.document.find(raw).result.native, TopAbs_FACE) > 7
    fid = s.execute(CreateMergeFaces(raw))["feature_id"]
    feature = s.document.find(fid)
    assert feature.status == FeatureStatus.OK and occt_kernel._count(feature.result.native, TopAbs_FACE) == 7
    with pytest.raises(CommandError, match="No split faces"):
        s.execute(CreateMergeFaces(fid))


# --- tool pack: chamfer / fillet modes, scale, mirror offset, plane cut, grids --------------
def _box_session(k):
    s = Session(k)
    return s, _box(s)


def _vol(s, k, fid):
    feature = s.document.find(fid)
    assert feature.status == FeatureStatus.OK, feature.message
    return k._volume(feature.result.native)


def test_chamfer_and_fillet_modes_on_occt(occt_kernel):
    s, box = _box_session(occt_kernel)
    z = {"select": "parallel", "axis": "Z"}
    two = _run(s, command="create_fillet", target=box, size=3.0, chamfer=True, edges=z, mode="two_distances", size2=1.0)
    assert 12000 - _vol(s, occt_kernel, two["feature_id"]) == pytest.approx(4 * 10 * 3 * 1 / 2, abs=1e-6)
    s.undo()
    da = _run(s, command="create_fillet", target=box, size=3.0, chamfer=True, edges=z, mode="distance_angle", size2=30.0)
    assert 12000 - _vol(s, occt_kernel, da["feature_id"]) == pytest.approx(
        4 * 10 * 3 * 3 * math.tan(math.radians(30)) / 2, abs=1e-6)
    s.undo()
    var = _run(s, command="create_fillet", target=box, size=2.0, edges=z, mode="variable", size2=4.0)
    removed = 12000 - _vol(s, occt_kernel, var["feature_id"])
    corner = 4 * 10 * (1 - math.pi / 4)
    assert corner * 4 < removed < corner * 16        # between an R2 and an R4 fillet
    assert removed == pytest.approx(corner * (4 + 8 + 16) / 3, rel=0.02)   # about a linear radius change
    with pytest.raises(CommandError):
        _run(s, command="create_fillet", target=var["feature_id"], size=1.0, chamfer=True, edges=z,
             mode="distance_angle", size2=95.0)


def test_scale_mirror_offset_plane_cut_and_grid_on_occt(occt_kernel):
    s, box = _box_session(occt_kernel)
    scaled = _run(s, command="create_scale_body", target=box, factor=2.0)["feature_id"]
    assert _vol(s, occt_kernel, scaled) == pytest.approx(96000.0, rel=1e-9)
    s.undo()
    image = _run(s, command="create_pattern", target=box, kind="mirror",
                 options={"plane": "YZ", "offset": 50.0, "keep": False})["feature_id"]
    assert occt_kernel.signature(s.document.find(image).result).bbox[0] == pytest.approx(60.0)
    assert _vol(s, occt_kernel, image) == pytest.approx(12000.0)
    s.undo()
    both = _run(s, command="create_pattern", target=box, kind="mirror", options={"plane": "YZ", "offset": 50.0})
    assert _vol(s, occt_kernel, both["feature_id"]) == pytest.approx(24000.0)
    s.undo()
    grid = _run(s, command="create_pattern", target=box, kind="linear",
                options={"dx": 50.0, "dy": 0.0, "dz": 0.0, "count": 3, "count2": 2, "dx2": 0.0, "dy2": 40.0, "dz2": 0.0})
    assert _vol(s, occt_kernel, grid["feature_id"]) == pytest.approx(6 * 12000.0)
    s.undo()
    half = _run(s, command="create_plane_cut", target=box, plane="XY", offset=4.0, keep="above")["feature_id"]
    assert _vol(s, occt_kernel, half) == pytest.approx(40 * 30 * 6, rel=1e-9)
    s.undo()
    miss = _run(s, command="create_plane_cut", target=box, plane="XY", offset=20.0, keep="above")["feature_id"]
    assert s.document.find(miss).status == FeatureStatus.FAILED


# --- Rhino .3dm (rhino3dm, MIT) ---------------------------------------------------------
def _rhino_file(path, unit="Millimeters"):
    import rhino3dm as r
    model = r.File3dm()
    model.Settings.ModelUnitSystem = getattr(r.UnitSystem, unit)
    model.Objects.AddBrep(r.Brep.CreateFromBox(r.BoundingBox(r.Point3d(0, 0, 0), r.Point3d(40, 30, 10))))
    model.Objects.AddBrep(r.Brep.CreateFromCylinder(r.Cylinder(r.Circle(r.Plane.WorldXY, 5.0), 20.0), True, True))
    model.Objects.AddBrep(r.Brep.CreateFromSphere(r.Sphere(r.Point3d(100, 0, 0), 6.0)))
    model.Objects.AddPoint(r.Point3d(1, 2, 3))
    assert model.Write(str(path), 7)
    return 12000 + math.pi * 25 * 20 + 4 / 3 * math.pi * 216


def _exact_volume(native):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(native, props, 1e-9)   # adaptive: rational NURBS need it
    return props.Mass()


def test_import_3dm_solids_on_occt(occt_kernel, tmp_path):
    from forgecad.commands.modeling import ImportFile
    exact = _rhino_file(tmp_path / "parts.3dm")
    s = Session(occt_kernel)
    out = s.execute(ImportFile(str(tmp_path / "parts.3dm")))
    shape = s.document.find(out["feature_id"]).result
    d = occt_kernel.diagnose(shape)
    assert d.valid and d.solids == 3 and d.shells == 0 and d.free_faces == 0
    assert _exact_volume(shape.native) == pytest.approx(exact, rel=1e-5)
    assert "3 surface or solid objects read, 1 other object" in out["report"]
    _rhino_file(tmp_path / "inch.3dm", "Inches")
    inch = occt_kernel.import_3dm(str(tmp_path / "inch.3dm"))[0]
    assert _exact_volume(inch.native) == pytest.approx(exact * 25.4 ** 3, rel=1e-5)
    with pytest.raises(KernelError):
        occt_kernel.import_3dm(str(tmp_path / "missing.3dm"))


def test_export_3dm_meshes_verified_on_occt(occt_kernel, tmp_path):
    from forgecad.exchange.rhino import read_3dm_meshes
    s = Session(occt_kernel)
    _box(s)
    report = s.export(str(tmp_path / "box.3dm"))
    assert report.ok, report.problems
    (name, tris), = read_3dm_meshes(str(tmp_path / "box.3dm"))
    assert name == "Extrude1" or name.startswith("Extrude")
    from forgecad.exchange.stl import mesh_stats
    stats = mesh_stats(tris)
    assert stats.volume == pytest.approx(12000.0, rel=1e-9) and stats.open_edges == 0


def test_raster_finishing_g_code_on_occt(occt_kernel, tmp_path):
    from forgecad.cam.surface import RasterSettings, Tool, read_moves
    s = Session(occt_kernel)
    base = _box(s)
    _run(s, command="create_fillet", target=base, size=5.0, edges={"select": "at", "axis": "Z", "value": 10.0})
    out = s.export_raster_gcode(str(tmp_path / "finish.nc"), Tool("ball", 6.0), RasterSettings(stepover=2.0, step=1.0))
    moves = read_moves((tmp_path / "finish.nc").read_text())
    assert len(moves) == out["points"] and "gouges" in out["summary"]
    z = np.array([m[2] for m in moves])
    assert z.max() == pytest.approx(10.0, abs=1e-6)     # the flat top; the R5 rounds only lower the path
    assert z.min() == pytest.approx(0.0)
    # straight runs over the flat top are merged into single moves that sit exactly on it
    on_top = [(a, b) for a, b in zip(moves, moves[1:]) if a[2] == b[2] == pytest.approx(10.0, abs=1e-6)
              and abs(a[0] - b[0]) > 5]
    assert on_top and all(5.0 - 1e-6 <= min(a[1], b[1]) for a, b in on_top)


# --- live rules -----------------------------------------------------------------------------
def _slotted_box(s):
    """40 x 30 x 10 box with a 10 mm wide, 4 mm deep slot across it at x = 15..25:
    the top is two separate faces at z = 10."""
    base = _box(s)
    top = _run(s, command="create_sketch", plane="XY", offset=10)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=top, x1=15.0, y1=-1.0, x2=25.0, y2=31.0)
    return _run(s, command="create_extrude", sketch_id=top, distance=4.0, reversed=True, operation="cut",
                target=base)["feature_id"]


def test_live_rule_coplanar_push_pull_on_occt(occt_kernel):
    s = Session(occt_kernel)
    body = _slotted_box(s)
    v0 = _vol(s, occt_kernel, body)
    assert v0 == pytest.approx(12000 - 10 * 30 * 4)
    left = {"select": "plane", "normal": "Z", "value": 10.0, "within": [-0.1, -0.1, 9.9, 15.1, 30.1, 10.1]}
    one = _run(s, command="create_push_pull", target=body, faces=left, distance=2.0)["feature_id"]
    assert _vol(s, occt_kernel, one) - v0 == pytest.approx(15 * 30 * 2)
    s.undo()
    both = _run(s, command="create_push_pull", target=body, faces=left, distance=2.0, rules=["coplanar"])
    f = s.document.find(both["feature_id"])
    assert f.live_added == 1 and f.face_count == 2
    assert _vol(s, occt_kernel, both["feature_id"]) - v0 == pytest.approx(2 * 15 * 30 * 2)
    assert s.document.find(both["feature_id"]).params_to_dict()["rules"] == ["coplanar"]
    with pytest.raises(CommandError):
        _run(s, command="create_push_pull", target=body, faces=left, distance=2.0, rules=["tangent"])


def test_live_rule_equal_holes_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((10, 10), (30, 20), (20, 5)))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]
    wall = {"select": "cylinder", "radius": 3.3, "within": [6.6, 6.6, -0.1, 13.4, 13.4, 10.1]}
    # push/pull of one wall with the equal-radius rule: every M6 hole shrinks by 0.3 mm in radius
    pp = _run(s, command="create_push_pull", target=hid, faces=wall, distance=0.3, rules=["equal_radius"])
    assert s.document.find(pp["feature_id"]).face_count == 3
    assert _vol(s, occt_kernel, pp["feature_id"]) == pytest.approx(12000 - 3 * math.pi * 3.0 ** 2 * 10, rel=1e-7)
    s.undo()
    # edit one hole to M8 clearance with all_equal: all three change, exactly
    eh = _run(s, command="edit_hole", target=hid, face=wall, diameter=9.0, all_equal=True)["feature_id"]
    f = s.document.find(eh)
    assert f.hole_count == 3
    assert _vol(s, occt_kernel, eh) == pytest.approx(12000 - 3 * math.pi * 4.5 ** 2 * 10, rel=1e-7)
    s.undo()
    single = _run(s, command="edit_hole", target=hid, face=wall, diameter=9.0)["feature_id"]
    assert _vol(s, occt_kernel, single) == pytest.approx(
        12000 - math.pi * 4.5 ** 2 * 10 - 2 * math.pi * 3.3 ** 2 * 10, rel=1e-7)


# --- mesh to features ------------------------------------------------------------------------
def _holes_and_rounds(s):
    base, top = _plate_marks(s)
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]
    return _run(s, command="create_fillet", target=hid, size=5.0, edges={"select": "parallel", "axis": "Z"})["feature_id"]


def test_stl_import_rebuilds_holes_and_rounds_on_occt(occt_kernel, tmp_path):
    from OCP.TopAbs import TopAbs_FACE
    from forgecad.commands.modeling import ImportFile
    from forgecad.exchange.stl import export_stl
    s = Session(occt_kernel)
    part = s.document.find(_holes_and_rounds(s)).result
    exact = 12000 - 2 * math.pi * 3.3 ** 2 * 10 - 4 * (1 - math.pi / 4) * 25 * 10
    assert export_stl(occt_kernel, [part], str(tmp_path / "part.stl"), "coarse").ok
    t = Session(occt_kernel)
    out = t.execute(ImportFile(str(tmp_path / "part.stl")))
    body = t.document.find(out["feature_id"]).result
    assert "2 x hole R3.3" in out["report"] and "4 x round R5" in out["report"]
    assert occt_kernel._count(body.native, TopAbs_FACE) == 12          # as the CAD original
    assert occt_kernel._volume(body.native) == pytest.approx(exact, abs=2e-3)
    # the rebuilt geometry is ordinary geometry: hole recognition and fillet resizing work
    found = t.find_feature(out["feature_id"], {"select": "cylinder", "radius": 3.3,
                                               "within": [6.6, 6.6, -0.1, 13.4, 13.4, 10.1]})
    assert found["summary"].startswith("Hole: Ø6.6 mm through")
    rounds = _run(t, command="resize_round", target=out["feature_id"],
                  face={"select": "cylinder", "radius": 5.0, "within": [-0.1, -0.1, -0.1, 5.1, 5.1, 10.1]}, size=3.0)
    assert t.document.find(rounds["feature_id"]).status == FeatureStatus.OK
    # without merging, the facets stay; the command rebuilds them later
    raw = t.execute(ImportFile(str(tmp_path / "part.stl"), merge=False))["feature_id"]
    assert occt_kernel._count(t.document.find(raw).result.native, TopAbs_FACE) > 50
    fid = _run(t, command="mesh_to_features", target=raw)["feature_id"]
    f = t.document.find(fid)
    assert f.status == FeatureStatus.OK and sorted(f.rebuilt) == ["hole R3.3"] * 2 + ["round R5"] * 4


@pytest.mark.parametrize("kind, expect", [("countersink", ["hole R3.3", "countersink 90° Ø13.44"]),
                                          ("counterbore", ["hole R3.3", "hole R5.5"])])
def test_mesh_to_features_countersink_and_counterbore_on_occt(occt_kernel, tmp_path, kind, expect):
    from OCP.TopAbs import TopAbs_FACE
    from forgecad.exchange.stl import export_stl
    s = Session(occt_kernel)
    base, top = _plate_marks(s, ((20, 15),))
    hid = _run(s, command="create_hole", sketch_id=top, target=base, kind=kind, size="M6")["feature_id"]
    part = s.document.find(hid).result
    for quality in ("coarse", "fine"):
        assert export_stl(occt_kernel, [part], str(tmp_path / "h.stl"), quality).ok
        mesh = occt_kernel.import_stl(str(tmp_path / "h.stl"))
        shape, done, skipped = occt_kernel.mesh_to_features(mesh)
        assert done == expect and skipped == []
        assert occt_kernel._count(shape.native, TopAbs_FACE) == occt_kernel._count(part.native, TopAbs_FACE)
        assert occt_kernel._volume(shape.native) == pytest.approx(occt_kernel._volume(part.native), abs=1e-4)


def _curved_part(kind):
    """A 40 x 30 x 10 plate with one doubly curved feature, built straight on OCCT."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
    from OCP.BRepPrimAPI import (BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere,
                                 BRepPrimAPI_MakeTorus)
    from OCP.GeomAbs import GeomAbs_Circle
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    def tidy(shape):
        unify = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
        unify.Build()
        return unify.Shape()
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 10.0).Shape()
    up = gp_Dir(0, 0, 1)
    if kind == "dome":                               # part of a ball standing 4 mm proud of the top
        return tidy(BRepAlgoAPI_Fuse(box, BRepPrimAPI_MakeSphere(gp_Pnt(20, 15, 8), 6.0).Shape()).Shape())
    if kind == "pocket":
        return tidy(BRepAlgoAPI_Cut(box, BRepPrimAPI_MakeSphere(gp_Pnt(20, 15, 13), 6.0).Shape()).Shape())
    if kind == "ball-nosed hole":
        hole = BRepAlgoAPI_Cut(box, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20, 15, 5), up), 3.0, 10.0).Shape()).Shape()
        return tidy(BRepAlgoAPI_Cut(hole, BRepPrimAPI_MakeSphere(gp_Pnt(20, 15, 5), 3.0).Shape()).Shape())
    if kind == "groove":
        return tidy(BRepAlgoAPI_Cut(box, BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(20, 15, 10), up), 8.0, 2.0).Shape()).Shape())
    boss = tidy(BRepAlgoAPI_Fuse(box, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20, 15, 10), up), 8.0, 6.0).Shape()).Shape())
    maker = BRepFilletAPI_MakeFillet(boss)           # a boss with its top edge rounded
    ex = TopExp_Explorer(boss, TopAbs_EDGE)
    while ex.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(ex.Current()))
        if curve.GetType() == GeomAbs_Circle and abs(curve.Circle().Location().Z() - 16.0) < 1e-6:
            maker.Add(2.0, TopoDS.Edge_s(ex.Current()))
            break
        ex.Next()
    maker.Build()
    return maker.Shape()


@pytest.mark.parametrize("kind, expect", [("dome", ["dome R6"]), ("pocket", ["spherical pocket R6"]),
                                          ("ball-nosed hole", ["hole R3", "ball nose R3"]),
                                          ("groove", ["ring groove R2 on Ø16"])])
def test_mesh_to_features_spheres_and_rings_on_occt(occt_kernel, tmp_path, kind, expect):
    from OCP.TopAbs import TopAbs_FACE
    from forgecad.exchange.stl import export_stl
    from forgecad.kernel.types import Shape
    part = _curved_part(kind)
    export_stl(occt_kernel, [Shape(part)], str(tmp_path / "c.stl"), "coarse")    # faceted on purpose
    mesh = occt_kernel.import_stl(str(tmp_path / "c.stl"))
    assert occt_kernel._count(mesh.native, TopAbs_FACE) > 100
    assert abs(occt_kernel._volume(mesh.native) - occt_kernel._volume(part)) > 1.0      # the facets' error
    shape, done, skipped = occt_kernel.mesh_to_features(mesh)
    assert done == expect and skipped == []
    assert occt_kernel._count(shape.native, TopAbs_FACE) == occt_kernel._count(part, TopAbs_FACE)
    assert occt_kernel._volume(shape.native) == pytest.approx(occt_kernel._volume(part), abs=1e-4)


def test_mesh_to_features_names_what_it_leaves_on_occt(occt_kernel, tmp_path):
    """A round along a boss's top edge: neither it nor the boss can be rebuilt beside the
    other's facets yet, so both stay as they came and the report says so."""
    from OCP.TopAbs import TopAbs_FACE
    from forgecad.commands.modeling import ImportFile
    from forgecad.exchange.stl import export_stl
    from forgecad.kernel.types import Shape
    export_stl(occt_kernel, [Shape(_curved_part("rounded boss"))], str(tmp_path / "b.stl"), "coarse")
    mesh = occt_kernel.import_stl(str(tmp_path / "b.stl"))
    shape, done, skipped = occt_kernel.mesh_to_features(mesh)
    assert done == [] and skipped == ["boss R8", "round R2 on a Ø12 ring"]
    assert occt_kernel._count(shape.native, TopAbs_FACE) == occt_kernel._count(mesh.native, TopAbs_FACE)
    assert occt_kernel._volume(shape.native) == pytest.approx(occt_kernel._volume(mesh.native), abs=1e-9)
    # through File > Import the report tells both
    export_stl(occt_kernel, [Shape(_curved_part("pocket"))], str(tmp_path / "p.stl"), "coarse")
    t = Session(occt_kernel)
    out = t.execute(ImportFile(str(tmp_path / "p.stl")))
    assert "spherical pocket R6" in out["report"]
    assert occt_kernel._count(t.document.find(out["feature_id"]).result.native, TopAbs_FACE) == 7
    out = t.execute(ImportFile(str(tmp_path / "b.stl")))
    assert "round R2 on a Ø12 ring" in out["report"]


# --- driving dimensions ------------------------------------------------------------------------
def _z(v):
    return {"select": "plane", "normal": "Z", "value": v}


def test_driving_distance_on_occt(occt_kernel):
    s = Session(occt_kernel)
    box = _box(s)
    dim = _run(s, command="create_dimension", target=box, faces=[_z(10.0), _z(0.0)], value=15.0)["feature_id"]
    f = s.document.find(dim)
    assert f.before == pytest.approx(10.0) and _vol(s, occt_kernel, dim) == pytest.approx(18000.0)
    _run(s, command="set_feature_params", feature_id=dim, params={"value": 6.0})
    assert _vol(s, occt_kernel, dim) == pytest.approx(7200.0)
    # the moving face's normal points away from the other face either way round
    left = {"select": "plane", "normal": "X", "value": 0.0}
    right = {"select": "plane", "normal": "X", "value": 40.0}
    wide = _run(s, command="create_dimension", target=dim, faces=[left, right], value=50.0)["feature_id"]
    assert _vol(s, occt_kernel, wide) == pytest.approx(50 * 30 * 6.0)
    assert occt_kernel.signature(s.document.find(wide).result).bbox[0] == pytest.approx(-10.0)
    moved_left = {"select": "plane", "normal": "X", "value": -10.0}
    bad = _run(s, command="create_dimension", target=wide, faces=[_z(6.0), moved_left], value=5.0)["feature_id"]
    assert s.document.find(bad).status == FeatureStatus.FAILED and "parallel" in s.document.find(bad).message


def test_driving_distance_with_live_rule_and_radius_on_occt(occt_kernel):
    s = Session(occt_kernel)
    body = _slotted_box(s)
    left_top = {"select": "plane", "normal": "Z", "value": 10.0, "within": [-0.1, -0.1, 9.9, 15.1, 30.1, 10.1]}
    dim = _run(s, command="create_dimension", target=body, faces=[left_top, _z(0.0)], value=12.0,
               rules=["coplanar"])["feature_id"]
    assert _vol(s, occt_kernel, dim) == pytest.approx(12000 - 1200 + 2 * 15 * 30 * 2)
    t = Session(occt_kernel)
    base, top = _plate_marks(t)
    hid = _run(t, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]
    wall = {"select": "cylinder", "radius": 3.3, "within": [6.6, 6.6, -0.1, 13.4, 13.4, 10.1]}
    one = _run(t, command="create_dimension", target=hid, kind="radius", faces=[wall], value=4.0)["feature_id"]
    assert t.document.find(one).before == pytest.approx(3.3)
    assert _vol(t, occt_kernel, one) == pytest.approx(12000 - math.pi * (16 + 3.3 ** 2) * 10, rel=1e-7)
    t.undo()
    both = _run(t, command="create_dimension", target=hid, kind="radius", faces=[wall], value=4.0,
                rules=["equal_radius"])["feature_id"]
    assert _vol(t, occt_kernel, both) == pytest.approx(12000 - 2 * math.pi * 16 * 10, rel=1e-7)


# --- sketching on sloped faces, projecting edges ----------------------------------------------
def test_sketch_on_sloped_face_and_cut_on_occt(occt_kernel):
    s = Session(occt_kernel)
    box = _box(s)
    edge = {"select": "parallel", "axis": "X", "within": [-1, 29, 9, 41, 31, 11]}
    wedge = _run(s, command="create_fillet", target=box, size=8.0, chamfer=True, edges=edge)["feature_id"]
    assert _vol(s, occt_kernel, wedge) == pytest.approx(12000 - 40 * 32)
    slope = {"select": "plane", "normal": [0.0, 1.0, 1.0]}
    sk = _run(s, command="create_sketch_on_face", target=wedge, face=slope)["feature_id"]
    f = s.document.find(sk)
    plane = f.plane()
    r2 = math.sqrt(0.5)
    assert plane.normal == pytest.approx((0.0, r2, r2)) and plane.origin == pytest.approx((20.0, 26.0, 6.0))
    assert len(f.sketch.construction) == 4 and len(f.sketch.lines) == 4          # the face outline
    lengths = sorted(math.dist(*(((f.sketch.points[ln.p1].x, f.sketch.points[ln.p1].y)),
                                 (f.sketch.points[ln.p2].x, f.sketch.points[ln.p2].y))) for ln in f.sketch.lines.values())
    assert lengths == pytest.approx([8 * math.sqrt(2)] * 2 + [40.0] * 2)
    _run(s, command="sketch_add_circle", sketch_id=sk, cx=0.0, cy=0.0, radius=2.0)
    cut = _run(s, command="create_extrude", sketch_id=sk, distance=3.0, reversed=True, operation="cut",
               target=wedge)["feature_id"]
    assert _vol(s, occt_kernel, cut) == pytest.approx(12000 - 1280 - math.pi * 4 * 3, rel=1e-9)
    # the round's edges project back into the sketch as a circle, square to the view
    hole_rim = {"select": "circular", "within": [17, 22, 2, 23, 30, 9]}
    out = _run(s, command="sketch_project", sketch_id=sk, target=cut, items=[{"edge": hole_rim}])
    circles = [c for c in f.sketch.circles.values() if c.radius == pytest.approx(2.0)]
    assert len(out["entity_ids"]) >= 1 and len(circles) >= 2


def test_project_face_outline_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base, top = _plate_marks(s)
    hid = _run(s, command="create_hole", sketch_id=top, target=base, size="M6")["feature_id"]
    sk = _run(s, command="create_sketch", plane="XY", offset=20.0)["feature_id"]
    ids = _run(s, command="sketch_project", sketch_id=sk, target=hid,
               items=[{"face": {"select": "plane", "normal": "Z", "value": 10.0}}])["entity_ids"]
    f = s.document.find(sk).sketch
    assert len(f.lines) == 4 and sorted(c.radius for c in f.circles.values()) == pytest.approx([3.3, 3.3])
    assert len(ids) == 6 and not f.construction


def test_live_rules_concentric_stretch_and_symmetric_push_on_occt(occt_kernel):
    from forgecad.kernel import occt_relations as rel
    s = Session(occt_kernel)
    base = _box(s)                                         # 40 x 30 x 10
    end = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=end, cx=40.0, cy=15.0, radius=15.0)
    rounded = _run(s, command="create_extrude", sketch_id=end, distance=10.0, operation="add", target=base)["feature_id"]
    top = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=top, cx=40.0, cy=15.0, radius=1.0)
    hid = _run(s, command="create_hole", sketch_id=top, target=rounded, size="M6")["feature_id"]
    v0 = _vol(s, occt_kernel, hid)
    assert v0 == pytest.approx(12000 + math.pi * 225 * 10 / 2 - math.pi * 3.3 ** 2 * 10)
    arc_end = {"select": "cylinder", "radius": 15.0}
    moved = _run(s, command="create_stretch", target=hid, faces=arc_end, dx=10.0, rules=["concentric"])["feature_id"]
    f = s.document.find(moved)
    assert f.live_added == 1 and _vol(s, occt_kernel, moved) == pytest.approx(v0 + 10 * 30 * 10, rel=1e-9)
    hole = occt_kernel._select_faces(f.result, {"select": "cylinder", "radius": 3.3})[0][0]
    assert rel._cylinder_key(hole)[1][0] == pytest.approx(50.0)       # the hole went with the end
    # (stretch also carries a hole lying wholly inside the moving end by itself; the rule
    # makes it explicit and holds when the hole reaches past the band)
    t = Session(occt_kernel)
    box = _box(t)
    left = {"select": "plane", "normal": "X", "value": 0.0}
    both = _run(t, command="create_push_pull", target=box, faces=left, distance=5.0, rules=["symmetric"])["feature_id"]
    assert _vol(t, occt_kernel, both) == pytest.approx(12000 + 2 * 5 * 30 * 10)
    # rules that do not fit an edit are kept but ignored: offsets keep axes anyway
    plain = _run(t, command="create_push_pull", target=both, faces={"select": "plane", "normal": "Z", "value": 10.0},
                 distance=1.0, rules=["concentric"])["feature_id"]
    assert t.document.find(plain).live_added == 0


# --- thin walls and ribs -----------------------------------------------------------------------
def test_thin_wall_and_rib_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_line", sketch_id=sid, x1=0.0, y1=0.0, x2=40.0, y2=0.0)
    _run(s, command="sketch_add_line", sketch_id=sid, x1=40.0, y1=0.0, x2=40.0, y2=30.0)
    wall = _run(s, command="create_thin_extrude", sketch_id=sid, thickness=2.0, distance=20.0)["feature_id"]
    assert _vol(s, occt_kernel, wall) == pytest.approx(70 * 2 * 20)              # mid-line 70 mm
    _run(s, command="set_feature_params", feature_id=wall, params={"side": "left"})
    assert _vol(s, occt_kernel, wall) == pytest.approx(68 * 2 * 20)
    # an L bracket: plate plus upright, and a triangular rib in the middle plane
    t = Session(occt_kernel)
    plate = _box(t)                                         # 40 x 30 x 10
    up = _run(t, command="create_sketch", plane="XY")["feature_id"]
    _run(t, command="sketch_add_rectangle", sketch_id=up, x1=0.0, y1=0.0, x2=5.0, y2=30.0)
    bracket = _run(t, command="create_extrude", sketch_id=up, distance=40.0, operation="add", target=plate)["feature_id"]
    v0 = _vol(t, occt_kernel, bracket)
    mid = _run(t, command="create_sketch", plane="XZ", offset=-15.0)["feature_id"]
    plane = t.document.find(mid).plane()
    # sketch coordinates on XZ: find which sketch axis is world Z
    def uv(x, z):
        o, xd, n = plane.origin, plane.x_dir, plane.normal
        yd = (n[1] * xd[2] - n[2] * xd[1], n[2] * xd[0] - n[0] * xd[2], n[0] * xd[1] - n[1] * xd[0])
        d = (x - o[0], 15.0 - o[1], z - o[2])
        return (sum(a * b for a, b in zip(d, xd)), sum(a * b for a, b in zip(d, yd)))
    (x1, y1), (x2, y2) = uv(5.0, 35.0), uv(35.0, 10.0)
    _run(t, command="sketch_add_line", sketch_id=mid, x1=x1, y1=y1, x2=x2, y2=y2)
    rib = _run(t, command="create_rib", sketch_id=mid, target=bracket, thickness=3.0)["feature_id"]
    assert _vol(t, occt_kernel, rib) == pytest.approx(v0 + 0.5 * 30 * 25 * 3, rel=1e-9)


def test_pattern_along_path_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=0.0, cy=0.0, radius=2.0)
    peg = _run(s, command="create_extrude", sketch_id=sid, distance=5.0)["feature_id"]
    path = _run(s, command="create_sketch", plane="XY", offset=50.0)["feature_id"]
    _run(s, command="sketch_add_line", sketch_id=path, x1=0.0, y1=0.0, x2=30.0, y2=0.0)
    line = s.document.find(path).sketch.lines
    _run(s, command="sketch_add_tangent_arc", sketch_id=path, from_id=list(line)[0], x=50.0, y=20.0)
    total = 30 + math.pi * 20 / 2
    pat = _run(s, command="create_pattern", target=peg, kind="path",
               options={"sketch": path, "count": 5, "spacing": 0.0, "align": True})["feature_id"]
    f = s.document.find(pat)
    assert f.status == FeatureStatus.OK and _vol(s, occt_kernel, pat) == pytest.approx(5 * math.pi * 4 * 5, rel=1e-9)
    bb = occt_kernel.signature(f.result).bbox
    assert bb[3] == pytest.approx(52.0, abs=1e-6) and bb[4] == pytest.approx(20.0 + 2.0, abs=1e-6)  # last copy at the end
    s.undo()
    bad = _run(s, command="create_pattern", target=peg, kind="path",
               options={"sketch": path, "count": 5, "spacing": total / 3})["feature_id"]
    assert s.document.find(bad).status == FeatureStatus.FAILED and "do not fit" in s.document.find(bad).message


def test_driving_angle_on_occt(occt_kernel):
    s = Session(occt_kernel)
    box = _box(s)
    edge = {"select": "parallel", "axis": "X", "within": [-1, 29, 9, 41, 31, 11]}
    wedge = _run(s, command="create_fillet", target=box, size=8.0, chamfer=True, edges=edge)["feature_id"]
    slope, top = {"select": "plane", "normal": [0.0, 1.0, 1.0]}, _z(10.0)
    assert occt_kernel.dimension_value(s.document.find(wedge).result, "angle", [slope, top])[0] == pytest.approx(135.0)
    dim = _run(s, command="create_dimension", target=wedge, kind="angle", faces=[slope, top], value=150.0)["feature_id"]
    f = s.document.find(dim)
    assert f.status == FeatureStatus.OK and f.before == pytest.approx(135.0)
    # the slope turns about the top edge of the chamfer: 30 degrees down from there to the back
    assert _vol(s, occt_kernel, dim) == pytest.approx(40 * (300 - 0.5 * 8 * 8 * math.tan(math.radians(30))), rel=1e-7)
    t = Session(occt_kernel)
    b2 = _box(t)
    para = _run(t, command="create_dimension", target=b2, kind="angle", faces=[_z(10.0), _z(0.0)], value=90.0)["feature_id"]
    assert t.document.find(para).status == FeatureStatus.FAILED and "parallel" in t.document.find(para).message


# --- stable face references ------------------------------------------------------------------
def test_edits_follow_faces_moved_upstream_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0.0, y1=0.0, x2=40.0, y2=30.0)
    base = _run(s, command="create_extrude", sketch_id=sid, distance=10.0)["feature_id"]
    top = {"select": "plane", "normal": "Z", "value": 10.0, "within": [-0.1, -0.1, 9.9, 40.1, 30.1, 10.1]}
    pp = _run(s, command="create_push_pull", target=base, faces=top, distance=5.0)["feature_id"]
    pushed_top = {**top, "value": 15.0, "within": [-0.1, -0.1, 14.9, 40.1, 30.1, 15.1]}
    dim = _run(s, command="create_dimension", target=pp, faces=[pushed_top, _z(0.0)], value=18.0)["feature_id"]
    assert _vol(s, occt_kernel, dim) == pytest.approx(40 * 30 * 18)
    # the base gets taller: the push/pull's face is no longer at z = 10, but it is found again
    _run(s, command="set_feature_params", feature_id=base, params={"distance": 20.0})
    f = s.document.find(pp)
    assert f.status == FeatureStatus.OK and "faces" in f.reattached
    assert _vol(s, occt_kernel, pp) == pytest.approx(40 * 30 * 25)
    d = s.document.find(dim)
    assert d.status == FeatureStatus.OK and _vol(s, occt_kernel, dim) == pytest.approx(40 * 30 * 18)
    # a face that is really gone is reported, not guessed
    gone = {"select": "cylinder", "radius": 3.0}
    with pytest.raises(KernelError):
        occt_kernel.refind_face(s.document.find(base).result, {"kind": "cylinder", "radius": 3.0, "axis": [0, 0, 1],
                                                                "hole": True, "centre": [5, 5, 5], "area": 1.0})
    assert occt_kernel.count_faces(s.document.find(base).result, gone) == 0


# --- colours in STEP ------------------------------------------------------------------------
def test_step_keeps_body_colours_on_occt(occt_kernel, tmp_path):
    from forgecad.commands.modeling import ImportFile
    s = Session(occt_kernel)
    box = _box(s)
    _run(s, command="set_body_colour", target=box, colour="#3366cc")
    report = s.export(str(tmp_path / "blue.step"))
    assert report.ok and "colours kept" in report.facts
    (name, colour), = occt_kernel.step_appearance(str(tmp_path / "blue.step"))
    assert colour == pytest.approx((0x33 / 255, 0x66 / 255, 0xCC / 255), abs=1.5 / 255)
    t = Session(occt_kernel)
    out = t.execute(ImportFile(str(tmp_path / "blue.step")))
    assert out["colour"] == "#3366CC" and t.document.properties["colours"][out["feature_id"]] == "#3366CC"
    with pytest.raises(CommandError):
        _run(s, command="set_body_colour", target=box, colour="blue")
    _run(s, command="set_body_colour", target=box, colour="")
    assert box not in s.document.properties["colours"]


# --- reference planes -----------------------------------------------------------------------
def test_reference_planes_on_occt(occt_kernel):
    s = Session(occt_kernel)
    box = _box(s)                                            # 40 x 30 x 10
    top = {"select": "plane", "normal": "Z", "value": 10.0}
    off = _run(s, command="create_ref_plane", kind="offset", target=box, params={"face": top, "distance": 5.0})["feature_id"]
    plane = s.document.find(off).frame
    assert plane.origin == pytest.approx((20.0, 15.0, 15.0)) and plane.normal == pytest.approx((0.0, 0.0, 1.0))
    # sketch on it and cut down into the block
    sk = _run(s, command="create_sketch_on_plane", plane_id=off)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sk, cx=0.0, cy=0.0, radius=5.0)
    cut = _run(s, command="create_extrude", sketch_id=sk, distance=8.0, reversed=True, operation="cut", target=box)["feature_id"]
    assert _vol(s, occt_kernel, cut) == pytest.approx(12000 - math.pi * 25 * 3)
    # move the plane: the sketch and the cut follow
    _run(s, command="set_feature_params", feature_id=off, params={"distance": 3.0})
    assert _vol(s, occt_kernel, cut) == pytest.approx(12000 - math.pi * 25 * 5)
    front_edge = {"select": "parallel", "axis": "X", "within": [-1, -0.1, 9.9, 41, 0.1, 10.1]}
    for angle, normal in ((90.0, (0.0, -1.0, 0.0)), (45.0, (0.0, -math.sqrt(0.5), math.sqrt(0.5)))):
        ang = _run(s, command="create_ref_plane", kind="angle", target=cut,
                   params={"edge": front_edge, "face": top, "angle": angle})["feature_id"]
        n = s.document.find(ang).frame.normal
        assert tuple(abs(c) for c in n) == pytest.approx(tuple(abs(c) for c in normal), abs=1e-9)
        assert s.document.find(ang).frame.origin[1:] == pytest.approx((0.0, 10.0))
    mid = _run(s, command="create_ref_plane", kind="mid", target=cut, params={"face": top, "face2": _z(0.0)})["feature_id"]
    assert s.document.find(mid).frame.origin[2] == pytest.approx(5.0)
    pts = _run(s, command="create_ref_plane", kind="points",
               params={"p1": [0, 0, 0], "p2": [10, 0, 10], "p3": [0, 10, 0]})["feature_id"]
    assert tuple(abs(c) for c in s.document.find(pts).frame.normal) == pytest.approx((math.sqrt(0.5), 0.0, math.sqrt(0.5)))
    # tangent to a round bar
    t = Session(occt_kernel)
    c = _run(t, command="create_sketch", plane="XY")["feature_id"]
    _run(t, command="sketch_add_circle", sketch_id=c, cx=0.0, cy=0.0, radius=10.0)
    bar = _run(t, command="create_extrude", sketch_id=c, distance=20.0)["feature_id"]
    for angle, x, y in ((0.0, 10.0, 0.0), (90.0, 0.0, 10.0)):
        tan = _run(t, command="create_ref_plane", kind="tangent", target=bar,
                   params={"face": {"select": "cylinder", "radius": 10.0}, "angle": angle})["feature_id"]
        f = t.document.find(tan).frame
        assert f.origin == pytest.approx((x, y, 10.0), abs=1e-9) and f.normal == pytest.approx((x / 10, y / 10, 0.0), abs=1e-9)
    # a flat spot cut from a tangent plane, 2 mm into the bar
    flat = _run(t, command="create_ref_plane", kind="tangent", target=bar,
                params={"face": {"select": "cylinder", "radius": 10.0}, "angle": 0.0})["feature_id"]
    fs = _run(t, command="create_sketch_on_plane", plane_id=flat)["feature_id"]
    _run(t, command="sketch_add_rectangle", sketch_id=fs, x1=-30.0, y1=-30.0, x2=30.0, y2=30.0)
    spot = _run(t, command="create_extrude", sketch_id=fs, distance=2.0, reversed=True, operation="cut", target=bar)["feature_id"]
    segment = 100 * math.acos(0.8) - 8 * 6       # circular segment 2 mm deep in an R10 circle
    assert _vol(t, occt_kernel, spot) == pytest.approx(math.pi * 100 * 20 - segment * 20, rel=1e-9)


# --- kept relationships --------------------------------------------------------------------
def test_coplanar_relation_follows_upstream_on_occt(occt_kernel):
    s = Session(occt_kernel)
    base = _box(s)                                            # 40 x 30 x 10
    step = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=step, x1=0.0, y1=0.0, x2=20.0, y2=30.0)
    high = _run(s, command="create_extrude", sketch_id=step, distance=5.0, operation="add", target=base)["feature_id"]
    low = {"select": "plane", "normal": "Z", "value": 10.0}
    high_top = {"select": "plane", "normal": "Z", "value": 15.0}
    rel = _run(s, command="create_relation", target=high, kind="coplanar", face=low, to=high_top)["feature_id"]
    assert _vol(s, occt_kernel, rel) == pytest.approx(40 * 30 * 15)
    # the raised part gets taller: the kept relationship brings the low top along
    _run(s, command="set_feature_params", feature_id=high, params={"distance": 8.0})
    f = s.document.find(rel)
    assert f.status == FeatureStatus.OK and _vol(s, occt_kernel, rel) == pytest.approx(40 * 30 * 18)
    off = _run(s, command="create_relation", target=rel, kind="offset", face={"select": "plane", "normal": "Z", "value": 18.0},
               to=_z(0.0), value=12.0)["feature_id"]
    assert _vol(s, occt_kernel, off) == pytest.approx(40 * 30 * 12)


def test_coaxial_relation_moves_a_hole_on_occt(occt_kernel):
    from forgecad.kernel import occt_relations as rel
    s = Session(occt_kernel)
    base = _box(s)
    end = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=end, cx=40.0, cy=15.0, radius=15.0)
    rounded = _run(s, command="create_extrude", sketch_id=end, distance=10.0, operation="add", target=base)["feature_id"]
    top = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=top, cx=25.0, cy=12.0, radius=1.0)
    hid = _run(s, command="create_hole", sketch_id=top, target=rounded, size="M6")["feature_id"]
    v0 = _vol(s, occt_kernel, hid)
    centred = _run(s, command="create_relation", target=hid, kind="coaxial", face={"select": "cylinder", "radius": 3.3},
                   to={"select": "cylinder", "radius": 15.0})["feature_id"]
    f = s.document.find(centred)
    assert f.status == FeatureStatus.OK and _vol(s, occt_kernel, centred) == pytest.approx(v0, rel=1e-9)
    hole = occt_kernel._select_faces(f.result, {"select": "cylinder", "radius": 3.3})[0][0]
    assert rel._cylinder_key(hole)[1][0] == pytest.approx(40.0) and rel._cylinder_key(hole)[1][1] == pytest.approx(15.0)


def test_still_preview_draws_the_model(occt_kernel):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication
    from forgecad.document.session import Session
    from forgecad.ui.viewport import NullViewport
    QApplication.instance() or QApplication([])
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 20.0})
    s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})
    view = NullViewport(kernel=occt_kernel)
    view.resize(400, 300)
    view.show_document(s.document)
    image = view.grab().toImage()
    # the middle of the picture is the model (blue-grey), not the background gradient
    centre = QColor(image.pixel(200, 150))
    assert centre.blue() > centre.red() and abs(centre.red() - centre.green()) < 40
    background = QColor(image.pixel(3, 3))
    assert background.lightness() > centre.lightness() + 20
    assert len(view._mesh()) >= 12
    for name in ("front", "top"):
        view.set_view(name)
        assert not view.grab().isNull()


def test_spline_only_part_gets_true_geometry(occt_kernel, tmp_path):
    """A part written as splines only (as many IGES files are) comes back with true
    planes and cylinders; volume unchanged; the import says what happened."""
    from forgecad.kernel.types import Shape
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 20.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    s.execute_dict({"command": "create_fillet", "target": body, "size": 3.0,
                    "edges": {"select": "parallel", "axis": "Z"}})
    exact = s.document.bodies()[-1].result
    spline = Shape(BRepBuilderAPI_NurbsConvert(exact.native, True).Shape())
    from forgecad.kernel.occt_analytic import spline_faces
    assert spline_faces(spline.native) == occt_kernel.signature(exact).faces
    converted, report = occt_kernel.true_geometry(spline)
    assert converted is not spline
    assert report["kinds"].get("Plane") == 6 and report["kinds"].get("Cylinder") == 4
    assert spline_faces(converted.native) == 0
    assert occt_kernel.signature(converted).volume == pytest.approx(occt_kernel.signature(exact).volume, rel=1e-6)
    # an exact part is left alone
    same, rep = occt_kernel.true_geometry(exact)
    assert same is exact and rep["spline_faces"] == 0


def test_fill_pattern_cut_from_plate_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0.0, y1=0.0, x2=100.0, y2=60.0)
    plate = _run(s, command="create_extrude", sketch_id=sid, distance=5.0)["feature_id"]
    tool = _run(s, command="create_sketch", plane="XY", offset=-1.0)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=tool, cx=10.0, cy=10.0, radius=2.5)
    peg = _run(s, command="create_extrude", sketch_id=tool, distance=7.0)["feature_id"]
    outline = _run(s, command="create_sketch", plane="XY", offset=5.0)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=outline, x1=0.0, y1=0.0, x2=100.0, y2=60.0)
    # 10 mm grid through the tool; 2.5 mm clear of the edge: centres from 5 to 95 by 5 to 55
    pat = _run(s, command="create_pattern", target=peg, kind="fill",
               options={"sketch": outline, "spacing": 10.0, "margin": 2.5, "cut_from": plate})["feature_id"]
    f = s.document.find(pat)
    assert f.status == FeatureStatus.OK, f.message
    assert _vol(s, occt_kernel, pat) == pytest.approx(100 * 60 * 5 - 45 * math.pi * 2.5 ** 2 * 5, rel=1e-9)
    assert [b.id for b in s.document.bodies()] == [pat]             # tool and plate both used up
    # staggered rows fit fewer in the same outline; a wider margin fewer still
    _run(s, command="edit_pattern", feature_id=pat,
         options={"sketch": outline, "spacing": 10.0, "margin": 2.5, "stagger": True, "cut_from": plate})
    holes = round((100 * 60 * 5 - _vol(s, occt_kernel, pat)) / (math.pi * 2.5 ** 2 * 5))
    assert holes == 9 + 10 + 9 + 10 + 9               # shifted rows reach x = 5 and x = 95
    _run(s, command="edit_pattern", feature_id=pat, options={"sketch": outline, "spacing": 4.0, "cut_from": plate})
    assert s.document.find(pat).status == FeatureStatus.FAILED and "overlap" in s.document.find(pat).message


def test_fill_pattern_inside_a_round_outline_fake(fake_kernel):
    from forgecad.features.builtin import fill_placements
    s = Session(fake_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=0.0, cy=0.0, radius=1.0)
    outline = _run(s, command="create_sketch", plane="XY")["feature_id"]
    sk = s.document.find(outline).sketch
    sk.add_arc(0, 0, 20, 0, -20, 0)
    sk.add_arc(0, 0, -20, 0, 20, 0)
    moves = fill_placements(s.document.find(outline), (-1, -1, 0, 1, 1, 5), 5.0, 0.0, False, 0.0, 1.0)
    # every centre at least 2 mm inside the 20 mm circle: |p| <= 18
    assert all(math.hypot(m[0], m[1]) <= 18 + 1e-6 for m in moves)
    assert len(moves) + 1 == sum(1 for i in range(-4, 5) for j in range(-4, 5) if math.hypot(5 * i, 5 * j) <= 18)


def test_hole_patterns_found_and_respaced_on_imported_step(occt_kernel, tmp_path):
    from forgecad.core.hole_patterns import describe, find_patterns
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0.0, y1=0.0, x2=100.0, y2=100.0)
    body = _run(s, command="create_extrude", sketch_id=sid, distance=10.0)["feature_id"]
    bc = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    for k in range(6):
        a = math.radians(60 * k + 30)
        _run(s, command="sketch_add_circle", sketch_id=bc, cx=50 + 25 * math.cos(a), cy=50 + 25 * math.sin(a), radius=1.0)
    _run(s, command="create_hole", sketch_id=bc, target=body, size="M6")
    row = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    for x in (10.0, 25.0, 40.0, 55.0):
        _run(s, command="sketch_add_circle", sketch_id=row, cx=x, cy=10.0, radius=1.0)
    _run(s, command="create_hole", sketch_id=row, target=s.document.bodies()[-1].id, size="M4")
    path = str(tmp_path / "plate.step")
    assert s.export_step(path, "mm").ok
    t = Session(occt_kernel)
    iid = t.execute_dict({"command": "import_step", "path": path})["feature_id"]
    shape = t.document.find(iid).result
    holes = occt_kernel.holes(shape)
    assert len(holes) == 10
    pats = {p["pattern"]: p for p in find_patterns(holes)}
    circle, line = pats["circle"], pats["row"]
    assert circle["count"] == 6 and circle["radius"] == pytest.approx(25.0) and circle["equal"]
    assert circle["centre"][0] == pytest.approx(50.0) and circle["centre"][1] == pytest.approx(50.0)
    assert line["count"] == 4 and line["spacing"] == pytest.approx(15.0)
    assert "bolt circle" in describe(circle) and "Ø 50.00 mm" in describe(circle)
    v0 = _vol(t, occt_kernel, iid)
    # bolt circle 50 -> 60, turned 30 degrees: same holes, same volume
    wall = circle and holes[circle["holes"][0]]["face"]
    e1 = t.execute_dict({"command": "edit_hole_pattern", "target": iid, "face": wall, "pattern": "circle",
                         "bolt_diameter": 60.0, "rotate": 30.0})["feature_id"]
    f = t.document.find(e1)
    assert f.status == FeatureStatus.OK, f.message
    assert "Ø 60.00 mm bolt circle" in f.found and _vol(t, occt_kernel, e1) == pytest.approx(v0, rel=1e-9)
    after = {p["pattern"]: p for p in find_patterns(occt_kernel.holes(f.result))}
    angles = sorted(round(math.degrees(math.atan2(h["entry"][1] - 50, h["entry"][0] - 50)) % 360, 6) % 360
                    for h in occt_kernel.holes(f.result) if abs(h["diameter"] - 6.6) < 1e-6)
    assert angles == [0, 60, 120, 180, 240, 300]          # were at 30, 90 ... before the turn
    assert after["circle"]["radius"] == pytest.approx(30.0)
    # the row: 20 mm apart and opened up to 5 mm; the first hole stays
    rwall = occt_kernel.holes(f.result)
    rwall = next(h for h in rwall if abs(h["diameter"] - 4.5) < 1e-6)["face"]          # M4 clearance
    e2 = t.execute_dict({"command": "edit_hole_pattern", "target": e1, "face": rwall, "pattern": "row",
                         "spacing": 20.0, "diameter": 5.0})["feature_id"]
    g = t.document.find(e2)
    assert g.status == FeatureStatus.OK, g.message
    row2 = next(p for p in find_patterns(occt_kernel.holes(g.result)) if p["pattern"] == "row")
    assert row2["spacing"] == pytest.approx(20.0) and row2["diameter"] == pytest.approx(5.0)
    assert sorted(round(occt_kernel.holes(g.result)[i]["entry"][0], 6) for i in row2["holes"]) == [10, 30, 50, 70]
    # a spacing that runs the row off the plate is refused, the plate kept
    e3 = t.execute_dict({"command": "edit_hole_pattern", "target": e2, "face": rwall, "pattern": "row",
                         "spacing": 40.0})["feature_id"]
    assert t.document.find(e3).status == FeatureStatus.FAILED
    # a drawing's hole callouts name the bolt circle
    from forgecad.drafting.model import label
    from forgecad.drafting.session import drawing_for_part
    s.save(str(tmp_path / "plate.fcad"))
    ds = drawing_for_part(occt_kernel, str(tmp_path / "plate.fcad"), str(tmp_path / "plate.fcdrw"), orients=("top",),
                          size="B", units="mm")
    texts = [label(ds.drawing, a) for a in ds.callout_holes(ds.drawing.sheets[0])]
    assert ["6X Ø 6.60 THRU", "EQ SP ON Ø 50.00 B.C."] in texts
    assert not any("B.C." in " ".join(t) for t in texts if t[0].startswith("4X"))


def test_hole_pattern_grid_and_group_fake():
    from forgecad.core.hole_patterns import find_patterns, moved_positions
    H = [{"diameter": 3.0, "entry": (5 + 8 * i, 2 + 7 * j, 0), "direction": (0, 0, 1), "through": True, "depth": 5}
         for i in range(3) for j in range(2)]
    H += [{"diameter": 4.0, "entry": e, "direction": (0, 0, 1), "through": True, "depth": 5}
          for e in ((0, 0, 0), (3, 9, 0), (17, 1, 0))]
    pats = {p["pattern"]: p for p in find_patterns(H)}
    g = pats["grid"]
    assert {g["count1"], g["count2"]} == {2, 3} and {round(g["spacing"], 6), round(g["spacing2"], 6)} == {7.0, 8.0}
    assert pats["group"]["count"] == 3
    m = moved_positions(H, g, {"spacing": 2 * g["spacing"]})
    assert max(math.hypot(*v[:2]) for v in m.values()) == pytest.approx(2 * g["spacing"] if g["count1"] == 3
                                                                         else g["spacing"])


def test_fill_and_hole_pattern_actions_in_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    from forgecad.ui.dialogs import FillPatternDialog
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    s = win.session
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0.0, y1=0.0, x2=60.0, y2=40.0)
    _run(s, command="create_extrude", sketch_id=sid, distance=4.0)
    tool = _run(s, command="create_sketch", plane="XY", offset=-1.0)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=tool, cx=10.0, cy=10.0, radius=2.0)
    _run(s, command="create_extrude", sketch_id=tool, distance=6.0)
    outline = _run(s, command="create_sketch", plane="XY", offset=4.0)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=outline, x1=0.0, y1=0.0, x2=60.0, y2=40.0)
    win._refresh_all() if hasattr(win, "_refresh_all") else None
    # the dialog's guesses: copy the last body, cut it from the one before; outline chosen by hand
    seen = {}

    def accept(dialog):
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(outline))
        dialog.spacing.setValue(10.0)
        dialog.margin.setValue(1.0)
        seen.update(dialog.result()[1])
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(FillPatternDialog, "exec", accept)
    win.fill_pattern()
    pat = s.document.features[-1]
    assert pat.type_name == "pattern" and pat.kind == "fill" and seen["cut_from"]
    assert pat.status == FeatureStatus.OK, pat.message
    # centres 3 mm clear of the edge: x 10..50 (5), y 10..30 (3)
    assert len(occt_kernel.holes(pat.result)) == 15
    win.find_hole_patterns()
    assert "15 holes Ø 4.00 mm through in a" in said[-1] and "grid, 10.00 mm by 10.00 mm" in said[-1]
    # respace the grid from one picked wall
    holes, patterns = s.hole_patterns(pat.id)
    monkeypatch.setattr(win, "_picked_rules", lambda kind: (pat.id, holes[0]["face"]))
    answers = iter([11.0, 10.0, 4.0])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(answers))
    win.edit_hole_pattern_selection()
    edit = s.document.features[-1]
    assert edit.type_name == "edit_hole_pattern" and edit.status == FeatureStatus.OK, edit.message
    assert "11.00 mm by 10.00 mm" in edit.found or "10.00 mm by 11.00 mm" in edit.found
    s.document.dirty = False
    win.close()


def test_step_parts_keep_names_and_colours_as_separate_bodies(occt_kernel, tmp_path):
    from forgecad.exchange.step import export_step
    s = Session(occt_kernel)
    shapes = []
    for i, (x, h) in enumerate(((0.0, 10.0), (50.0, 20.0))):
        sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
        _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=x, y1=0.0, x2=x + 30.0, y2=20.0)
        shapes.append(s.document.find(_run(s, command="create_extrude", sketch_id=sid, distance=h)["feature_id"]).result)
    path = str(tmp_path / "two.step")
    export_step(occt_kernel, shapes, path, "mm", names=["Base plate", "Riser"],
                colours=[(1.0, 0.0, 0.0), (0.0, 0.0, 1.0)])
    parts = occt_kernel.step_parts(path)
    assert sorted(p[0] for p in parts) == ["Base plate", "Riser"]
    t = Session(occt_kernel)
    r = t.execute_dict({"command": "import_file", "path": path, "split": True})
    assert len(r["feature_ids"]) == 2
    names = {t.document.find(f).name: t.document.properties["colours"][f] for f in r["feature_ids"]}
    assert names == {"Base plate": "#FF0000", "Riser": "#0000FF"}
    riser = next(t.document.find(f) for f in r["feature_ids"] if t.document.find(f).name == "Riser")
    assert occt_kernel.signature(riser.result).volume == pytest.approx(30 * 20 * 20)
    one = Session(occt_kernel).execute_dict({"command": "import_file", "path": path})
    assert "feature_ids" not in one                     # without split: one body, as before


def test_tapered_helix_conical_spring_on_occt(occt_kernel):
    s = Session(occt_kernel)
    sid = _run(s, command="create_sketch", plane="XZ")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=10, cy=0, radius=1)
    hid = _run(s, command="create_helical_sweep", sketch_id=sid, axis="Y", pitch=4, turns=4, taper=-15.0)["feature_id"]
    f = s.document.find(hid)
    assert f.status is FeatureStatus.OK, f.message
    shrink = 4 * 4 * math.tan(math.radians(15))                    # 4.29 mm smaller radius at the top
    mean = 10 - shrink / 2
    assert f.signature.volume == pytest.approx(math.pi * 2 * math.pi * mean * 4, rel=2e-2)
    bb = f.signature.bbox
    assert bb[3] == pytest.approx(11.0, abs=0.05)                   # widest turn at the bottom
    _run(s, command="set_feature_params", feature_id=hid, params={"taper": -50.0})   # shrinks through its axis
    assert s.document.find(hid).status is FeatureStatus.FAILED
