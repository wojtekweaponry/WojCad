# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Export sets: several formats at once, each verified, with dated backups."""
import os

import pytest

from forgecad.core.errors import CommandError, ExchangeError
from forgecad.document.session import Session
from forgecad.exchange.publish import PublishSettings, list_backups, publish


def _part(kernel, folder, name="bracket"):
    s = Session(kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})
    s.save(os.path.join(folder, name + ".fcad"))
    return s


def test_export_set_writes_all_formats_verified_and_backs_up_on_occt(occt_kernel, tmp_path):
    s = _part(occt_kernel, str(tmp_path))
    s.execute_dict({"command": "set_export_set", "formats": ["step", "iges", "stl", "3mf", "drawing"], "keep": 2})
    result = s.publish()
    folder = tmp_path / "bracket exports"
    assert result.ok, result.summary()
    names = sorted(os.listdir(folder))
    assert names == ["backups", "bracket.3mf", "bracket.igs", "bracket.step", "bracket.stl",
                     "bracket_drawing.dxf", "bracket_drawing.svg"]
    backup = sorted(os.listdir(result.backup))
    assert "bracket.fcad" in backup and "bracket.step" in backup and "bracket_drawing.svg" in backup
    # the STEP that was written is the part: read it back independently
    from forgecad.exchange.importer import import_geometry
    shape, _ = import_geometry(occt_kernel, str(folder / "bracket.step"))
    assert occt_kernel.signature(shape).volume == pytest.approx(12000.0, rel=1e-6)
    # on every save: change the part, save, and the set follows; only 2 backups kept
    s.execute_dict({"command": "set_export_set", "formats": ["step"], "on_save": True, "keep": 2})
    for height in (12.0, 15.0):
        extrude = [f for f in s.document.features if f.type_name == "extrude"][0]
        s.execute_dict({"command": "set_feature_params", "feature_id": extrude.id, "params": {"distance": height}})
        s.save()
        assert s.last_publish.ok
    assert len(list_backups(str(folder))) == 2
    shape, _ = import_geometry(occt_kernel, str(folder / "bracket.step"))
    assert occt_kernel.signature(shape).volume == pytest.approx(18000.0, rel=1e-6)
    assert not any(n.startswith(".~") for n in os.listdir(folder))


def test_failed_format_keeps_the_previous_file(fake_kernel, tmp_path, monkeypatch):
    s = _part(fake_kernel, str(tmp_path))
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "bracket.igs").write_text("the good old file")
    real = Session.export

    def broken(self, path, fmt=None, **kw):
        if fmt == "iges":
            raise ExchangeError("IGES writer exploded.")
        return real(self, path, fmt=fmt, **kw)
    monkeypatch.setattr(Session, "export", broken)
    result = publish(s, PublishSettings(formats=["step", "iges"], folder=str(folder), backup=False))
    assert not result.ok and "IGES writer exploded" in result.summary()
    assert (folder / "bracket.igs").read_text() == "the good old file"
    assert (folder / "bracket.step").exists()
    assert not any(n.startswith(".~") for n in os.listdir(folder))


def test_export_set_settings_are_checked(fake_kernel, tmp_path):
    s = _part(fake_kernel, str(tmp_path))
    with pytest.raises(CommandError, match="Parasolid"):
        s.execute_dict({"command": "set_export_set", "formats": ["step", "parasolid"]})
    with pytest.raises(CommandError):
        s.execute_dict({"command": "set_export_set", "formats": []})
    s.execute_dict({"command": "set_export_set", "formats": ["stl"], "quality": "coarse"})
    s.bus.undo()
    assert "publish" not in s.document.properties
    unsaved = Session(fake_kernel)
    with pytest.raises(ExchangeError, match="Save the document first"):
        unsaved.publish(PublishSettings())


def test_backup_pruning_leaves_other_folders_alone(fake_kernel, tmp_path):
    s = _part(fake_kernel, str(tmp_path))
    folder = tmp_path / "bracket exports" / "backups"
    folder.mkdir(parents=True)
    (folder / "my notes").mkdir()
    for _ in range(3):
        publish(s, PublishSettings(formats=["step"], keep=1))
    left = sorted(os.listdir(folder))
    assert "my notes" in left and len(left) == 2


def test_batch_export_several_formats_on_occt(occt_kernel, tmp_path, capsys):
    from forgecad.tools.batch_export import main
    src = tmp_path / "src"
    src.mkdir()
    _part(occt_kernel, str(src), "a")
    _part(occt_kernel, str(src), "b")
    assert main([str(src), str(tmp_path / "out"), "--format", "step,iges,stl"]) == 0
    assert sorted(os.listdir(tmp_path / "out")) == ["a.igs", "a.step", "a.stl", "b.igs", "b.step", "b.stl"]
    assert main([str(src), str(tmp_path / "out2"), "--format", "step,parasolid"]) == 2
    assert "Parasolid cannot be written" in capsys.readouterr().out
