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
