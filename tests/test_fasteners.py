# SPDX-License-Identifier: AGPL-3.0-or-later
"""Screws, bolts and nuts from the tables; threads; inserting a part and subtracting it."""

import math

import pytest

from forgecad.core.fasteners import spec, threads_for
from forgecad.core.threads import THREADS, thread
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus


def test_thread_tables():
    assert thread("1/4-20 UNC")["pitch"] == pytest.approx(1.27) and thread("1/4-20 UNC")["major"] == pytest.approx(6.35)
    assert thread("#10-32 UNF")["tap_drill"] == pytest.approx(0.159 * 25.4)
    assert thread("M8x1")["series"] == "metric fine" and thread("M8")["tap_drill"] == pytest.approx(6.75)
    assert len([n for n in THREADS if n.endswith("UNC")]) == 17 and "M36x3" in THREADS
    s = spec("socket_head", "M8", 40)
    assert (s["head_d"], s["head_h"], s["socket"]) == (13.0, 8.0, 6.0) and s["thread_length"] == pytest.approx(22.0)
    assert spec("socket_head", "M8", 20)["thread_length"] == 20        # short screws: threaded all the way
    assert "1/2-13 UNC" in threads_for("hex_nut") and "M2" not in threads_for("hex_head")
    with pytest.raises(KeyError):
        spec("button_head", "1/4-20 UNC", 10)                         # no inch button heads in the table


def _vol(s, k, fid):
    return k.signature(s.document.find(fid).result).volume


def test_screws_and_nuts_from_the_tables_on_occt(occt_kernel):
    s = Session(occt_kernel)
    r = s.execute_dict({"command": "create_fastener", "kind": "socket_head", "thread": "M6", "length": 20.0})
    f = s.document.find(r["feature_id"])
    assert f.status == FeatureStatus.OK, f.message
    bb = occt_kernel.signature(f.result).bbox
    assert bb == pytest.approx((-5, -5, -20, 5, 5, 6), abs=1e-6)
    hex_area = math.sqrt(3) / 2 * 5.0 ** 2
    plain = math.pi * 9 * 20 + math.pi * 25 * 6 - hex_area * 3
    assert plain * 0.995 < occt_kernel.signature(f.result).volume < plain       # less the tip chamfer
    assert f.name.startswith("M6x20")
    assert len(s.document.bodies()) == 1                           # one body; its steps are editable features
    s.undo()
    assert s.document.features == []                               # and the whole screw undoes in one go
    for kind, th, L in (("hex_head", "1/4-20 UNC", 25.4), ("button_head", "M4", 10.0), ("flat_head", "M5", 16.0)):
        t = Session(occt_kernel)
        g = t.document.find(t.execute_dict({"command": "create_fastener", "kind": kind, "thread": th,
                                            "length": L, "x": 30.0})["feature_id"])
        assert g.status == FeatureStatus.OK, (kind, g.message)
        b = occt_kernel.signature(g.result).bbox
        assert b[2] == pytest.approx(-L) and (b[0] + b[3]) / 2 == pytest.approx(30.0)
    n = Session(occt_kernel)
    nut = n.document.find(n.execute_dict({"command": "create_fastener", "kind": "hex_nut", "thread": "M8",
                                          "modeled_thread": True})["feature_id"])
    assert nut.status == FeatureStatus.OK, nut.message
    assert occt_kernel.signature(nut.result).bbox[5] == pytest.approx(6.8)
    with pytest.raises(Exception, match="longer than"):
        Session(occt_kernel).execute_dict({"command": "create_fastener", "kind": "flat_head", "thread": "M10",
                                           "length": 4.0})


def test_modeled_external_thread_on_a_screw_on_occt(occt_kernel):
    s = Session(occt_kernel)
    r = s.execute_dict({"command": "create_fastener", "kind": "socket_head", "thread": "M5", "length": 12.0,
                        "modeled_thread": True})
    f = s.document.find(r["feature_id"])
    assert f.type_name == "thread_shaft" and f.status == FeatureStatus.OK, f.message
    plain = s.document.find(f.target)
    removed = occt_kernel.signature(plain.result).volume - occt_kernel.signature(f.result).volume
    assert removed > 0 and occt_kernel.signature(f.result).bbox[0] == pytest.approx(-4.25)   # head unchanged


def test_insert_a_part_and_subtract_it_keeping_it_on_occt(occt_kernel, tmp_path):
    screw = Session(occt_kernel)
    screw.execute_dict({"command": "create_fastener", "kind": "socket_head", "thread": "M6", "length": 20.0})
    screw.save(str(tmp_path / "screw.fcad"))
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    plate = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    ins = s.execute_dict({"command": "insert_part", "path": str(tmp_path / "screw.fcad"),
                          "dx": 20.0, "dy": 15.0, "dz": 10.0})["feature_id"]
    assert occt_kernel.signature(s.document.find(ins).result).bbox[2] == pytest.approx(-10.0)
    cut = s.execute_dict({"command": "create_boolean", "operation": "subtract", "target": plate, "tools": [ins],
                          "keep_tools": True})["feature_id"]
    assert s.document.find(cut).status == FeatureStatus.OK
    assert _vol(s, occt_kernel, cut) == pytest.approx(40 * 30 * 10 - math.pi * 9 * 10, rel=1e-6)
    assert sorted(b.id for b in s.document.bodies()) == sorted([cut, ins])      # the screw is still there
    with pytest.raises(Exception, match="fcad"):
        s.execute_dict({"command": "insert_part", "path": str(tmp_path / "x.step")})


