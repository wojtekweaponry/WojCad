"""GUI smoke test. Skipped if PySide6 is not installed.

Runs the main window headless (Qt "offscreen" platform, 3D viewport replaced
by a placeholder) on the analytic test kernel and drives the Milestone 1
workflow through the same code paths the menus use. It checks the wiring of
the UI, not rendering; the OCCT viewport itself needs a real display and is
verified by hand (see README, "Verifying Milestone 1").
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6", reason="PySide6 is not installed")

from PySide6.QtWidgets import QApplication  # noqa: E402

from forgecad.features.base import FeatureStatus  # noqa: E402
from forgecad.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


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
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (20.0, True))
    win.canvas._selected = {ids[0]}
    win.constrain("dimension")
    win.canvas._selected = {ids[1]}
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (8.0, True))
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
