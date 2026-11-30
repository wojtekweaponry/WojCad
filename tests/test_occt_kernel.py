"""Real-geometry tests against OCCT. Skipped automatically if OCP is not installed.

These cover the Milestone 1 geometry path end to end: solid creation, validity,
exact volumes, parametric recompute, native save/reopen, and STEP export with
reimport verification in both millimetres and inches.
"""
import math

import pytest

from forgecad.commands.modeling import (AddCircle, AddRectangle, CreateExtrude, CreateSketch,
                                        RemoveSketchEntities, SetFeatureParams)
from forgecad.core.errors import CommandError, KernelError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.kernel.types import STANDARD_PLANES, CircleLoop, PolyLoop, Region, compare_signatures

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