def test_fastener_dialog_and_actions_in_the_window(occt_kernel, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    from forgecad.ui.dialogs import FastenerDialog
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    d = FastenerDialog("inch")
    assert d.thread.currentText() == "1/4-20 UNC" and "6.350" in d.info.text()
    d.kind.setCurrentIndex(d.kind.findData("hex_nut"))
    assert not d.length.isEnabled()
    win = MainWindow(occt_kernel, use_3d_viewport=False, shortcuts_path=str(tmp_path / "s.json"),
                     claude_settings=str(tmp_path / "c.json"))
    said = []
    monkeypatch.setattr(win, "_say", said.append)

    def accept(dialog):
        dialog.kind.setCurrentIndex(dialog.kind.findData("hex_head"))
        dialog.thread.setCurrentText("M8")
        dialog.length.setValue(30.0)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(FastenerDialog, "exec", accept)
    win.fastener()
    body = win.session.document.bodies()[-1]
    assert occt_kernel.signature(body.result).bbox[2] == pytest.approx(-30.0) and said[-1].startswith("Made M8 x 30")
    # an external thread from the selection, on the screw's shank
    shank = next(f for f in occt_kernel.subshapes(body.result, "face")
                 if occt_kernel.selector_for(f)[1].get("select") == "cylinder")
    win._picked = [(body.id, shank)]
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getItem", lambda *a, **k: (a[3][a[4]], True))
    monkeypatch.setattr(win, "_value", lambda *a, **k: 12.0)
    win.thread_shaft_selection()
    t = win.session.document.features[-1]
    assert t.type_name == "external" or t.type_name == "thread_shaft"
    assert t.size == "M8" and t.status == FeatureStatus.OK, t.message
    # text on the head's flat top, from the selection
    def rule(f):
        try:
            return occt_kernel.selector_for(f)[1]
        except Exception:                  # thread flanks are free-form: not pickable as rules
            return {}
    head_top = next(f for f in occt_kernel.subshapes(t.result, "face")
                    if rule(f).get("normal") == "Z" and rule(f).get("value") == pytest.approx(5.3))
    win._picked = [(t.id, head_top)]
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getText", lambda *a, **k: ("8.8", True))
    monkeypatch.setattr(win, "_value", lambda *a, **k: 2.0 if "height" in a[1] else 0.2)
    win.text_on_face()
    e = win.session.document.features[-1]
    assert e.type_name == "text" and e.text == "8.8"
    assert e.status == FeatureStatus.OK or "No usable font" in e.message, e.message   # headless Windows: no fonts
    win.session.document.dirty = False
    win.close()


def test_inch_hole_sizes_on_occt(occt_kernel):
    from forgecad.features.hole_standards import hole_defaults
    assert hole_defaults("1/4-20 UNC")["diameter"] == pytest.approx(0.266 * 25.4, abs=1e-3)
    assert hole_defaults("1/4-20 UNC", "tapped")["diameter"] == pytest.approx(0.201 * 25.4, abs=1e-3)
    assert hole_defaults("#10-24 UNC")["countersink_angle"] == 82.0
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": 20.0, "cy": 15.0, "radius": 1.0})
    h = s.execute_dict({"command": "create_hole", "sketch_id": top, "target": body, "size": "1/4-20 UNC"})["feature_id"]
    assert [round(x["diameter"], 3) for x in occt_kernel.holes(s.document.find(h).result)] == [6.756]


def test_engraved_and_raised_text_on_occt(occt_kernel):
    from forgecad.core.text_outline import area, outlines
    from forgecad.core.errors import ForgeCadError
    try:
        ring = outlines("O", 10.0)                             # the hole of an "O" is kept, not filled
    except ForgeCadError as exc:                               # Qt's headless mode on Windows has no fonts:
        assert "No usable font" in str(exc)                    # said plainly, never engraved as boxes
        return
    xs = [p[0] for o, _h in ring for p in o]
    ys = [p[1] for o, _h in ring for p in o]
    assert area(ring) < 0.6 * (max(xs) - min(xs)) * (max(ys) - min(ys))      # a filled O would be ~0.785
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 80.0, "y2": 30.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    top = {"select": "plane", "normal": "Z", "value": 10.0}
    cut = s.execute_dict({"command": "create_text", "target": body, "face": top, "text": "FORGE 8",
                          "height": 8.0, "depth": 0.6})["feature_id"]
    f = s.document.find(cut)
    assert f.status == FeatureStatus.OK, f.message
    letters = area(outlines("FORGE 8", 8.0))
    removed = 80 * 30 * 10 - occt_kernel.signature(f.result).volume
    assert removed == pytest.approx(letters * 0.6, rel=1e-3)   # every letter cut 0.6 deep, holes kept
    raised = s.execute_dict({"command": "create_text", "target": cut, "face": {"select": "plane", "normal": "Z",
                             "value": 0.0}, "text": "1/4-20", "height": 5.0, "depth": 0.4,
                             "operation": "add", "angle": 90.0})["feature_id"]
    g = s.document.find(raised)
    assert g.status == FeatureStatus.OK, g.message
    assert occt_kernel.signature(g.result).bbox[2] == pytest.approx(-0.4)     # standing out of the bottom
    s.execute_dict({"command": "set_feature_params", "feature_id": cut, "params": {"text": "ABC"}})
    assert s.document.find(cut).status == FeatureStatus.OK
