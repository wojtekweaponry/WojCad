# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Import diagnosis and repair policy (on the analytic kernel)."""
import json

import pytest

from forgecad.core.errors import CommandError, ExchangeError
from forgecad.document.session import Session
from forgecad.exchange.importer import import_geometry
from forgecad.features.base import FeatureStatus

BOX = {"volume": 1000.0, "area": 600.0, "bbox": [0, 0, 0, 10, 10, 10], "solids": 1, "faces": 6}


def write_step(path, **overrides):
    """A file the fake kernel reads back as the given shape."""
    native = {**BOX, **overrides}
    path.write_text("ISO-10303-21;\n/* fake */ SI_UNIT(.MILLI.,.METRE.)\n" + json.dumps(native) + "\n")
    return str(path)


def test_clean_solid_is_imported_untouched(fake_kernel, tmp_path):
    shape, report = import_geometry(fake_kernel, write_step(tmp_path / "a.step"))
    assert fake_kernel.heal_calls == 0 and not report.healed and report.after is None
    assert report.final.is_clean_solid and "1 solid(s)" in report.text()


def test_loose_faces_are_sewn_into_a_solid(fake_kernel, tmp_path):
    path = write_step(tmp_path / "a.step", solids=0, free_faces=6, healable=True)
    shape, report = import_geometry(fake_kernel, path)
    assert report.healed and report.final.solids == 1
    assert "Repair pass (kept)" in report.text()


def test_invalid_geometry_repaired_or_rejected(fake_kernel, tmp_path):
    fixable = write_step(tmp_path / "a.step", invalid=True, healable=True)
    assert import_geometry(fake_kernel, fixable)[1].healed
    broken = write_step(tmp_path / "b.step", invalid=True)
    with pytest.raises(ExchangeError, match="could not be repaired"):
        import_geometry(fake_kernel, broken)
    with pytest.raises(ExchangeError):
        import_geometry(fake_kernel, fixable, heal="never")


def test_tolerance_controls_what_sewing_can_close(fake_kernel, tmp_path):
    path = write_step(tmp_path / "a.step", solids=0, shells=1, open_shells=1, healable=True, gap=0.05)
    shape, report = import_geometry(fake_kernel, path, tolerance=0.01)
    assert not report.healed and report.final.solids == 0
    assert any("surfaces" in n for n in report.notes)
    shape, report = import_geometry(fake_kernel, path, tolerance=0.1)
    assert report.healed and report.final.solids == 1


def test_always_policy_runs_on_clean_files(fake_kernel, tmp_path):
    _, report = import_geometry(fake_kernel, write_step(tmp_path / "a.step"), heal="always")
    assert fake_kernel.heal_calls == 1 and report.healed


def test_large_tolerance_is_flagged(fake_kernel, tmp_path):
    _, report = import_geometry(fake_kernel, write_step(tmp_path / "a.step", tolerance=0.2))
    assert any("tolerance" in n for n in report.notes)


@pytest.mark.parametrize("args", [{"heal": "maybe"}, {"tolerance": 0}, {"tolerance": 5.0},
                                  {"tolerance": True}])
def test_import_command_validates_options(fake_kernel, tmp_path, args):
    path = write_step(tmp_path / "a.step")
    with pytest.raises(CommandError):
        Session(fake_kernel).execute_dict({"command": "import_file", "path": path, **args})


def test_import_report_is_kept_with_the_body(fake_kernel, tmp_path):
    path = write_step(tmp_path / "a.step", solids=0, free_faces=6, healable=True)
    s = Session(fake_kernel)
    result = s.execute_dict({"command": "import_file", "path": path})
    assert result["healed"] and "Repair pass" in result["report"]
    feature = s.document.find(result["feature_id"])
    assert feature.status is FeatureStatus.OK and feature.signature.solids == 1
    s.save(str(tmp_path / "doc.fcad"))
    again = Session.open(str(tmp_path / "doc.fcad"), fake_kernel)
    assert "Repair pass" in again.document.find(result["feature_id"]).report
