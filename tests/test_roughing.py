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
    assert out["levels"] == 7 and out["gouge"] == 0.0 and "Read back and checked" in out["summary"]
    text = open(tmp_path / "rough.nc").read()
    assert "G21" in text and "ramps in at 3 degrees" in text and "by ramp" in out["summary"]


def _pocket_with_slot(kernel):
    """A 40 x 30 x 10 plate with a 30 x 20 pocket 6 deep and, in its floor, a slot 20 x 5, 3 deep."""
    s = Session(kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    for offset, box, depth in ((10.0, (5.0, 5.0, 35.0, 25.0), 6.0), (4.0, (10.0, 12.5, 30.0, 17.5), 3.0)):
        sk = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": offset})["feature_id"]
        s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sk, "x1": box[0], "y1": box[1],
                        "x2": box[2], "y2": box[3]})
        body = s.execute_dict({"command": "create_extrude", "sketch_id": sk, "distance": depth, "operation": "cut",
                               "target": body, "reversed": True})["feature_id"]
    assert kernel.signature(s.document.find(body).result).volume == pytest.approx(12000 - 3600 - 300)
    return s


def _triangles(kernel, s, tmp_path):
    from forgecad.exchange.stl import export_stl, read_stl
    stl = str(tmp_path / "p.stl")
    assert export_stl(kernel, [b.result for b in s.document.valid_bodies()], stl, "fine").ok
    return read_stl(stl)


def test_roughing_enters_by_ramp_or_helix_on_occt(occt_kernel, tmp_path):
    import math
    import numpy as np
    from forgecad.cam.roughing import RoughSettings, check, rough, write_gcode
    from forgecad.cam.surface import Tool, drop_cutter, read_moves
    tris = _triangles(occt_kernel, _part(occt_kernel), tmp_path)
    tool = Tool("flat", 6.0)
    grown = Tool("flat", 7.0)                                   # the cutter with the 0.5 mm allowance round it
    counts = {}
    for entry in ("plunge", "ramp", "helix"):
        st = RoughSettings(stepdown=3.0, stepover=3.0, step=1.0, allowance=0.5, entry=entry)
        levels = rough(tris, tool, st)
        verdict = check(tris, tool, levels, st)
        assert verdict["gouge"] == 0.0 and verdict["left"] <= 3.0 + 1e-6
        assert verdict["deepest_entry"] <= 3.0 + 1e-6          # never down through more than a step-down
        counts[entry] = sum(len(c) for _z, c in levels)
        above = 20.0
        for z, cuts in levels:
            for c in cuts:
                assert c[:, 2].min() >= z - 1e-9 and c[:, 2].max() <= above + 1e-9
                way = c[:np.argmax(c[:, 2] <= z + 1e-9) + 1]     # the moves down to the level
                if entry == "plunge":
                    assert len(way) == 1
                    continue
                assert way[0, 2] == pytest.approx(above)       # starts at the top of the stock left by the level above
                run = np.linalg.norm(np.diff(way[:, :2], axis=0), axis=1)
                fall = -np.diff(way[:, 2])
                assert (fall >= -1e-12).all() and (fall <= run * math.tan(math.radians(3.0)) + 1e-9).all()
            above = z
        every = np.concatenate([c for _z, cuts in levels for c in cuts])
        # checked again here, apart from the module: no point of any move is inside the grown part
        assert (drop_cutter(tris, grown, every[:, :2]) + 0.5 <= every[:, 2] + 1e-9).all()
        out = write_gcode(levels, str(tmp_path / f"{entry}.nc"), tool, st)
        text = open(tmp_path / f"{entry}.nc").read()
        assert len(read_moves(text)) == len(every)
        if entry == "plunge":
            assert "centre-cutting" in text and out["entry_length"] == 0.0 and "straight down" in st.notes[-1]
        else:
            assert out["entry_length"] > 0 and " F300" in text and " F1200" in text
            assert out["minutes"] == pytest.approx(out["length"] / 1200.0 + out["entry_length"] / 300.0)
    assert "by helix" in st.notes[-1] and "by ramp" in st.notes[-1]     # the helix where there is room for it
    assert counts["plunge"] < 76                               # runs a stepover apart are joined at their level
    for bad, why in (({"entry": "spiral"}, "ramp, a helix"), ({"ramp_angle": 60.0}, "ramp angle"),
                     ({"entry": "helix", "helix_diameter": 20.0}, "twice the cutter")):
        with pytest.raises(Exception, match=why):
            rough(tris, tool, RoughSettings(**bad))


