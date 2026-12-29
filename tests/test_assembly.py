# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Assemblies: mates place parts; checked against exact positions."""
import math

import numpy as np

import pytest

from forgecad.assembly import Assembly, load_assembly, save_assembly, solve
from forgecad.assembly.model import (AssemblyError, export_step, interference, load_parts, part_edge,
                                     relative_placement)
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
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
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


# --- the full set of relationships ---------------------------------------------------------
def _bar(kernel, path, r, length):
    s = Session(kernel)
    sid = _run(s, command="create_sketch", plane="XY")["feature_id"]
    _run(s, command="sketch_add_circle", sketch_id=sid, cx=0.0, cy=0.0, radius=r)
    _run(s, command="create_extrude", sketch_id=sid, distance=length)
    s.save(str(path))


def _parts(kernel, tmp_path):
    _plate_with_hole(kernel, tmp_path / "plate.fcad")
    _pin(kernel, tmp_path / "pin.fcad")
    _block(kernel, tmp_path / "block.fcad", 10.0, 10.0, 5.0)
    _bar(kernel, tmp_path / "bar.fcad", 5.0, 20.0)


def _asm(tmp_path, *names):
    asm = Assembly(path=str(tmp_path / "t.fcasm"))
    asm.add("plate", "plate.fcad", grounded=True)
    for n in names:
        asm.add(n, n.rstrip("0123456789") + ".fcad")
    return asm


def _plane(normal, value):
    return {"select": "plane", "normal": normal, "value": value}


TOP, BOTTOM = _plane("Z", 10.0), _plane("Z", 0.0)


def _bb(kernel, result, name):
    return kernel.signature(result["placed"][name]).bbox


def test_tangent_center_angle_and_lock_on_occt(occt_kernel, tmp_path):
    _parts(occt_kernel, tmp_path)
    asm = _asm(tmp_path, "bar", "bar2", "block", "block2", "pin")
    # a bar standing on the plate, rolled against its +X side
    asm.mate("mate", "bar", BOTTOM, "plate", TOP)
    asm.mate("tangent", "bar", {"select": "cylinder", "radius": 5.0}, "plate", _plane("X", 40.0))
    # a second bar touching the first one from outside
    asm.mate("mate", "bar2", BOTTOM, "plate", TOP)
    asm.mate("tangent", "bar2", {"select": "cylinder", "radius": 5.0}, "bar", {"select": "cylinder", "radius": 5.0})
    # a block centred between the plate's ends, standing on it
    asm.mate("mate", "block", BOTTOM, "plate", TOP)
    asm.mate("center", "block", _plane("X", 0.0), "plate", _plane("X", 0.0), 0.0,
             _plane("X", 10.0), _plane("X", 40.0))
    # a block on the plate turned 30 degrees
    asm.mate("mate", "block2", BOTTOM, "plate", TOP)
    asm.mate("angle", "block2", _plane("X", 10.0), "plate", _plane("X", 40.0), 30.0)
    # the pin centred across the plate's width (its axis on the mid-plane), locked to nothing yet
    asm.mate("axial", "pin", {"select": "cylinder", "radius": 3.3}, "plate", {"select": "cylinder", "radius": 3.3})
    asm.mate("mate", "pin", _plane("Z", 3.0), "plate", TOP)
    result = solve(asm, occt_kernel)
    assert result["problems"] == [] and result["unplaced"] == []
    assert _bb(occt_kernel, result, "bar") == pytest.approx((40.0, -5.0, 10.0, 50.0, 5.0, 30.0), abs=1e-5)
    # the second bar went to the nearest place 10 mm from the first bar's axis
    assert _bb(occt_kernel, result, "bar2") == pytest.approx((30.0, -5.0, 10.0, 40.0, 5.0, 30.0), abs=1e-5)
    b = _bb(occt_kernel, result, "block")
    assert (b[0] + b[3]) / 2 == pytest.approx(20.0, abs=1e-6) and b[2] == pytest.approx(10.0, abs=1e-6)
    R = np.array(asm.component("block2").placement)[:, :3]
    assert R[:, 2] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6)
    assert R[:, 0] @ np.array([1.0, 0.0, 0.0]) == pytest.approx(math.cos(math.radians(30)), abs=1e-6)
    # lock the block to the pin, then lift the pin: the block comes with it
    asm.mate("rigid", "block", {}, "pin", {}, relative=relative_placement(
        asm.component("block").placement, asm.component("pin").placement))
    before = _bb(occt_kernel, result, "block")
    asm.mates = [m for m in asm.mates if not (m.a == "block" and m.kind in ("mate", "center"))]
    asm.mates[[i for i, m in enumerate(asm.mates) if m.a == "pin" and m.kind == "mate"][0]].offset = 4.0
    save_assembly(asm, asm.path)
    again = solve(load_assembly(asm.path), occt_kernel)
    assert again["problems"] == []
    after = _bb(occt_kernel, again, "block")
    assert after == pytest.approx((before[0], before[1], before[2] + 4.0, before[3], before[4], before[5] + 4.0), abs=1e-5)


