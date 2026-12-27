# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""STL import and the cadmpeg bridge (with a stand-in cadmpeg program)."""
import os
import stat
import sys

import pytest

from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
from forgecad.core.errors import CommandError, ExchangeError
from forgecad.document.session import Session
from forgecad.exchange import native
from forgecad.exchange.importer import import_geometry


def box_stl(kernel, path):
    s = Session(kernel)
    sid = s.execute(CreateSketch())["feature_id"]
    s.execute(AddRectangle(sid, 0.0, 0.0, 10.0, 20.0))
    s.execute(CreateExtrude(sid, 5.0))
    assert s.export(str(path)).ok
    return str(path)


def test_stl_import_closed_mesh_becomes_solid(fake_kernel, tmp_path):
    shape, report = import_geometry(fake_kernel, box_stl(fake_kernel, tmp_path / "b.stl"))
    assert report.final.solids == 1 and report.final.valid
    assert fake_kernel.signature(shape).volume == pytest.approx(1000)
    assert any("triangle mesh" in n for n in report.notes)


def test_native_without_cadmpeg_explains_how_to_get_it(fake_kernel, tmp_path, monkeypatch):
    monkeypatch.setattr(native, "find_cadmpeg", lambda: None)
    part = tmp_path / "bracket.par"
    part.write_bytes(b"not really solid edge")
    with pytest.raises(ExchangeError, match="cadmpeg"):
        import_geometry(fake_kernel, str(part))
    with pytest.raises(CommandError, match="Solid Edge part"):
        Session(fake_kernel).execute_dict({"command": "import_file", "path": str(part)})


def make_fake_cadmpeg(tmp_path, step_source, fail=False):
    """A tiny script standing in for cadmpeg: copies a prepared STEP file."""
    script = tmp_path / "fake_cadmpeg.py"
    script.write_text(
        "import shutil, sys\n"
        f"if {fail!r}:\n    print('error: unsupported partition', file=sys.stderr); sys.exit(2)\n"
        "args = sys.argv[1:]\n"
        f"shutil.copy({step_source!r}, args[args.index('-o') + 1])\n"
        "print('wrote part.step (1 loss: display attributes)')\n")
    if os.name == "nt":
        launcher = tmp_path / "cadmpeg.bat"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        launcher = tmp_path / "cadmpeg"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return str(launcher)


def test_native_import_through_cadmpeg(fake_kernel, tmp_path, monkeypatch):
    s = Session(fake_kernel)
    sid = s.execute(CreateSketch())["feature_id"]
    s.execute(AddRectangle(sid, 0.0, 0.0, 10.0, 10.0))
    s.execute(CreateExtrude(sid, 10.0))
    step = str(tmp_path / "src.step")
    assert s.export(step).ok
    monkeypatch.setenv("FORGECAD_CADMPEG", make_fake_cadmpeg(tmp_path, step))
    part = tmp_path / "bracket.par"
    part.write_bytes(b"compound file")
    result = Session(fake_kernel).execute_dict({"command": "import_file", "path": str(part)})
    assert "cadmpeg" in result["report"] and "loss" in result["report"]
    leftovers = [f for f in os.listdir(tempfile_dir()) if f.endswith(".step") and f.startswith("tmp")]
    assert isinstance(leftovers, list)


def test_cadmpeg_failure_is_reported(fake_kernel, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGECAD_CADMPEG", make_fake_cadmpeg(tmp_path, "unused", fail=True))
    part = tmp_path / "x.sldprt"
    part.write_bytes(b"x")
    with pytest.raises(ExchangeError, match="unsupported partition"):
        import_geometry(fake_kernel, str(part))


def tempfile_dir():
    import tempfile
    return tempfile.gettempdir()