def test_rest_roughing_cuts_only_what_the_larger_cutter_left_on_occt(occt_kernel, tmp_path):
    import numpy as np
    from forgecad.cam.roughing import RoughSettings, check, rough
    from forgecad.cam.surface import Tool
    s = _pocket_with_slot(occt_kernel)
    tris = _triangles(occt_kernel, s, tmp_path)
    big, big_st = Tool("flat", 8.0), RoughSettings(stepdown=2.0, stepover=4.0, step=0.5, allowance=0.3)
    small = Tool("flat", 3.0)

    def fine():
        return RoughSettings(stepdown=1.0, stepover=1.5, step=0.5, allowance=0.3)
    first = rough(tris, big, big_st)
    cut = np.concatenate([c for _z, cuts in first for c in cuts])
    in_slot = (cut[:, 0] > 10) & (cut[:, 0] < 30) & (cut[:, 1] > 12.5) & (cut[:, 1] < 17.5) & (cut[:, 2] < 4 - 1e-9)
    assert not in_slot.any()                                   # the 8 mm cutter cannot get into the 5 mm slot
    st = fine()
    rest = rough(tris, small, st, after=(big, big_st))
    verdict = check(tris, small, rest, st, after=(big, big_st))
    assert verdict["gouge"] == 0.0 and verdict["left"] <= 1.0 + 1e-6
    assert verdict["deepest_entry"] <= 1.0 + 0.05 + 1e-6
    pts = np.concatenate([c for _z, cuts in rest for c in cuts])
    whole = rough(tris, small, fine())
    assert len(pts) < 0.5 * sum(len(c) for _z, cuts in whole for c in cuts)
    # it goes down the slot to its floor (z = 1, plus the allowance: the 2 mm level is the last there)
    slot = pts[(pts[:, 0] > 12) & (pts[:, 0] < 28) & (np.abs(pts[:, 1] - 15.0) < 0.75)]
    assert len(slot) and slot[:, 2].min() == pytest.approx(2.0)
    # and along the pocket's corners, but not over the open floor where the 8 mm cutter has been:
    # that cutter stopped at its 6 mm level (the floor is at 4 + 0.3), so above it there is nothing
    # left, and the 5 mm level takes the layer it could not
    floor = pts[(pts[:, 0] > 12) & (pts[:, 0] < 28) & (pts[:, 1] > 8.5) & (pts[:, 1] < 10.0) & (pts[:, 2] < 9.5)]
    corner = pts[(pts[:, 0] < 8.5) & (pts[:, 0] > 5) & (pts[:, 1] < 8.5) & (pts[:, 1] > 5) & (pts[:, 2] < 9.5)]
    assert len(floor) > 0 and set(np.round(floor[:, 2], 6)) == {5.0}
    assert len(corner) > 0 and corner[:, 2].max() >= 8.0 - 1e-9
    assert st.notes[0].startswith("Rest machining after a flat D8 cutter")
    with pytest.raises(Exception, match="smaller cutter"):
        rough(tris, big, RoughSettings(stepdown=2.0, stepover=4.0), after=(small, fine()))
    out = s.export_rough_gcode(str(tmp_path / "rest.nc"), small, fine(), after=(big, big_st))
    assert out["summary"].startswith("3D rest roughing G-code") and "Rest machining after" in out["summary"]
    assert "(Rest machining after a flat D8 cutter" in open(tmp_path / "rest.nc").read()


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
    answers = iter([6.0, 3.0, 3.0, 0.5, 0.0, 3.0, 1.0, 1.5, 0.5, 12.0, 3.0])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(answers))
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getItem", lambda *a, **k: (a[3][1], True))
    monkeypatch.setattr("forgecad.ui.main_window.QFileDialog.getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "w.nc"), ""))
    win.export_rough_gcode()
    assert said[-1].startswith("3D roughing G-code: 7 levels") and os.path.exists(tmp_path / "w.nc")
    assert "by helix" in said[-1] and "helix in at 3 degrees" in open(tmp_path / "w.nc").read()
    win.export_rough_gcode()                                    # again as a rest pass after a 12 mm cutter
    assert said[-1].startswith("3D rest roughing G-code") and "after a flat D12 cutter" in said[-1]
    s.document.dirty = False
    win.close()
