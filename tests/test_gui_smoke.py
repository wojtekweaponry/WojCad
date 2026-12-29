# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""GUI smoke test. Skipped if PySide6 is not installed.

Runs the main window headless (Qt "offscreen" platform, 3D viewport replaced
by a placeholder) on the analytic test kernel and drives the Milestone 1
workflow through the same code paths the menus use. It checks the wiring of
the UI, not rendering; the OCCT viewport itself needs a real display and is
verified by hand (see README, "Verifying Milestone 1").
"""
import os

import math

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6", reason="PySide6 is not installed")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from forgecad.features.base import FeatureStatus  # noqa: E402
from forgecad.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_unexpected_dialogs(monkeypatch):
    """A modal dialog no test answered would wait forever offscreen: fail instead.
    Tests that drive a dialog patch its exec (or the helper that opens it) themselves."""
    from PySide6.QtWidgets import QDialog

    def refuse(self, *args, **kwargs):
        raise AssertionError(f"Unexpected dialog opened: {type(self).__name__} '{self.windowTitle()}'")
    monkeypatch.setattr(QDialog, "exec", refuse)


def test_milestone_workflow_through_the_window(app, fake_kernel, tmp_path):
    from forgecad.commands.modeling import CreateExtrude, CreateSketch

    win = MainWindow(fake_kernel, use_3d_viewport=False)
    win.show()
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win._enter_sketch(sid)
    assert win.stack.currentWidget() is win.canvas and win.act_rect.isEnabled()

    win.canvas.rectangleDrawn.emit(0.0, 0.0, 40.0, 30.0)
    win.canvas.circleDrawn.emit(20.0, 15.0, 5.0)
    sketch = win.session.document.find(sid).sketch
    assert len(sketch.lines) == 4 and len(sketch.circles) == 1

    win.finish_sketch()
    assert win.stack.currentWidget() is win.viewport and not win.act_rect.isEnabled()

    eid = win.session.execute(CreateExtrude(sketch_id=sid, distance=10.0))["feature_id"]
    assert win.session.document.find(eid).status is FeatureStatus.OK
    assert win.act_export.isEnabled() and win.act_undo.isEnabled()
    assert win.windowTitle().startswith("Untitled*")

    win.tree.populate(win.session.document, eid)
    win.props.show_feature(win.session.document.find(eid))
    win.props._editors["distance"].setValue(20.0)
    win.props._on_apply()
    assert win.session.document.find(eid).distance == 20.0

    path = str(tmp_path / "gui.fcad")
    assert win.session.save(path) == path
    assert not win.windowTitle().startswith("gui*")
    win.open_document(path)
    assert win.session.document.find(eid).status is FeatureStatus.OK

    win.act_undo.trigger()  # nothing to undo in a freshly opened document; must not raise
    win.session.document.dirty = False
    win.close()


def test_errors_become_messages_not_exceptions(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from forgecad.commands.modeling import CreateExtrude

    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    result = win._run(lambda: win.session.execute(CreateExtrude(sketch_id="missing", distance=5.0)))
    assert result is None and shown and "not a sketch" in shown[0]
    assert "Not done" in win.messages.toPlainText()


def test_sketch_tools_through_the_window(app, fake_kernel):
    from forgecad.commands.modeling import CreateSketch

    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win._enter_sketch(sid)
    for tool in ("line", "arc", "polygon", "rectangle", "circle", "select"):
        win.canvas.set_tool(tool)
        assert win._tool_actions[tool].isChecked()
    win.canvas.lineDrawn.emit(0.0, -5.0, 40.0, -5.0)
    win.canvas.arcDrawn.emit(40.0, 0.0, 40.0, -5.0, 40.0, 5.0)
    win.canvas.lineDrawn.emit(40.0, 5.0, 0.0, 5.0)
    win.canvas.arcDrawn.emit(0.0, 0.0, 0.0, 5.0, 0.0, -5.0)
    win.canvas.polygonDrawn.emit(100.0, 0.0, 110.0, 0.0)
    sk = win.session.document.find(sid).sketch
    assert (len(sk.lines), len(sk.arcs)) == (2 + 6, 2)
    corner = sk.find_point(0.0, -5.0)
    win.canvas.pointMoved.emit(corner, 0.0, -6.0)
    assert (sk.points[corner].x, sk.points[corner].y) == (0.0, -6.0)
    win.session.document.dirty = False
    win.close()


def test_autosave_and_recovery_in_the_window(app, fake_kernel, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from forgecad.commands.modeling import CreateSketch
    from forgecad.document.recovery import RecoveryStore
    from forgecad.ui.qt_lock import QtLock

    store = RecoveryStore(str(tmp_path / "rec"), QtLock)
    win = MainWindow(fake_kernel, use_3d_viewport=False, recovery_store=store, autosave_seconds=0)
    assert not win.autosave()                     # nothing unsaved yet
    win.session.execute(CreateSketch())
    assert win.autosave() and not win.autosave()  # second call: nothing new
    assert os.path.isfile(win._slot.document_path)
    win.session.save(str(tmp_path / "a.fcad"))
    win.autosave()
    assert not os.path.exists(win._slot.document_path)   # cleared after save
    win.session.document.dirty = False
    win.close()
    assert [f for f in os.listdir(tmp_path / "rec")] == []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    assert win.offer_recovery() is False          # nothing to recover after a clean close


def test_constraints_through_the_window(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from forgecad.commands.modeling import AddRectangle, CreateSketch

    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win._enter_sketch(sid)
    ids = win.session.execute(AddRectangle(sid, 0.0, 0.0, 10.0, 5.0))["entity_ids"]
    sk = win.session.document.find(sid).sketch
    win.canvas._selected = {sk.lines[ids[0]].p1}
    win.constrain("origin")
    monkeypatch.setattr("forgecad.ui.widgets.ask_length", lambda *a, **k: 20.0)
    win.canvas._selected = {ids[0]}
    win.constrain("dimension")
    win.canvas._selected = {ids[1]}
    monkeypatch.setattr("forgecad.ui.widgets.ask_length", lambda *a, **k: 8.0)
    win.constrain("dimension")
    sk = win.session.document.find(sid).sketch
    assert sk.analysis().state == "full"
    assert "Fully constrained" in win.constraints._status.text()
    assert win.constraints._list.count() == 4 + 3
    win.canvas._selected = {ids[0], ids[2]}
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    win.constrain("parallel")                         # redundant: refused with a message
    assert "already determined" in win.messages.toPlainText()
    win.session.document.dirty = False
    win.close()


def test_cut_revolve_boolean_dialogs(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddCircle, AddRectangle, CreateExtrude, CreateSketch
    from forgecad.ui.dialogs import BooleanDialog, ExtrudeDialog, RevolveDialog

    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    hole = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddCircle(hole, 20.0, 15.0, 5.0))

    monkeypatch.setattr(ExtrudeDialog, "exec", lambda self: 1)
    monkeypatch.setattr(ExtrudeDialog, "value", lambda self: (10.0, False, False, "cut", base))
    win.extrude(hole, operation="cut")
    cut = win.session.document.bodies()[0]
    assert cut.name.startswith("Cut") and cut.signature.volume < 12000

    d = ExtrudeDialog("S", win, [(base, "Extrude1")], "cut")
    assert d.value()[3:] == ("cut", base)
    r = RevolveDialog("S", [("l1", "Line l1")], win, [], "new")
    assert r.value()[0] == "Y" and r.value()[3] == "new"
    b = BooleanDialog([("f1", "A"), ("f2", "B")], win)
    b.tools.item(1).setSelected(True)
    assert b.value() == ("union", "f1", ["f2"])
    win.session.document.dirty = False
    win.close()


def test_fillet_and_pattern_dialogs(app, fake_kernel):
    from forgecad.ui.dialogs import FilletDialog, PatternDialog
    d = FilletDialog([("f2", "Extrude1")], False)
    d.rule.setCurrentIndex(d.rule.findData("at"))
    d.value.setValue(10.0)
    assert d.result() == ("f2", 1.0, {"select": "at", "axis": "Z", "value": 10.0})
    for kind in ("linear", "circular", "mirror"):
        target, options = PatternDialog([("f2", "Extrude1")], kind).result()
        assert target == "f2" and options


def test_hole_and_plane_dialogs(app):
    from forgecad.ui.dialogs import HoleDialog, PlaneDialog
    d = HoleDialog("Sketch2", [("f2", "Extrude1")])
    d.kind.setCurrentIndex(d.kind.findData("counterbore"))
    r = d.result()
    assert r["size"] == "M6" and r["diameter"] == 6.6 and r["counterbore_diameter"] == 11.0
    d.purpose.setCurrentIndex(d.purpose.findData("tapped"))
    assert d.result()["diameter"] == 5.0
    p = PlaneDialog()
    p.offset.setValue(10.0)
    assert p.value() == ("XY", 10.0)


def test_face_rule_dialog(app):
    from forgecad.ui.dialogs import FaceRuleDialog
    d = FaceRuleDialog("Push/pull", [("f2", "Extrude1")], True)
    assert d.result() == ("f2", {"select": "plane", "normal": "Z", "value": 10.0}, 5.0)
    d.rule.setCurrentIndex(1)
    d.value.setValue(3.3)
    assert d.result()[1] == {"select": "cylinder", "radius": 3.3}


def test_picked_faces_drive_direct_edits(app, fake_kernel, monkeypatch):
    """Selection actions turn picked items into commands (picking itself needs a real screen)."""
    from PySide6.QtWidgets import QInputDialog
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape

    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    top = {"select": "plane", "normal": "Z", "value": 10.0, "within": [0, 0, 10, 40, 30, 10]}
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", dict(top)))
    monkeypatch.setattr("forgecad.ui.widgets.ask_length", lambda *a, **k: 5.0)
    win._on_pick([(base, Shape(None))])
    assert "flat face, Z = 10" in win.statusBar().currentMessage()
    win.pushpull_selection()
    pushed = win.session.document.bodies()[0]
    assert pushed.name.startswith("Push/pull") and pushed.signature.volume == 18000
    win._on_pick([(pushed.id, Shape(None))])
    top["value"], top["within"] = 15.0, [0, 0, 15, 40, 30, 15]
    win.sketch_on_selection()
    sketch = win.session.document.find(win._active_sketch)
    assert sketch.plane_name == "custom" and sketch.plane().origin[2] == 15.0
    assert sketch.plane().normal == (0.0, 0.0, 1.0) and len(sketch.sketch.construction) == 4   # face outline
    win.session.document.dirty = False
    win.close()


def test_slot_tool_and_fillet_corner_in_window(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from forgecad.commands.modeling import AddRectangle, CreateSketch
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win._enter_sketch(sid)
    win.canvas.set_tool("slot")
    assert win.act_slot.isChecked()
    win.canvas.slotDrawn.emit(0.0, 0.0, 20.0, 0.0, 6.0)
    ids = win.session.execute(AddRectangle(sid, -20.0, -20.0, 40.0, 20.0))["entity_ids"]
    sk = win.session.document.find(sid).sketch
    assert len(sk.arcs) == 2
    win.canvas._selected = {sk.lines[ids[0]].p1}
    monkeypatch.setattr("forgecad.ui.widgets.ask_length", lambda *a, **k: 3.0)
    win.fillet_corner()
    assert len(win.session.document.find(sid).sketch.arcs) == 3
    win.session.document.dirty = False
    win.close()


def test_variables_panel_and_binding(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 10.0, 10.0))
    eid = win.session.execute(CreateExtrude(sketch_id=sid, distance=5.0))["feature_id"]
    texts = iter([("depth", True), ("12", True), ("depth / 2", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(texts))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (a[3][0], True))
    win.variables.setRequested.emit("", "")
    assert win.session.document.variables == {"depth": "12"}
    assert win.variables._table.rowCount() == 1 and win.variables._table.item(0, 2).text() == "12"
    win._bind_parameter(eid)
    assert win.session.document.bindings[eid] == {"distance": "depth / 2"}
    assert win.session.document.find(eid).result.native["volume"] == pytest.approx(600.0)
    win.session.document.dirty = False
    win.close()


def test_cut_settings_dialog(app):
    from forgecad.ui.dialogs import CutSettingsDialog
    d = CutSettingsDialog()
    d.feed.setValue(4500)
    d.torch_on.setText("m62 p1")
    s = d.settings()
    assert s.feed == 4500 and s.torch_on == "M62 P1"
    s.check()


def test_about_shows_licence(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = {}
    monkeypatch.setattr(QMessageBox, "about", lambda parent, title, text: shown.update(text=text))
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    win.act_about.trigger()
    assert "AGPL-3.0-or-later" in shown["text"] and "github.com" in shown["text"]
    win.close()


def test_pushpull_up_to_selection(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    rules = iter([{"select": "plane", "normal": "Z", "value": 10.0},
                  {"select": "plane", "normal": "Z", "value": 22.0}])
    picks = [(base, Shape("a")), (base, Shape("b"))]
    answers = {}
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: answers.setdefault(id(sub), ("face", next(rules))))
    win._picked = picks
    win.pushpull_up_to_selection()
    body = win.session.document.bodies()[0]
    assert body.name.startswith("Push/pull to face") and body.signature.volume == pytest.approx(40 * 30 * 22)
    win.session.document.dirty = False
    win.close()


def test_hole_info_and_remove_from_one_pick(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "cylinder", "radius": 5.0}))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win._picked = [(base, Shape("wall"))]
    win.feature_info_selection()
    assert said[-1].startswith("Hole: Ø10 mm through")
    win.remove_feature_selection()
    last = win.session.document.features[-1]
    assert last.name.startswith("Remove") and last.params_to_dict()["faces"] == {"select": "cylinder"}
    win.session.document.dirty = False
    win.close()


def test_flat_pattern_from_one_pick(app, fake_kernel, monkeypatch, tmp_path):
    pytest.importorskip("ezdxf")
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 3.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "plane", "normal": "Z", "value": 3.0}))
    monkeypatch.setattr(win, "_value", lambda *a, **k: 0.4)
    monkeypatch.setattr(win, "_dxf_save_path", lambda *a: str(tmp_path / "flat.dxf"))
    shown = []
    monkeypatch.setattr(win, "_dxf_done", shown.append)
    win._picked = [(base, Shape("top"))]
    win.export_flat_pattern_selection()
    assert shown[0]["size"] == pytest.approx((40.0, 30.0)) and (tmp_path / "flat.dxf").exists()
    win.session.document.dirty = False
    win.close()


def test_edit_hole_from_one_pick(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    from forgecad.ui import dialogs
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "cylinder", "radius": 5.0}))
    monkeypatch.setattr(dialogs.EditHoleDialog, "exec", lambda self: 1)
    seen = {}
    real_init = dialogs.EditHoleDialog.__init__

    def spy(self, info, parent=None):
        seen.update(info)
        real_init(self, info, parent)
        self.diameter.setValue(6.0)
    monkeypatch.setattr(dialogs.EditHoleDialog, "__init__", spy)
    win._picked = [(base, Shape("wall"))]
    win.edit_hole_selection()
    assert seen["diameter"] == 10.0
    body = win.session.document.bodies()[0]
    assert body.name.startswith("Edit hole")
    assert body.signature.volume == pytest.approx(12000 + math.pi * 25 * 10 - math.pi * 9 * 10)
    win.session.document.dirty = False
    win.close()


def test_stretch_from_selection(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "plane", "normal": "X", "value": 40.0}))
    answers = iter([15.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(answers))
    win._picked = [(base, Shape("end"))]
    win.stretch_selection()
    body = win.session.document.bodies()[0]
    assert body.name.startswith("Stretch") and body.signature.volume == pytest.approx(55 * 30 * 10)
    win.session.document.dirty = False
    win.close()


def test_resize_round_from_one_pick(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "plane", "normal": [1, 1, 0]}))
    answers = iter([3.0, 1.0])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(answers))
    win._picked = [(base, Shape("chamfer"))]
    win.resize_round_selection()
    body = win.session.document.bodies()[0]
    assert body.name.startswith("Resize chamfer") and body.signature.volume == pytest.approx(12000 - 1.5 * 10)
    win.session.document.dirty = False
    win.close()


def test_edit_cut_from_one_pick(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "plane", "normal": "X", "value": 20.0}))
    answers = iter([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(answers))
    win._picked = [(base, Shape("wall"))]
    win.edit_cut_selection()
    body = win.session.document.bodies()[0]
    assert body.name.startswith("Edit cut") and body.signature.volume == pytest.approx(12000 + 2000 - 22 * 12 * 10)
    win.session.document.dirty = False
    win.close()


def test_select_related_feeds_the_next_action(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "plane", "normal": "X", "value": 40.0}))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (a[3][0], True))
    win._picked = [(base, Shape("end"))]
    win.select_related()
    assert win._picked_rules("face") == (base, {"select": "plane", "normal": "X"})
    win._on_pick([])
    assert win._related is None
    win._picked = [(base, Shape("end"))]
    monkeypatch.setattr(win, "_value", lambda *a, **k: 5.0)
    win.symmetric_pushpull_selection()
    assert win.session.document.features[-1].name.startswith("Symmetric")
    win.session.document.dirty = False
    win.close()


def test_helical_and_thread_actions(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from forgecad.commands.modeling import AddCircle, AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    from forgecad.ui import dialogs
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XZ"))["feature_id"]
    win.session.execute(AddCircle(sid, 10.0, 0.0, 1.0))
    monkeypatch.setattr(dialogs.HelicalSweepDialog, "exec", lambda self: 1)
    win.helical_sweep()
    assert win.session.document.features[-1].type_name == "helical_sweep"
    sid2 = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid2, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid2, 10.0))["feature_id"]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "cylinder", "radius": 5.0}))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("M6  (1 mm pitch)", True))
    win._picked = [(base, Shape("wall"))]
    win.thread_hole_selection()
    last = win.session.document.features[-1]
    assert last.type_name == "thread_hole" and last.size == "M6"
    win.session.document.dirty = False
    win.close()


def test_measure_selection_and_body(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win._picked = []
    win.measure_selection()
    assert "Volume: 12000 mm³" in said[-1] and "Mass: 32.4 g" in said[-1]
    win._picked = [(base, Shape("a")), (base, Shape("b"))]
    win.measure_selection()
    assert said[-1] == "Measure - Together: Distance: 10 mm"
    win.session.document.dirty = False
    win.close()


def test_clean_up_faces_action(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import CreateMergeFaces
    from forgecad.core.errors import CommandError
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    sid = s.execute(CreateSketch(plane="XY"))["feature_id"]
    s.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    box = s.document.find(s.execute(CreateExtrude(sid, 10.0))["feature_id"]).result
    brep = fake_kernel.serialize(Shape({**box.native, "faces": 14, "split_faces": 7}))
    from forgecad.features.base import create_feature
    feature = create_feature("imported_body", s.document.new_feature_id(), "Import", {"brep": brep, "source": "x.step"})
    s.document.add_feature(feature)
    from forgecad.features.engine import recompute
    recompute(s.document, fake_kernel)
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getItem", lambda *a, **k: ("Import", True))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.merge_faces()
    assert said[-1] == "Joined split faces: 7 fewer."
    clean = [b for b in s.document.bodies() if b.type_name == "merge_faces"][0]
    assert clean.type_name == "merge_faces" and clean.result.native["faces"] == 7
    with pytest.raises(CommandError):
        s.execute(CreateMergeFaces(clean.id))
    s.document.dirty = False
    win.close()


def test_choice_parameters_edit_as_lists(app, fake_kernel):
    from PySide6.QtWidgets import QComboBox
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    b = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    cut = s.execute_dict({"command": "create_plane_cut", "target": b, "plane": "XY", "offset": 4.0, "keep": "below"})
    feature = s.document.find(cut["feature_id"])
    win.props.show_feature(feature)
    keep = win.props._editors["keep"]
    assert isinstance(keep, QComboBox) and keep.currentData() == "below"
    edited = []
    win.props.paramsEdited.connect(lambda fid, changed: edited.append(changed))
    keep.setCurrentIndex(keep.findData("above"))
    win.props._on_apply()
    assert edited == [{"keep": "above"}]
    s.document.dirty = False
    win.close()


def test_export_raster_gcode_action(app, fake_kernel, monkeypatch, tmp_path):
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.export_raster_gcode()
    assert "Build a body first" in said[-1]
    calls = []
    monkeypatch.setattr(win.session, "valid_bodies", lambda: [1], raising=False)
    monkeypatch.setattr(win.session.document, "valid_bodies", lambda: [object()])
    monkeypatch.setattr("forgecad.ui.dialogs.RasterDialog.exec", lambda self: 1)
    monkeypatch.setattr("forgecad.ui.main_window.QFileDialog.getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "part"), ""))
    monkeypatch.setattr("forgecad.ui.main_window.QMessageBox.information", lambda *a, **k: None)
    monkeypatch.setattr(win.session, "export_raster_gcode",
                        lambda path, tool, settings: calls.append((path, tool, settings)) or {"summary": "done"})
    win.export_raster_gcode()
    assert calls and calls[0][0].endswith("part.nc") and calls[0][1].kind == "ball" and said[-1] == "done"
    win.session.document.dirty = False
    win.close()


def test_live_rules_menu_feeds_push_pull(app, fake_kernel, monkeypatch):
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    b = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    top = {"select": "plane", "normal": "Z", "value": 10.0}
    monkeypatch.setattr(win, "_picked_rules", lambda want: (b, top))
    monkeypatch.setattr(win, "_value", lambda *a, **k: 2.0)
    monkeypatch.setattr("forgecad.ui.main_window.QMessageBox.warning", lambda *a, **k: None)
    assert win.act_rule_coplanar.isChecked() and not win.act_rule_equal.isChecked()
    win.pushpull_selection()
    pp = [f for f in s.document.features if f.type_name == "push_pull"][-1]
    assert pp.params_to_dict()["rules"] == ["coplanar"] and pp.live_added == 1
    win.act_rule_coplanar.setChecked(False)
    win.act_rule_equal.setChecked(True)
    assert win._live_rules() == ["equal_radius"]
    win.act_rule_equal.setChecked(False)
    s.undo()
    win.pushpull_selection()
    pp = [f for f in s.document.features if f.type_name == "push_pull"][-1]
    assert "rules" not in pp.params_to_dict()
    s.document.dirty = False
    win.close()


def test_rebuild_from_mesh_action(app, fake_kernel, monkeypatch):
    from forgecad.features.base import create_feature
    from forgecad.features.engine import recompute
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    box = s.document.find(s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"])
    brep = fake_kernel.serialize(Shape({**box.result.native, "mesh_features": 3}))
    s.document.add_feature(create_feature("imported_body", s.document.new_feature_id(), "Import",
                                          {"brep": brep, "source": "part.stl"}))
    recompute(s.document, fake_kernel)
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getItem", lambda *a, **k: ("Import", True))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.mesh_to_features()
    assert said[-1] == "Rebuilt: 3 x round R1."
    s.document.dirty = False
    win.close()


def test_driving_dimension_action(app, fake_kernel, monkeypatch):
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    b = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    rules = {"top": {"select": "plane", "normal": "Z", "value": 10.0}, "bottom": {"select": "plane", "normal": "Z", "value": 0.0}}
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", rules[sub.native]))
    win._picked = [(b, Shape("top")), (b, Shape("bottom"))]
    asked = []
    monkeypatch.setattr(win, "_value", lambda title, label, value, low=0: asked.append((label, value)) or 25.0)
    win.dimension_selection()
    assert "now 10 mm" in asked[-1][0] and asked[-1][1] == 10.0
    dim = [f for f in s.document.features if f.type_name == "dimension"][-1]
    assert dim.params_to_dict()["value"] == 25.0 and dim.params_to_dict()["rules"] == ["coplanar"]
    assert dim.result.native["volume"] == pytest.approx(30000.0)
    s.document.dirty = False
    win.close()


def test_arc_trim_extend_tools_in_window(app, fake_kernel):
    from PySide6.QtCore import QPointF
    from forgecad.commands.modeling import AddLine, CreateSketch
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win._enter_sketch(sid)
    for tool in ("arc3", "tangent_arc", "trim", "extend"):
        win.canvas.set_tool(tool)
        assert win._tool_actions[tool].isChecked()
    sk = lambda: win.session.document.find(sid).sketch  # noqa: E731
    # three clicks of the 3-point arc tool make an arc
    win.canvas.set_tool("arc3")
    for pt in ((0.0, 0.0), (10.0, 10.0), (20.0, 0.0)):
        win.canvas._place(pt)
    assert len(sk().arcs) == 1
    # tangent arc: pick the end of a line on screen, then place the end
    lid = win.session.execute(AddLine(sid, 0.0, -20.0, 20.0, -20.0))["entity_ids"][0]
    win.canvas.set_tool("tangent_arc")
    win.canvas._pick_tool(win.canvas._to_screen(19.5, -20.0))
    win.canvas._place((30.0, -10.0))
    assert len(sk().arcs) == 2
    # extend a short line to a wall, then trim the wall's upper part away
    wall = win.session.execute(AddLine(sid, 60.0, -30.0, 60.0, 30.0))["entity_ids"][0]
    stub = win.session.execute(AddLine(sid, 40.0, 5.0, 45.0, 5.0))["entity_ids"][0]
    win.canvas.set_tool("extend")
    win.canvas._pick_tool(win.canvas._to_screen(44.8, 5.0))
    assert max(sk().points[sk().lines[stub].p1].x, sk().points[sk().lines[stub].p2].x) == 60.0
    win.canvas.set_tool("trim")
    win.canvas._pick_tool(win.canvas._to_screen(60.0, 20.0))
    ys = sorted((sk().points[sk().lines[wall].p1].y, sk().points[sk().lines[wall].p2].y))
    assert ys == [-30.0, 5.0]
    assert isinstance(QPointF(), QPointF) and lid in sk().lines
    win.session.document.dirty = False
    win.close()


def test_project_picked_into_open_sketch(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win.session.execute(AddRectangle(sid, 0.0, 0.0, 40.0, 30.0))
    base = win.session.execute(CreateExtrude(sid, 10.0))["feature_id"]
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.project_into_sketch()
    assert "Open a sketch first" in said[-1]
    other = win.session.execute(CreateSketch(plane="XY", offset=10.0))["feature_id"]
    win._enter_sketch(other)
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("edge", {"select": "all"}))
    win._picked = [(base, Shape("e"))]
    win.act_construction_project.setChecked(True)
    win.project_into_sketch()
    sk = win.session.document.find(other).sketch
    assert said[-1] == "Projected 4 curve(s) into the sketch." and len(sk.construction) == 4
    win.session.document.dirty = False
    win.close()


def test_length_boxes_take_units_and_mirror_action(app, fake_kernel, monkeypatch):
    from forgecad.commands.modeling import AddLine, CreateSketch
    from forgecad.ui.widgets import LengthSpinBox
    box = LengthSpinBox()
    box.setDecimals(4)
    box.setRange(-1e6, 1e6)
    box.setSuffix(" mm")
    box.lineEdit().setText('3/8"')
    box.interpretText()
    assert box.value() == pytest.approx(9.525)
    box.lineEdit().setText("10 + 2in")
    box.interpretText()
    assert box.value() == pytest.approx(60.8)
    box.lineEdit().setText("nonsense")
    box.interpretText()
    assert box.value() == pytest.approx(60.8)                 # a bad entry keeps the last value
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    sid = win.session.execute(CreateSketch(plane="XY"))["feature_id"]
    win._enter_sketch(sid)
    axis = win.session.execute(AddLine(sid, 0.0, -5.0, 0.0, 50.0))["entity_ids"][0]
    win.session.document.find(sid).sketch.construction.add(axis)
    half = win.session.execute(AddLine(sid, 0.0, 0.0, 20.0, 10.0))["entity_ids"][0]
    win.canvas._selected = {axis, half}
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.mirror_sketch()
    assert said[-1] == "Mirrored 1 entity." and len(win.session.document.find(sid).sketch.lines) == 3
    # drawing with auto-constrain on gives a nearly horizontal line its constraint
    win.canvas.lineDrawn.emit(0.0, 30.0, 40.0, 30.5)
    assert any(c.type == "horizontal" for c in win.session.document.find(sid).sketch.constraints.values())
    win.session.document.dirty = False
    win.close()


def test_thin_wall_rib_path_pattern_actions(app, fake_kernel, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 0})
    s.execute_dict({"command": "sketch_add_line", "sketch_id": sid, "x1": 40, "y1": 0, "x2": 40, "y2": 30})
    monkeypatch.setattr(win, "_pick_sketch", lambda *a, **k: sid)
    values = iter([2.0, 10.0])
    monkeypatch.setattr(win, "_value", lambda *a, **k: next(values))
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getItem", lambda *a, **k: ("New body", True))
    win.thin_wall()
    wall = [f for f in s.document.features if f.type_name == "thin_extrude"][-1]
    assert wall.params_to_dict()["thickness"] == 2.0 and wall.result is not None
    monkeypatch.setattr(win, "_pick_body", lambda *a: wall.id)
    monkeypatch.setattr(win, "_value", lambda *a, **k: 3.0)
    win.rib()
    rib = [f for f in s.document.features if f.type_name == "rib"][-1]
    assert rib.params_to_dict() == {"sketch": sid, "target": wall.id, "thickness": 3.0}
    monkeypatch.setattr(win, "_pick_body", lambda *a: rib.id)
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getInt", lambda *a, **k: (3, True))
    monkeypatch.setattr(win, "_value", lambda *a, **k: 0.0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    win.path_pattern()
    pat = [f for f in s.document.features if f.type_name == "pattern"][-1]
    assert pat.params_to_dict()["options"] == {"sketch": sid, "count": 3, "spacing": 0.0, "align": True}
    s.document.dirty = False
    win.close()


def test_body_colour_action(app, fake_kernel, monkeypatch):
    from PySide6.QtGui import QColor
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    b = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    monkeypatch.setattr(win, "_pick_body", lambda *a: b)
    monkeypatch.setattr("PySide6.QtWidgets.QColorDialog.getColor", lambda *a, **k: QColor("#3366cc"))
    win.body_colour()
    assert s.document.properties["colours"][b] == "#3366CC"
    s.undo()
    assert b not in s.document.properties.get("colours", {})
    s.document.dirty = False
    win.close()


def test_reference_plane_actions(app, fake_kernel, monkeypatch):
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    b = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win._picked = []
    win.reference_plane("offset")
    assert "pick one flat face" in said[-1]
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", {"select": "plane", "normal": "Z", "value": 10.0}))
    monkeypatch.setattr(win, "_value", lambda *a, **k: 5.0)
    win._picked = [(b, Shape("top"))]
    win.reference_plane("offset")
    plane = [f for f in s.document.features if f.type_name == "ref_plane"][-1]
    assert plane.frame.origin == (0.0, 0.0, 15.0)
    win._picked = [(b, Shape((0.0, 0.0, 0.0))), (b, Shape((1.0, 0.0, 0.0))), (b, Shape((0.0, 1.0, 0.0)))]
    win.reference_plane("points")
    assert [f for f in s.document.features if f.type_name == "ref_plane"][-1].params["p2"] == [1.0, 0.0, 0.0]
    monkeypatch.setattr("forgecad.ui.main_window.QInputDialog.getItem", lambda *a, **k: (plane.name, True))
    win.sketch_on_reference_plane()
    sketch = s.document.find(win._active_sketch)
    assert sketch.ref == plane.id and sketch.plane().origin == (0.0, 0.0, 15.0)
    s.document.dirty = False
    win.close()


def test_relate_faces_actions(app, fake_kernel, monkeypatch):
    from forgecad.kernel.types import Shape
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    b = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    rules = {"a": {"select": "plane", "normal": "Z", "value": 10.0}, "b": {"select": "plane", "normal": "Z", "value": 0.0}}
    monkeypatch.setattr(fake_kernel, "selector_for", lambda sub: ("face", rules[sub.native]))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win._picked = [(b, Shape("a"))]
    win.relate("coplanar")
    assert "Pick two faces" in said[-1]
    win._picked = [(b, Shape("a")), (b, Shape("b"))]
    monkeypatch.setattr(win, "_value", lambda *a, **k: 12.0)
    win.relate("offset")
    rel = [f for f in s.document.features if f.type_name == "relation"][-1]
    assert rel.params_to_dict() == {"target": b, "kind": "offset", "face": rules["a"], "to": rules["b"], "value": 12.0}
    s.document.dirty = False
    win.close()


def test_open_assembly_shows_placed_parts(app, fake_kernel, monkeypatch, tmp_path):
    from forgecad.assembly import Assembly, save_assembly
    from forgecad.document.session import Session
    for name, h in (("base", 10), ("cap", 5)):
        s = Session(fake_kernel)
        sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
        s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
        s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": h})
        s.save(str(tmp_path / f"{name}.fcad"))
    asm = Assembly(path=str(tmp_path / "a.fcasm"))
    asm.add("base", "base.fcad", grounded=True)
    asm.add("cap", "cap.fcad")
    asm.mate("mate", "cap", {"select": "plane", "normal": "Z", "value": 0.0}, "base",
             {"select": "plane", "normal": "Z", "value": 10.0})
    save_assembly(asm, asm.path)
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.open_assembly(asm.path)
    names = [b.name for b in win.session.document.bodies()]
    assert names == ["base", "cap"] and "cap: placed by 1 mate" in said
    cap = win.session.document.bodies()[1]
    assert cap.result.native["bbox"][2] == pytest.approx(10.0)
    win.close()


def test_export_set_dialog_and_again(app, fake_kernel, monkeypatch, tmp_path):
    from forgecad.exchange.publish import PublishSettings
    from forgecad.ui.dialogs import ExportSetDialog
    dialog = ExportSetDialog(PublishSettings(formats=["step", "stl"], keep=4), str(tmp_path))
    dialog.checks["iges"].setChecked(True)
    dialog.on_save.setChecked(True)
    values = dialog.values()
    assert values["formats"] == ["step", "iges", "stl"] and values["on_save"] and values["keep"] == 4
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})
    s.save(str(tmp_path / "p.fcad"))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(ExportSetDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ExportSetDialog, "values", lambda self: {**values, "formats": ["step", "stl"]})
    win.export_set()                                   # first time: asks, remembers, writes
    assert sorted(os.listdir(tmp_path / "p exports")) == ["backups", "p.step", "p.stl"]
    assert said[-1].startswith("Exported and verified 2 of 2 files")
    win.save_document()                                # on_save was ticked: writes the set again
    assert said[-1].startswith("Exported and verified 2 of 2 files")
    win.close()


def test_ribbon_layout_and_sketch_mode(app, fake_kernel):
    from forgecad.ui.icons import DRAW, icon
    win = MainWindow(fake_kernel, use_3d_viewport=False)
    tabs = [win.ribbon.tabText(i) for i in range(win.ribbon.count())]
    assert tabs == ["Home", "Sketch", "Features", "Direct Edit", "Assembly", "Export", "Drawing", "View"]
    shown = win.ribbon.actions_shown()
    for act in (win.act_extrude, win.act_cut, win.act_hole, win.act_sel_pushpull, win.act_asm_insert,
                win.act_asm_center, win.act_export_set, win.act_finish, *win._tool_actions.values(),
                *win._constraint_actions, *win._view_actions):
        assert act in shown, act.text()
    assert all(not icon(name).isNull() for name in DRAW)
    # short labels stay when an action's state changes
    button = next(b for g in win.ribbon.pages["Home"].groups for b in g.buttons if b.defaultAction() is win.act_cut)
    win.act_cut.setEnabled(False)
    win.act_cut.setEnabled(True)
    assert button.text() == "Cut"
    s = win.session
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    win._enter_sketch(sid)
    assert win.ribbon.currentWidget() is win.ribbon.pages["Sketch"] and not win._constraints_dock.isHidden()
    win.finish_sketch()
    assert win.ribbon.currentWidget() is win.ribbon.pages["Home"] and win._constraints_dock.isHidden()
    win.session.document.dirty = False
    win.close()