def test_connect_and_edges_on_occt(occt_kernel, tmp_path):
    _parts(occt_kernel, tmp_path)
    asm = _asm(tmp_path, "block", "pin")
    # the block's bottom front edge (along X) on the plate's top front edge, its bottom on the top
    asm.mate("mate", "block", BOTTOM, "plate", TOP)
    asm.mate("axial", "block", {"select": "parallel", "axis": "X", "within": [-1, -1e-3, -1e-3, 11, 1e-3, 1e-3],
                                "entity": "edge", "curve": "line"},
             "plate", {"select": "parallel", "axis": "X", "within": [-1, -1e-3, 10 - 1e-3, 41, 1e-3, 10 + 1e-3],
                       "entity": "edge", "curve": "line"})
    # the pin: the centre of its head's outer bottom circle onto the plate's far top corner region
    # point (centre of the hole's top rim), and its axis parallel to the hole
    asm.mate("connect", "pin", {"select": "circular", "within": [-6.001, -6.001, -1e-3, 6.001, 6.001, 1e-3],
                                "entity": "edge", "curve": "circle"},
             "plate", {"select": "circular", "within": [6.6, 6.6, 9.999, 13.4, 13.4, 10.001],
                       "entity": "edge", "curve": "circle"})
    asm.mate("parallel", "pin", {"select": "cylinder", "radius": 3.3}, "plate", {"select": "cylinder", "radius": 3.3})
    result = solve(asm, occt_kernel)
    assert result["problems"] == []
    b = _bb(occt_kernel, result, "block")
    assert b[1] == pytest.approx(0.0, abs=1e-6) and b[2] == pytest.approx(10.0, abs=1e-6)
    assert _bb(occt_kernel, result, "pin") == pytest.approx((4.0, 4.0, 10.0, 16.0, 16.0, 33.0), abs=1e-5)
    # picked edges map back into the part's own terms after it moved
    placed = result["placed"]["block"]
    edges = [occt_kernel.edge_geometry(e) for e in occt_kernel.subshapes(placed, "edge")]
    line = next(e for e in edges if e["kind"] == "line" and abs(e["point"][2] - 15.0) < 1e-6
                and abs(e["point"][1] - e["end"][1]) < 1e-9 and abs(e["point"][1] - 10.0) < 1e-6)
    rule = part_edge(asm.component("block").placement, line)
    local = occt_kernel.mate_geometry(load_parts(asm, occt_kernel)["block"], rule)
    assert local["kind"] == "line" and local["point"][2] == pytest.approx(5.0) and local["point"][1] == pytest.approx(10.0)


def test_mate_kinds_are_checked(fake_kernel):
    asm = Assembly()
    asm.add("a", "a.fcad", grounded=True)
    asm.add("b", "b.fcad")
    with pytest.raises(AssemblyError, match="two faces"):
        asm.mate("center", "b", _plane("X", 0.0), "a", _plane("X", 0.0))
    with pytest.raises(AssemblyError):
        asm.mate("rigid", "b", {}, "a", {})
    with pytest.raises(AssemblyError, match="two flat faces"):
        from forgecad.assembly.model import _rows
        _rows("mate", 0.0, {"kind": "axis", "point": (0, 0, 0), "dir": (0, 0, 1)},
              {"kind": "plane", "point": (0, 0, 0), "normal": (0, 0, 1)})


