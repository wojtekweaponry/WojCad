# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Assemblies: mates place parts; checked against exact positions."""
import math

import pytest

from forgecad.assembly import Assembly, load_assembly, save_assembly, solve
from forgecad.assembly.model import AssemblyError, export_step, interference
from forgecad.document.session import Session


def _run(s, **kw):
    return s.execute_dict(kw)


def _block(kernel, path, w, d, h):
    s = Session(kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0.0, y1=0.0, x2=w, y2=d)
    body = _run(s, command="create_extrude", sketch_id=sid, distance=h)["feature_id"]
    s.save(str(path))
    return s, body


def _plate_with_hole(kernel, path):
    s, body = _block(kernel, path, 40.0, 30.0, 10.0)
    top = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=top, cx=10.0, cy=10.0, radius=1.0)
    _run(s, command="create_hole", sketch_id=top, target=body, size="M6")
    s.save(str(path))


def _pin(kernel, path):
    """A pin R3.3 x 20 long with a head R6 x 3, standing on its head end at z = 0..3."""
    s = Session(kernel)
    head = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=head, cx=0.0, cy=0.0, radius=6.0)
    h = _run(s, command="create_extrude", sketch_id=head, distance=3.0)["feature_id"]
    shank = _run(s, command="create_sketch", plane="XY", offset=3.0)["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=shank, cx=0.0, cy=0.0, radius=3.3)
    _run(s, command="create_extrude", sketch_id=shank, distance=20.0, operation="add", target=h)
    s.save(str(path))


def test_pin_in_hole_and_block_on_block_on_occt(occt_kernel, tmp_path):
    _plate_with_hole(occt_kernel, tmp_path / "plate.fcad")
    _pin(occt_kernel, tmp_path / "pin.fcad")
    _block(occt_kernel, tmp_path / "block.fcad", 10.0, 10.0, 5.0)
    asm = Assembly(path=str(tmp_path / "jig.fcasm"))
    asm.add("plate", "plate.fcad", grounded=True)
    asm.add("pin", "pin.fcad")
    asm.add("block", "block.fcad")
    hole = {"select": "cylinder", "radius": 3.3}
    asm.mate("axial", "pin", {"select": "cylinder", "radius": 3.3}, "plate", hole)
    # the ring at z = 3 (the head's face toward the shank) sits on the plate's top
    asm.mate("mate", "pin", {"select": "plane", "normal": "Z", "value": 3.0}, "plate",
             {"select": "plane", "normal": "Z", "value": 10.0})
    # the block sits on the plate's top, its sides flush with the plate's far corner
    asm.mate("mate", "block", {"select": "plane", "normal": "Z", "value": 0.0}, "plate",
             {"select": "plane", "normal": "Z", "value": 10.0})
    asm.mate("align", "block", {"select": "plane", "normal": "X", "value": 10.0}, "plate",
             {"select": "plane", "normal": "X", "value": 40.0})
    asm.mate("align", "block", {"select": "plane", "normal": "Y", "value": 10.0}, "plate",
             {"select": "plane", "normal": "Y", "value": 30.0})
    save_assembly(asm, asm.path)
    again = load_assembly(asm.path)
    result = solve(again, occt_kernel)
    assert result["problems"] == [] and result["unplaced"] == []
    bb = {n: occt_kernel.signature(s).bbox for n, s in result["placed"].items()}
    # the pin's shank goes down the hole, its head standing on the top face
    assert bb["pin"] == pytest.approx((4.0, 4.0, -10.0, 16.0, 16.0, 13.0), abs=1e-6)
    assert bb["block"] == pytest.approx((30.0, 20.0, 10.0, 40.0, 30.0, 15.0), abs=1e-6)
    clashes = interference(occt_kernel, result["placed"], tol=1e-3)
    assert clashes == []
    report = export_step(again, occt_kernel, str(tmp_path / "jig.step"))
    assert report.ok and report.reimported.solids == 3
    # a mate that cannot also hold is reported
    again.mate("align", "block", {"select": "plane", "normal": "X", "value": 0.0}, "plate",
               {"select": "plane", "normal": "X", "value": 0.0})
    assert solve(again, occt_kernel)["problems"]


def test_assembly_model_checks(fake_kernel, tmp_path):
    asm = Assembly()
    asm.add("a", "a.fcad", grounded=True)
    with pytest.raises(AssemblyError):
        asm.add("a", "b.fcad")
    with pytest.raises(AssemblyError):
        asm.mate("glue", "a", {"select": "plane", "normal": "Z"}, "a", {"select": "plane", "normal": "Z"})
    with pytest.raises(AssemblyError):
        asm.mate("mate", "a", {"select": "plane", "normal": "Z"}, "nobody", {"select": "plane", "normal": "Z"})
    (tmp_path / "bad.fcasm").write_text('{"format": "something else"}')
    with pytest.raises(AssemblyError):
        load_assembly(str(tmp_path / "bad.fcasm"))
    assert math.isfinite(0.0)


def test_assemble_command_line_on_occt(occt_kernel, tmp_path, capsys):
    from forgecad.tools.assemble import main
    _block(occt_kernel, tmp_path / "base.fcad", 40.0, 30.0, 10.0)
    _block(occt_kernel, tmp_path / "cap.fcad", 40.0, 30.0, 5.0)
    asm = Assembly(path=str(tmp_path / "stack.fcasm"))
    asm.add("base", "base.fcad", grounded=True)
    asm.add("cap", "cap.fcad")
    asm.mate("mate", "cap", {"select": "plane", "normal": "Z", "value": 0.0}, "base",
             {"select": "plane", "normal": "Z", "value": 10.0})
    asm.mate("align", "cap", {"select": "plane", "normal": "X", "value": 0.0}, "base",
             {"select": "plane", "normal": "X", "value": 0.0})
    asm.mate("align", "cap", {"select": "plane", "normal": "Y", "value": 0.0}, "base",
             {"select": "plane", "normal": "Y", "value": 0.0})
    save_assembly(asm, asm.path)
    assert main([asm.path, str(tmp_path / "stack.step")]) == 0
    out = capsys.readouterr().out
    assert "cap: placed by 3 mates" in out and "No interference." in out
    # move the cap down into the base: interference is reported
    asm.mates[0].offset = -2.0
    save_assembly(asm, asm.path)
    main([asm.path])
    assert "INTERFERENCE: base and cap share 2400.000 mm^3" in capsys.readouterr().out


def test_mate_by_picking_faces_in_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    """New assembly from two parts, then three mates made by picking faces, as a user would."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    _block(occt_kernel, tmp_path / "base.fcad", 40.0, 30.0, 10.0)
    _block(occt_kernel, tmp_path / "cap.fcad", 10.0, 10.0, 5.0)
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    monkeypatch.setattr("forgecad.ui.widgets.ask_length", lambda *a, **k: 0.0)
    win.new_assembly([str(tmp_path / "base.fcad"), str(tmp_path / "cap.fcad")], str(tmp_path / "a.fcasm"))
    assert (tmp_path / "a.fcasm").exists()

    def face(name, test):
        fid = next(f for f, n in win._asm_bodies.items() if n == name)
        shape = win._asm_result["placed"][name]
        for f in occt_kernel.subshapes(shape, "face"):
            rule = occt_kernel.selector_for(f)[1]
            if test(rule):
                return fid, f
        raise AssertionError(f"no such face on {name}")

    def plane(normal, value):
        return lambda r: r.get("select") == "plane" and r.get("normal") == normal and r.get("value") == pytest.approx(value)

    # cap's bottom onto base's top: the cap rises to z = 10..15
    win._picked = [face("cap", plane("Z", 0.0)), face("base", plane("Z", 10.0))]
    win.assembly_mate("mate")
    assert occt_kernel.signature(win._asm_result["placed"]["cap"]).bbox[2] == pytest.approx(10.0)
    # now the cap has moved: its faces are picked where they are now, and stored in its own terms
    win._picked = [face("cap", plane("X", 10.0)), face("base", plane("X", 40.0))]
    win.assembly_mate("align")
    win._picked = [face("cap", plane("Y", 10.0)), face("base", plane("Y", 30.0))]
    win.assembly_mate("align")
    bb = occt_kernel.signature(win._asm_result["placed"]["cap"]).bbox
    assert bb == pytest.approx((30.0, 20.0, 10.0, 40.0, 30.0, 15.0), abs=1e-6)
    # it was saved: reopening gives the same placement
    from forgecad.assembly import load_assembly, solve
    again = solve(load_assembly(str(tmp_path / "a.fcasm")), occt_kernel)
    assert occt_kernel.signature(again["placed"]["cap"]).bbox == pytest.approx(bb, abs=1e-6)
    win.remove_last_mate()
    assert len(load_assembly(str(tmp_path / "a.fcasm")).mates) == 2
    win.export_assembly_step(str(tmp_path / "a.step"))
    assert any("verified" in line.lower() for line in said)
    win.close()
