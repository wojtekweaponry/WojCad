# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Feature engine, command bus, undo/redo, persistence and export verification.

These run against the analytic FakeKernel so they need neither OCCT nor Qt.
"""
import json
import math

import pytest

from forgecad.commands.modeling import (AddCircle, AddRectangle, CreateExtrude, CreateSketch,
                                        DeleteFeature, RemoveSketchEntities, SetFeatureParams,
                                        SetSuppressed)
from forgecad.core.errors import CommandError, DocumentError, ExchangeError
from forgecad.document.session import Session
from forgecad.exchange.step import detect_step_length_unit
from forgecad.features.base import FeatureStatus, registered_feature_types
from forgecad.kernel.types import ShapeSignature, compare_signatures

PLATE_VOLUME = (40 * 30 - math.pi * 25) * 10


def make_plate(session: Session) -> tuple[str, str]:
    sid = session.execute(CreateSketch(plane="XY"))["feature_id"]
    session.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=40, y2=30))
    session.execute(AddCircle(sketch_id=sid, cx=20, cy=15, radius=5))
    eid = session.execute(CreateExtrude(sketch_id=sid, distance=10))["feature_id"]
    return sid, eid


def test_registry_contains_builtin_features():
    assert {"sketch", "extrude", "imported_body"} <= set(registered_feature_types())


def test_sketch_extrude_produces_expected_body(fake_kernel):
    s = Session(fake_kernel)
    _, eid = make_plate(s)
    body = s.document.find(eid)
    assert body.status is FeatureStatus.OK and s.report.ok
    assert body.signature.volume == pytest.approx(PLATE_VOLUME)
    assert body.signature.bbox == pytest.approx((0, 0, 0, 40, 30, 10))
    assert [f.id for f in s.document.valid_bodies()] == [eid]


@pytest.mark.parametrize("plane, bbox", [("XZ", (0, -10, 0, 40, 0, 30)), ("YZ", (0, 0, 0, 10, 40, 30))])
def test_standard_planes_orient_extrusions(fake_kernel, plane, bbox):
    s = Session(fake_kernel)
    sid = s.execute(CreateSketch(plane=plane))["feature_id"]
    s.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=40, y2=30))
    eid = s.execute(CreateExtrude(sketch_id=sid, distance=10))["feature_id"]
    assert s.document.find(eid).signature.bbox == pytest.approx(bbox)


def test_reversed_and_symmetric_extrusion(fake_kernel):
    s = Session(fake_kernel)
    _, eid = make_plate(s)
    s.execute(SetFeatureParams(feature_id=eid, params={"reversed": True}))
    assert s.document.find(eid).signature.bbox[2::3] == pytest.approx((-10, 0))
    s.execute(SetFeatureParams(feature_id=eid, params={"symmetric": True}))
    assert s.document.find(eid).signature.bbox[2::3] == pytest.approx((-5, 5))


def test_upstream_sketch_edit_recomputes_downstream(fake_kernel):
    s = Session(fake_kernel)
    sid, eid = make_plate(s)
    s.execute(AddCircle(sketch_id=sid, cx=5, cy=5, radius=2))
    assert s.document.find(eid).signature.volume == pytest.approx(PLATE_VOLUME - math.pi * 4 * 10)
    s.execute(SetFeatureParams(feature_id=eid, params={"distance": 20}))
    assert s.document.find(eid).signature.volume == pytest.approx((PLATE_VOLUME - math.pi * 40) * 2)


def test_failed_feature_is_reported_and_last_valid_shape_kept(fake_kernel):
    s = Session(fake_kernel)
    sid, eid = make_plate(s)
    rect_line = next(iter(s.document.find(sid).sketch.lines))
    s.execute(RemoveSketchEntities(sketch_id=sid, entity_ids=[rect_line]))  # opens the profile
    body = s.document.find(eid)
    assert body.status is FeatureStatus.FAILED and "open" in body.message
    assert not s.report.ok and "open" in s.report.summary()
    assert body.result is not None and body.result_is_stale
    assert body.signature.volume == pytest.approx(PLATE_VOLUME)  # last valid state preserved
    assert s.document.valid_bodies() == []                        # but never treated as valid
    with pytest.raises(ExchangeError):
        s.export_step("unused.step")
    s.undo()
    assert s.document.find(eid).status is FeatureStatus.OK


def test_kernel_failure_does_not_abort_recompute(fake_kernel):
    s = Session(fake_kernel)
    _, eid = make_plate(s)
    fake_kernel.fail_extrude = True
    s.execute(SetFeatureParams(feature_id=eid, params={"distance": 15}))
    assert s.document.find(eid).status is FeatureStatus.FAILED
    fake_kernel.fail_extrude = False
    s.execute(SetFeatureParams(feature_id=eid, params={"distance": 16}))
    assert s.document.find(eid).status is FeatureStatus.OK


def test_suppressing_sketch_blocks_extrude(fake_kernel):
    s = Session(fake_kernel)
    sid, eid = make_plate(s)
    s.execute(SetSuppressed(feature_id=sid, suppressed=True))
    assert s.document.find(sid).status is FeatureStatus.SUPPRESSED
    assert s.document.find(eid).status is FeatureStatus.BLOCKED
    s.execute(SetSuppressed(feature_id=sid, suppressed=False))
    assert s.document.find(eid).status is FeatureStatus.OK


@pytest.mark.parametrize("command", [
    lambda sid, eid: CreateSketch(plane="AB"),
    lambda sid, eid: CreateExtrude(sketch_id="nope", distance=5),
    lambda sid, eid: CreateExtrude(sketch_id=sid, distance=0),
    lambda sid, eid: CreateExtrude(sketch_id=sid, distance=float("nan")),
    lambda sid, eid: CreateExtrude(sketch_id=eid, distance=5),
    lambda sid, eid: AddRectangle(sketch_id=sid, x1=0, y1=0, x2=0, y2=5),
    lambda sid, eid: AddCircle(sketch_id=sid, cx=0, cy=0, radius=-1),
    lambda sid, eid: SetFeatureParams(feature_id=eid, params={"distance": -2}),
    lambda sid, eid: SetFeatureParams(feature_id=eid, params={"distance": "10"}),
    lambda sid, eid: SetFeatureParams(feature_id=eid, params={"sketch": "f99"}),
    lambda sid, eid: DeleteFeature(feature_id=sid),  # still used by the extrude
    lambda sid, eid: RemoveSketchEntities(sketch_id=sid, entity_ids=["zz"]),
])
def test_invalid_commands_are_rejected_and_leave_document_unchanged(fake_kernel, command):
    s = Session(fake_kernel)
    sid, eid = make_plate(s)
    before, undo_depth = s.document.to_dict(), len(s.bus._undo)
    with pytest.raises(CommandError):
        s.execute(command(sid, eid))
    assert s.document.to_dict() == before
    assert len(s.bus._undo) == undo_depth
    assert s.document.find(eid).status is FeatureStatus.OK
    assert s.bus.log[-1].status in ("rejected", "failed")


def test_undo_redo_walks_full_history(fake_kernel):
    s = Session(fake_kernel)
    states = [s.document.to_dict()]
    sid = s.execute(CreateSketch())["feature_id"]
    states.append(s.document.to_dict())
    s.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=40, y2=30))
    states.append(s.document.to_dict())
    eid = s.execute(CreateExtrude(sketch_id=sid, distance=10))["feature_id"]
    states.append(s.document.to_dict())
    for expected in reversed(states[:-1]):
        s.undo()
        assert s.document.to_dict() == expected
    assert not s.bus.can_undo()
    for expected in states[1:]:
        s.redo()
        assert s.document.to_dict() == expected
    assert s.document.find(eid).signature.volume == pytest.approx(12000)
    s.undo()
    s.execute(AddCircle(sketch_id=sid, cx=5, cy=5, radius=1))
    assert not s.bus.can_redo()  # a new command clears redo


def test_delete_feature_and_dependency_order(fake_kernel):
    s = Session(fake_kernel)
    sid, eid = make_plate(s)
    s.execute(DeleteFeature(feature_id=eid))
    s.execute(DeleteFeature(feature_id=sid))
    assert s.document.features == []


def test_structured_command_api(fake_kernel):
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": sid, "cx": 0, "cy": 0, "radius": 12.5})
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 40})["feature_id"]
    assert s.document.find(eid).signature.volume == pytest.approx(math.pi * 12.5**2 * 40)
    for bad in ({"command": "format_disk"}, {"command": "create_extrude", "evil": 1}, {"no": "name"}, "text"):
        with pytest.raises(CommandError):
            s.execute_dict(bad)
    assert [e.status for e in s.bus.log[:3]] == ["done"] * 3


def test_save_and_reopen_preserves_history_and_geometry(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    sid, eid = make_plate(s)
    s.document.units = "inch"
    path = str(tmp_path / "plate.fcad")
    s.save(path)
    assert not s.document.dirty and s.document.name == "plate"

    reopened = Session.open(path, fake_kernel)
    assert reopened.load_warnings == [] and reopened.report.ok
    assert reopened.document.to_dict() == s.document.to_dict()
    assert reopened.document.units == "inch"
    assert reopened.document.find(eid).signature == s.document.find(eid).signature
    # The reopened document is still parametric and ids do not collide.
    reopened.execute(SetFeatureParams(feature_id=eid, params={"distance": 5}))
    assert reopened.document.find(eid).signature.volume == pytest.approx(PLATE_VOLUME / 2)
    assert reopened.execute(CreateSketch())["feature_id"] not in (sid, eid)


def test_reopen_detects_geometry_that_rebuilds_differently(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_plate(s)
    path = str(tmp_path / "plate.fcad")
    s.save(path)
    fake_kernel.volume_scale = 1.01  # pretend a kernel update changed the result
    reopened = Session.open(path, fake_kernel)
    assert len(reopened.load_warnings) == 1 and "Volume differs" in reopened.load_warnings[0]


@pytest.mark.parametrize("content", [
    "not json", "[]", json.dumps({"format": "something-else"}),
    json.dumps({"format": "forgecad-document", "schema_version": 999, "document": {}}),
    json.dumps({"format": "forgecad-document", "schema_version": 1, "document": {"features": [{"id": "f1"}]}}),
    json.dumps({"format": "forgecad-document", "schema_version": 1,
                "document": {"features": [{"id": "f1", "type": "warp_drive", "name": "x", "params": {}}]}}),
])
def test_bad_files_are_rejected_with_document_error(fake_kernel, tmp_path, content):
    path = tmp_path / "bad.fcad"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(DocumentError):
        Session.open(str(path), fake_kernel)


def test_failed_save_keeps_existing_file(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_plate(s)
    with pytest.raises(DocumentError):
        s.save(str(tmp_path / "missing-folder" / "x.fcad"))
    assert s.document.dirty


@pytest.mark.parametrize("unit", ["mm", "inch"])
def test_export_is_verified_by_reimport(fake_kernel, tmp_path, unit):
    s = Session(fake_kernel)
    make_plate(s)
    report = s.export_step(str(tmp_path / "plate.step"), unit)
    assert report.ok and report.verified and "verified" in report.summary()
    assert report.reimported.volume == pytest.approx(PLATE_VOLUME)


def test_export_verification_catches_wrong_geometry(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    make_plate(s)
    fake_kernel.corrupt_export = True
    report = s.export_step(str(tmp_path / "plate.step"))
    assert not report.ok and any("Volume differs" in p for p in report.problems)
    assert "FAILED" in report.summary()


def test_step_roundtrip_through_import_command(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    _, eid = make_plate(s)
    path = str(tmp_path / "plate.step")
    assert s.export_step(path).ok
    other = Session(fake_kernel)
    iid = other.execute_dict({"command": "import_step", "path": path})["feature_id"]
    problems, _ = compare_signatures(s.document.find(eid).signature, other.document.find(iid).signature)
    assert problems == []
    # Imported geometry is stored in the document and survives save / reopen.
    saved = str(tmp_path / "imported.fcad")
    other.save(saved)
    again = Session.open(saved, fake_kernel)
    assert again.load_warnings == [] and again.document.find(iid).status is FeatureStatus.OK
    with pytest.raises(CommandError):
        other.execute_dict({"command": "import_step", "path": str(tmp_path / "missing.step")})


def test_step_unit_detection():
    mm = "#5=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));"
    inch = mm + "#7=(CONVERSION_BASED_UNIT('INCH',#6)LENGTH_UNIT()NAMED_UNIT(#3));"
    assert detect_step_length_unit(mm) == "mm"
    assert detect_step_length_unit(inch) == "inch"
    assert detect_step_length_unit("#5=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT($,.METRE.));") == "m"
    assert detect_step_length_unit("nothing here") is None


def test_compare_signatures_tolerances():
    a = ShapeSignature(1000.0, 600.0, (0, 0, 0, 10, 10, 10), 1, 6, 12, 8)
    close = ShapeSignature(1000.0000001, 600.0, (0, 0, 0, 10, 10, 10.00001), 1, 6, 14, 8)
    assert compare_signatures(a, close) == ([], ["Number of edges differs: expected 12, got 14."])
    assert compare_signatures(a, close, strict_topology=True)[0] != []
    far = ShapeSignature(1001.0, 600.0, (0, 0, 0, 10, 10, 10.5), 2, 6, 12, 8)
    assert len(compare_signatures(a, far)[0]) == 3