def test_insert_center_edges_and_ground_by_picking_on_occt(occt_kernel, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    _parts(occt_kernel, tmp_path)
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    monkeypatch.setattr("forgecad.ui.widgets.ask_length", lambda *a, **k: 0.0)
    win.new_assembly([str(tmp_path / n) for n in ("plate.fcad", "pin.fcad", "block.fcad")], str(tmp_path / "a.fcasm"))

    def pick(name, kind, test):
        fid = next(f for f, n in win._asm_bodies.items() if n == name)
        for sub in occt_kernel.subshapes(win._asm_result["placed"][name], kind):
            if test(sub):
                return fid, sub
        raise AssertionError(f"nothing like that on {name}")

    def face(name, test):
        return pick(name, "face", lambda f: test(occt_kernel.selector_for(f)[1]))

    def plane(normal, value):
        return lambda r: r.get("normal") == normal and r.get("value") == pytest.approx(value)
    hole = lambda r: r.get("select") == "cylinder" and r.get("radius") == pytest.approx(3.3)   # noqa: E731
    # insert: the pin's shank and shoulder, then the hole and the plate's top
    win._picked = [face("pin", hole), face("pin", plane("Z", 3.0)), face("plate", hole), face("plate", plane("Z", 10.0))]
    win.assembly_mate("insert")
    assert said[-1] == "Insert: pin to plate."
    assert occt_kernel.signature(win._asm_result["placed"]["pin"]).bbox == pytest.approx(
        (4.0, 4.0, -10.0, 16.0, 16.0, 13.0), abs=1e-5)
    # block: bottom on top, then its front bottom edge in line with the plate's front top edge
    win._picked = [face("block", plane("Z", 0.0)), face("plate", plane("Z", 10.0))]
    win.assembly_mate("mate")

    def front_edge(name, z):
        def test(e):
            g = occt_kernel.edge_geometry(e)
            return (g["kind"] == "line" and abs(g["dir"][0]) > 0.99 and abs(g["point"][1]) < 1e-6
                    and abs(g["point"][2] - z) < 1e-6)
        return pick(name, "edge", test)
    win._picked = [front_edge("block", 10.0), front_edge("plate", 10.0)]
    win.assembly_mate("axial")
    # and centred between the plate's ends, picked as the block's two side faces then the plate's
    win._picked = [face("block", lambda r: r.get("normal") == "X" and r.get("value") is not None
                        and abs(r["value"] - occt_kernel.signature(win._asm_result["placed"]["block"]).bbox[0]) < 1e-6),
                   face("block", lambda r: r.get("normal") == "X" and r.get("value") is not None
                        and abs(r["value"] - occt_kernel.signature(win._asm_result["placed"]["block"]).bbox[3]) < 1e-6),
                   face("plate", plane("X", 0.0)), face("plate", plane("X", 40.0))]
    win.assembly_mate("center")
    assert occt_kernel.signature(win._asm_result["placed"]["block"]).bbox == pytest.approx(
        (15.0, 0.0, 10.0, 25.0, 10.0, 15.0), abs=1e-5)
    # ground the block: it is saved as grounded
    win._picked = [face("block", plane("Z", 15.0))]
    win.toggle_ground()
    from forgecad.assembly import load_assembly
    saved = load_assembly(str(tmp_path / "a.fcasm"))
    assert saved.component("block").grounded and len(saved.mates) == 5
    # wrong picks explain what to pick
    win._picked = [face("block", plane("Z", 15.0))]
    win.assembly_mate("tangent")
    assert said[-1].startswith("Pick a round face")
    win.close()


def test_hide_isolate_explode_and_edit_part_on_occt(occt_kernel, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    from forgecad.assembly.model import auto_explode
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    _block(occt_kernel, tmp_path / "base.fcad", 40.0, 30.0, 10.0)
    _block(occt_kernel, tmp_path / "cap.fcad", 40.0, 30.0, 5.0)
    asm = Assembly(path=str(tmp_path / "stack.fcasm"))
    asm.add("base", "base.fcad", grounded=True)
    asm.add("cap", "cap.fcad")
    plane = lambda n, v: {"select": "plane", "normal": n, "value": v}          # noqa: E731
    asm.mate("mate", "cap", plane("Z", 0.0), "base", plane("Z", 10.0))
    asm.mate("align", "cap", plane("X", 0.0), "base", plane("X", 0.0))
    asm.mate("align", "cap", plane("Y", 0.0), "base", plane("Y", 0.0))
    save_assembly(asm, asm.path)
    # auto explode: the cap moves up clear of the base, by the gap
    placed = solve(load_assembly(asm.path), occt_kernel)["placed"]
    a2 = load_assembly(asm.path)
    steps = auto_explode(a2, occt_kernel, placed, "Z", gap=7.0)
    assert steps == [{"parts": ["cap"], "move": [0.0, 0.0, 7.0]}] and a2.explode_offset("cap") == [0.0, 0.0, 7.0]
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.open_assembly(asm.path)
    assert win.assembly_panel.topLevelItemCount() == 2 and not win._assembly_dock.isHidden()
    win.auto_explode("Z")
    cap_body = next(f for f, n in win._asm_bodies.items() if n == "cap")
    bb = occt_kernel.signature(win.session.document.find(cap_body).result).bbox
    assert bb[2] > 10.0 + 1e-6                       # shown lifted
    assert occt_kernel.signature(win._asm_result["placed"]["cap"]).bbox[2] == pytest.approx(10.0)
    win.toggle_exploded()
    assert not win._assembly.exploded
    # hide others: only the cap is shown, the base still solved
    win._asm_panel_action("isolate", ["cap"])
    assert list(win._asm_bodies.values()) == ["cap"] and load_assembly(asm.path).component("base").hidden
    win._asm_panel_action("show_all", [])
    assert sorted(win._asm_bodies.values()) == ["base", "cap"]
    # edit the cap (thicker), go back: the assembly picks up the change
    win.edit_assembly_part("cap")
    assert win.session.document.path.endswith("cap.fcad") and win._return_to_assembly
    ext = next(f for f in win.session.document.features if f.type_name == "extrude")
    win.session.execute_dict({"command": "set_feature_params", "feature_id": ext.id, "params": {"distance": 8.0}})
    win.back_to_assembly()
    cap_body = next(f for f, n in win._asm_bodies.items() if n == "cap")
    assert occt_kernel.signature(win.session.document.find(cap_body).result).bbox[5] == pytest.approx(18.0)
    win.session.document.dirty = False
    win.close()


def test_motion_study_finds_the_collision_on_occt(occt_kernel, tmp_path):
    from forgecad.assembly.motion import drivable_mates, sweep
    _block(occt_kernel, tmp_path / "rail.fcad", 100.0, 20.0, 10.0)
    _block(occt_kernel, tmp_path / "car.fcad", 10.0, 10.0, 10.0)
    s = Session(occt_kernel)                                   # a stop, already at x = 60..70 on the rail
    sid = _run(s, command="create_sketch", plane="XY", offset=10.0)["feature_id"]
    _run(s, command="sketch_add_rectangle", sketch_id=sid, x1=60.0, y1=0.0, x2=70.0, y2=20.0)
    _run(s, command="create_extrude", sketch_id=sid, distance=10.0)
    s.save(str(tmp_path / "stop.fcad"))
    asm = Assembly(path=str(tmp_path / "slide.fcasm"))
    asm.add("rail", "rail.fcad", grounded=True)
    asm.add("stop", "stop.fcad", grounded=True)
    asm.add("car", "car.fcad")
    plane = lambda n, v: {"select": "plane", "normal": n, "value": v}          # noqa: E731
    asm.mate("mate", "car", plane("Z", 0.0), "rail", plane("Z", 10.0))
    asm.mate("align", "car", plane("Y", 0.0), "rail", plane("Y", 0.0))
    slide = asm.mate("align", "car", plane("X", 0.0), "rail", plane("X", 0.0), offset=0.0)
    i = asm.mates.index(slide)
    assert i in drivable_mates(asm)
    # the offset runs along the rail end face's outward normal (-X): -90 slides the car along +X
    out = sweep(asm, occt_kernel, i, 0.0, -90.0, 18)           # every 5 mm
    hits = [v for v, c in zip(out["values"], out["clashes"]) if c]
    assert hits == [-55.0, -60.0, -65.0]                       # touching at 50 and 70 is not a clash
    assert out["first_clash"] == -55.0 and out["clear"] == [(0.0, -50.0), (-70.0, -90.0)]
    assert "First collision at -55 mm: stop and car" in out["summary"]
    assert slide.offset == 0.0                                  # left as it was


def test_motion_study_from_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    _block(occt_kernel, tmp_path / "rail.fcad", 100.0, 20.0, 10.0)
    _block(occt_kernel, tmp_path / "car.fcad", 10.0, 10.0, 10.0)
    asm = Assembly(path=str(tmp_path / "slide.fcasm"))
    asm.add("rail", "rail.fcad", grounded=True)
    asm.add("car", "car.fcad")
    plane = lambda n, v: {"select": "plane", "normal": n, "value": v}          # noqa: E731
    asm.mate("mate", "car", plane("Z", 0.0), "rail", plane("Z", 10.0))
    asm.mate("align", "car", plane("Y", 0.0), "rail", plane("Y", 0.0))
    asm.mate("align", "car", plane("X", 0.0), "rail", plane("X", 0.0))
    save_assembly(asm, asm.path)
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.open_assembly(asm.path)
    out = win.motion_study(choice=2, start=0.0, end=-40.0, steps=4)
    assert out["first_clash"] is None and "No collisions" in said[-1]
    win._motion_timer.stop()                                    # play it by hand
    seen = []
    while win._motion_step():
        car = next(f for f, n in win._asm_bodies.items() if n == "car")
        seen.append(round(occt_kernel.signature(win.session.document.find(car).result).bbox[0], 6))
    assert seen == [0.0, 10.0, 20.0, 30.0, 40.0]
    assert win._assembly.mates[2].offset == 0.0                # back where it was
    win.session.document.dirty = False
    win.close()


def _plane_rule(n, v):
    return {"select": "plane", "normal": n, "value": v}


def _zedge(x, y, h):
    return {"select": "parallel", "axis": "Z", "within": [x - 1e-3, y - 1e-3, -1, x + 1e-3, y + 1e-3, h + 1],
            "entity": "edge", "curve": "line"}


def _geared(kernel, tmp_path):
    """Two square wheels pivoting on the near corners of a base, and a car sliding along it.
    Returns (assembly, turn of wheel 1, turn of wheel 2, the car's slide) as mate indices."""
    _block(kernel, tmp_path / "base.fcad", 100.0, 40.0, 10.0)
    _block(kernel, tmp_path / "w1.fcad", 20.0, 20.0, 5.0)
    _block(kernel, tmp_path / "w2.fcad", 20.0, 20.0, 5.0)
    _block(kernel, tmp_path / "car.fcad", 10.0, 10.0, 10.0)
    asm = Assembly(path=str(tmp_path / "gears.fcasm"))
    asm.add("base", "base.fcad", grounded=True)
    for name in ("w1", "w2", "car"):
        asm.add(name, name + ".fcad")
    turns = []
    for w, x in (("w1", 0.0), ("w2", 100.0)):
        asm.mate("mate", w, _plane_rule("Z", 0.0), "base", _plane_rule("Z", 10.0))
        asm.mate("axial", w, _zedge(0, 0, 5), "base", _zedge(x, 0, 10))
        turns.append(asm.mate("turn", w, _plane_rule("X", 20.0), "base", _plane_rule("X", 100.0), 0.0,
                              face_b2=_zedge(x, 0, 10)))
    asm.mate("mate", "car", _plane_rule("Z", 0.0), "base", _plane_rule("Z", 10.0))
    asm.mate("align", "car", _plane_rule("Y", 10.0), "base", _plane_rule("Y", 40.0))
    slide = asm.mate("align", "car", _plane_rule("X", 0.0), "base", _plane_rule("X", 0.0), -40.0)
    return asm, asm.mates.index(turns[0]), asm.mates.index(turns[1]), asm.mates.index(slide)


def _heading(asm, name):
    R = np.array(asm.component(name).placement)
    assert R[:3, 2] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6)
    return math.degrees(math.atan2(R[1, 0], R[0, 0]))


def test_coupling_rules(fake_kernel):
    asm = Assembly()
    for name in "abcd":
        asm.add(name, name + ".fcad", grounded=name == "a")
    with pytest.raises(AssemblyError, match="axis it turns about"):
        asm.mate("turn", "b", _plane("X", 0.0), "a", _plane("X", 0.0))
    t1 = asm.mate("turn", "b", _plane("X", 0.0), "a", _plane("X", 0.0), 10.0, face_b2=_plane("Z", 0.0))
    t2 = asm.mate("angle", "c", _plane("X", 0.0), "a", _plane("X", 0.0), 20.0)
    sl = asm.mate("align", "d", _plane("X", 0.0), "a", _plane("X", 0.0), 5.0)
    lock = asm.mate("parallel", "d", _plane("Z", 0.0), "a", _plane("Z", 0.0))
    i1, i2, i3, i4 = (asm.mates.index(m) for m in (t1, t2, sl, lock))
    for args, why in ((("belt", i1, i2), "one of"), (("gear", i1, i1), "two different"), (("gear", i1, 99), "Choose"),
                      (("gear", i1, i2), "ratio or the two tooth counts"), (("gear", i3, i2), "driven by an angle"),
                      (("gear", i1, i3), "drives an angle"), (("rack", i1, i2), "with a distance"),
                      (("rack", i1, i3), "pitch diameter"), (("screw", i1, i3), "lead"),
                      (("cam", i1, i4), "distance or an angle")):
        with pytest.raises(AssemblyError, match=why):
            asm.couple(*args)
    with pytest.raises(AssemblyError, match="at least one tooth"):
        asm.couple("gear", i1, i2, teeth=(0, 20))
    with pytest.raises(AssemblyError, match="two points"):
        asm.couple("cam", i1, i3, table=[[0, 0]])
    with pytest.raises(AssemblyError, match="same driver value"):
        asm.couple("cam", i1, i3, table=[[0, 0], [0, 5], [10, 2]])
    with pytest.raises(AssemblyError, match="ends where it starts"):
        asm.couple("cam", i1, i3, table=[[0, 0], [180, 5], [360, 1]])
    gear = asm.couple("gear", i1, i2, teeth=(40, 20))                 # twice as fast, the other way
    assert gear["ratio"] == -2.0 and gear["at"] == [10.0, 20.0] and t2.offset == 20.0
    with pytest.raises(AssemblyError, match="already follows"):
        asm.couple("gear", i1, i2, ratio=1.0)
    with pytest.raises(AssemblyError, match="other way round"):
        asm.couple("gear", i2, i1, ratio=1.0)
    screw = asm.couple("screw", i2, i3, lead=2.0)                     # a chain: turn -> angle -> slide
    assert screw["ratio"] == pytest.approx(2.0 / 360.0)
    t1.offset = 100.0
    assert asm.apply_couplings() == [i2, i3]
    assert t2.offset == pytest.approx(20.0 - 2.0 * 90.0) and sl.offset == pytest.approx(5.0 - 180.0 * 2.0 / 360.0)
    # a cam over a full turn repeats; a shorter table dwells at its ends
    cam = {"kind": "cam", "table": [[0.0, 0.0], [90.0, 5.0], [180.0, 10.0], [360.0, 0.0]], "repeat": 360.0}
    assert [asm.coupled_value(cam, v) for v in (0, 45, 90, 270, 360, 405, -90)] == \
        pytest.approx([0.0, 2.5, 5.0, 5.0, 0.0, 2.5, 5.0])
    cam["repeat"] = None
    assert [asm.coupled_value(cam, v) for v in (-10, 400)] == [0.0, 0.0]
    # limits (stops) on a mate's value
    for args, why in (((99,), "Choose"), ((i4, 0.0, 1.0), "no distance or angle"), ((i3, 5.0, 1.0), "above the highest"),
                      ((i3, float("nan"), None), "must be a number")):
        with pytest.raises(AssemblyError, match=why):
            asm.set_limits(*args)
    asm.set_limits(i3, None, 4.5)
    assert sl.limits == [None, 4.5] and asm.limit_problems() == []          # the slide is at 4 now
    t1.offset = 10.0
    asm.apply_couplings()
    assert asm.limit_problems() == ["The align mate between d and a is at 5 mm, above its limit of 4.5 mm."]
    asm.set_limits(i3)
    assert sl.limits is None and asm.limit_problems() == []
    t1.offset = 100.0
    asm.apply_couplings()
    # removing a mate takes the couplings that used it and renumbers the rest; it can be put back
    extra = asm.mate("align", "d", _plane("Y", 0.0), "a", _plane("Y", 0.0), 1.0)
    asm.couple("rack", i1, asm.mates.index(extra), diameter=-20.0)
    assert asm.couplings[-1]["ratio"] == pytest.approx(-math.pi * 20.0 / 360.0)
    mate, before = asm.remove_mate(i2)
    assert [(c["kind"], c["driver"], c["follower"]) for c in asm.couplings] == [("rack", i1, asm.mates.index(extra))]
    asm.restore_mate(i2, mate, before)
    assert [c["kind"] for c in asm.couplings] == ["gear", "screw", "rack"] and asm.mates[i2] is t2


def test_gear_rack_and_cam_couplings_on_occt(occt_kernel, tmp_path):
    from forgecad.assembly.motion import drivable_mates, sweep
    asm, i1, i2, i3 = _geared(occt_kernel, tmp_path)
    assert solve(asm, occt_kernel)["problems"] == [] and {i1, i2, i3} <= set(drivable_mates(asm))
    asm.couple("gear", i1, i2, teeth=(40, 20))                    # wheel 2: twice as far, the other way
    asm.couple("rack", i1, i3, diameter=-20.0)                    # the car: a 20 mm pinion's travel, toward +X
    t1 = asm.mates[i1]
    sense = None
    for angle in (30.0, 90.0, 180.0, 270.0, 360.0, 450.0, -45.0):      # signed, and past a full turn
        t1.offset = angle
        result = solve(asm, occt_kernel)
        assert result["problems"] == []
        h1, h2 = _heading(asm, "w1"), _heading(asm, "w2")
        if sense is None:
            sense = 1.0 if abs(h1 - angle) < 1e-6 else -1.0       # which way the base edge's axis runs
        wrap = lambda d: (d + 180.0) % 360.0 - 180.0              # noqa: E731
        assert wrap(h1 - sense * angle) == pytest.approx(0.0, abs=1e-5)
        assert wrap(h2 + sense * 2.0 * angle) == pytest.approx(0.0, abs=1e-5)
        assert asm.mates[i2].offset == pytest.approx(-2.0 * angle)
        assert np.array(asm.component("w1").placement)[:, 3] == pytest.approx([0.0, 0.0, 10.0], abs=1e-6)
        assert np.array(asm.component("w2").placement)[:, 3] == pytest.approx([100.0, 0.0, 10.0], abs=1e-6)
        car = np.array(asm.component("car").placement)[:, 3]
        assert car == pytest.approx([40.0 + math.pi * 20.0 * angle / 360.0, 30.0, 10.0], abs=1e-6)
    t1.offset = 0.0
    # the motion study carries the followers along; the car runs off the base's wheel-2 corner
    out = sweep(asm, occt_kernel, i1, 0.0, 360.0, 8)
    assert out["followers"][i2] == pytest.approx([-90.0 * k for k in range(9)])
    assert out["followers"][i3][-1] == pytest.approx(-40.0 - math.pi * 20.0)
    assert "followed from 0 to -720°" in out["summary"] and "followed from -40 to -102.832 mm" in out["summary"]
    assert [m.offset for m in (asm.mates[i1], asm.mates[i2], asm.mates[i3])] == [0.0, 0.0, -40.0]
    with pytest.raises(AssemblyError, match="drive that one instead"):
        sweep(asm, occt_kernel, i2, 0.0, 90.0, 3)
    # saved and read back, the couplings still hold
    save_assembly(asm, asm.path)
    again = load_assembly(asm.path)
    assert [(c["kind"], c["ratio"]) for c in again.couplings] == [(c["kind"], c["ratio"]) for c in asm.couplings]
    again.mates[i1].offset = 90.0
    assert solve(again, occt_kernel)["problems"] == [] and again.mates[i2].offset == pytest.approx(-180.0)
    # a stop on the car's slide: the study shows how far the wheel can turn before it
    asm.set_limits(i3, -80.0, None)
    out = sweep(asm, occt_kernel, i1, 0.0, 360.0, 24)          # every 15 degrees; -80 mm is reached at 229.2
    assert out["clear"] == [(0.0, 225.0)] and out["first_clash"] is None
    assert "From 240° the mates cannot all hold" in out["summary"] and "below its limit of -80 mm" in out["summary"]
    save_assembly(asm, asm.path)
    assert load_assembly(asm.path).mates[i3].limits == [-80.0, None]
    asm.set_limits(i3)
    # a cam instead of the rack: the car rises 20 mm over half a turn and comes back
    asm.couplings.pop()
    asm.couple("cam", i1, i3, table=[[0, -40.0], [180, -60.0], [360, -40.0]])
    out = sweep(asm, occt_kernel, i1, 0.0, 720.0, 8, keep_frames=True)
    assert out["followers"][i3] == pytest.approx([-40.0, -50.0, -60.0, -50.0, -40.0, -50.0, -60.0, -50.0, -40.0])
    xs = [occt_kernel.signature(frame["car"]).bbox[0] for frame in out["frames"]]
    assert xs == pytest.approx([40.0, 50.0, 60.0, 50.0, 40.0, 50.0, 60.0, 50.0, 40.0], abs=1e-5)
    assert all(not p for p in out["problems"])


def test_make_examples_command_line_on_occt(occt_kernel, tmp_path, capsys):
    from forgecad.cam.surface import read_moves
    from forgecad.drafting.model import load_drawing
    from forgecad.drafting.session import DraftSession
    from forgecad.tools.make_examples import main
    out = tmp_path / "examples"
    assert main([str(out)]) == 0
    said = capsys.readouterr().out
    for name in ("plate.fcad", "plate.fcdrw", "plate.pdf", "gears.fcasm", "pocket.fcad", "pocket_rough_8mm.nc",
                 "pocket_rest_3mm.nc"):
        assert (out / name).stat().st_size > 0 and name in said
    asm = load_assembly(str(out / "gears.fcasm"))
    assert [c["kind"] for c in asm.couplings] == ["gear", "rack"] and solve(asm, occt_kernel)["problems"] == []
    ds = DraftSession(occt_kernel, load_drawing(str(out / "plate.fcdrw")))
    assert len(ds.geoms[ds.drawing.sheets[0].views[0].id].hatch) == 2 and ds.detached == 0
    rough, rest = (read_moves((out / n).read_text()) for n in ("pocket_rough_8mm.nc", "pocket_rest_3mm.nc"))
    assert len(rough) > 100 and len(rest) > 100
    assert main(["--help"]) == 2


def test_couple_mates_from_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    asm, i1, i2, i3 = _geared(occt_kernel, tmp_path)
    save_assembly(asm, asm.path)
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.open_assembly(asm.path)
    assert win.couple_mates("gear", i1, i2, "abc") is None and "could not be read" in said[-1]
    assert win.couple_mates("gear", i1, i2, "40:20")["ratio"] == -2.0
    assert "Gear coupling" in said[-1] and "-2° per degree" in said[-1]
    assert win.couple_mates("cam", i1, i3, "0:-40, 180:-60, 360:-40")["repeat"] == 360.0
    assert len(load_assembly(asm.path).couplings) == 2            # saved with the assembly
    out = win.motion_study(choice=i1, start=0.0, end=180.0, steps=2, animate=True)
    assert out["followers"][i3] == pytest.approx([-40.0, -50.0, -60.0])
    win._motion_timer.stop()                                    # play it by hand
    seen = []
    while win._motion_step():
        car = next(f for f, n in win._asm_bodies.items() if n == "car")
        seen.append(round(occt_kernel.signature(win.session.document.find(car).result).bbox[0], 5))
    assert seen == [40.0, 50.0, 60.0]
    assert [win._assembly.mates[i].offset for i in (i1, i2, i3)] == [0.0, 0.0, -40.0]
    win.mate_limits(i1, "one, two")
    assert "comma between them" in said[-1] and win._assembly.mates[i1].limits is None
    win.mate_limits(i1, "-90, 180")
    assert win._assembly.mates[i1].limits == [-90.0, 180.0] and "limits -90 to 180" in said[-1]
    assert load_assembly(asm.path).mates[i1].limits == [-90.0, 180.0]
    win.mate_limits(i1, "")
    assert win._assembly.mates[i1].limits is None and "has no limits" in said[-1]
    win.remove_last_coupling()
    assert [c["kind"] for c in win._assembly.couplings] == ["gear"] and "Removed the cam coupling" in said[-1]
    win.remove_last_mate()                                      # the car's slide: no coupling used it any more
    win.remove_last_mate()
    win.remove_last_mate()
    win.remove_last_mate()                                      # wheel 2's turn: its gear coupling goes too
    assert win._assembly.couplings == [] and "and the coupling that used it" in said[-1]
    assert load_assembly(asm.path).couplings == []
    win.session.document.dirty = False
    win.close()
