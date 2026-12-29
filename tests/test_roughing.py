# SPDX-License-Identifier: AGPL-3.0-or-later
"""3D roughing: step-down levels clear the stock and leave the allowance, never less."""

import os

import pytest

from forgecad.document.session import Session


def _part(kernel):
    s = Session(kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    plate = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": 20.0, "cy": 15.0, "radius": 8.0})
    s.execute_dict({"command": "create_extrude", "sketch_id": top, "distance": 10.0, "operation": "add",
                    "target": plate})
    return s


def test_roughing_levels_allowance_and_gcode_on_occt(occt_kernel, tmp_path):
    from forgecad.cam.roughing import RoughSettings, check, rough
    from forgecad.cam.surface import Tool
    from forgecad.exchange.stl import export_stl, read_stl
    s = _part(occt_kernel)
    stl = str(tmp_path / "p.stl")
    assert export_stl(occt_kernel, [b.result for b in s.document.valid_bodies()], stl, "fine").ok
    tris = read_stl(stl)
    tool = Tool("flat", 6.0)
    st = RoughSettings(stepdown=3.0, stepover=3.0, step=1.0, allowance=0.5)
    levels = rough(tris, tool, st)
    assert [round(z, 6) for z, _c in levels] == [17.0, 14.0, 11.0, 8.0, 5.0, 2.0, 0.0]
    verdict = check(tris, tool, levels, st)
    assert verdict["gouge"] == 0.0                         # never into the 0.5 mm allowance
    assert verdict["left"] <= 3.0 + 1e-6                   # at most a step-down left anywhere
    # over the plate's top (z 10 + 0.5) the 11 mm level is the last: 0.5 mm of stock above the allowance
    z11 = next(c for z, c in levels if abs(z - 11.0) < 1e-9)
    import numpy as np
    pts = np.concatenate(z11)
    over_plate = (pts[:, 0] > 2) & (pts[:, 0] < 8) & (pts[:, 1] > 2) & (pts[:, 1] < 28)
    near_boss = np.hypot(pts[:, 0] - 20, pts[:, 1] - 15) < 8 + 3 + 0.5 - 1e-6
    assert over_plate.any() and not near_boss.any()        # clears over the plate, stays off the boss
    with pytest.raises(Exception, match="stepover is larger"):
        rough(tris, tool, RoughSettings(stepover=8.0))
    out = s.export_rough_gcode(str(tmp_path / "rough.nc"), tool, st)
    assert out["levels"] == 7 and out["gouge"] == 0.0 and "read back and checked" in out["summary"]
    text = open(tmp_path / "rough.nc").read()
    assert "G21" in text and "centre-cutting" in text


def test_roughing_from_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    win = MainWindow(occt_kernel, use_3d_viewport=False, shortcuts_path=str(tmp_path / "s.json"),
                     claude_settings=str(tmp_path / "c.json"))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.session = None or win.session
    s = _part(occt_kernel)
    win._set_session(s)
    answers = iter([6.0, 3.0, 3.0, 0.5])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(answers))
    monkeypatch.setattr("forgecad.ui.main_window.QFileDialog.getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "w.nc"), ""))
    win.export_rough_gcode()
    assert said[-1].startswith("3D roughing G-code: 7 levels") and os.path.exists(tmp_path / "w.nc")
    s.document.dirty = False
    win.close()
