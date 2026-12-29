# SPDX-License-Identifier: AGPL-3.0-or-later
"""The drag handle: its geometry and drag mapping, and dragging it in the window."""

import math
import os

import pytest

from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.ui.handle import DragHandle, model_axis


def _ray_through(point, direction=(0.0, -1.0, 0.0)):
    """A ray looking along `direction` that passes through `point`."""
    return tuple(p - 1000 * d for p, d in zip(point, direction)), direction


def test_handle_hits_and_drags():
    h = DragHandle((0.0, 0.0, 10.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), 20.0)
    assert h.parts() == ["n", "u", "v", "ru", "rv"]
    # looking from the front (along +Y): the normal arrow stands up at x = 0
    assert h.hit(_ray_through((0.2, 0.0, 20.0)), 0.5) == "n"
    assert h.hit(_ray_through((8.0, 0.0, 10.2)), 0.5) == "u"
    assert h.hit(_ray_through((5.0, 0.0, 40.0)), 0.5) is None
    # dragging the normal arrow up by 7.3 mm on the screen
    assert h.drag("n", _ray_through((0, 0, 15)), _ray_through((3, 0, 22.3))) == pytest.approx(7.3)
    assert DragHandle.snap("n", 7.3) == pytest.approx(7.5) and DragHandle.snap("n", 7.3, fine=True) == pytest.approx(7.3)
    assert DragHandle.snap("n", 7.3, inch=True) == pytest.approx(0.635 * 11)
    # the ring about u (the X axis) seen end on, from the right: a quarter turn
    side = (-1.0, 0.0, 0.0)
    k = 12 * math.sqrt(0.5)
    start, end = _ray_through((0, k, 10 + k), side), _ray_through((0, -k, 10 + k), side)   # 45° to 135°
    assert h.hit(start, 0.5) == "ru" and h.drag("ru", start, end) == pytest.approx(90.0)
    assert h.command("ru", 90.0, "b", {"select": "plane"}) == {"command": "create_stretch", "target": "b",
                                                                "faces": {"select": "plane"}, "rx": 90.0}
    assert h.command("n", 2.5, "b", {})["distance"] == 2.5 and h.command("v", 4.0, "b", {})["dy"] == pytest.approx(4.0)
    with pytest.raises(ValueError):
        h.command("n", 0.0, "b", {})
    # a sloped face: no tilt rings (they would not be about a model axis)
    s = 1 / math.sqrt(2)
    sloped = DragHandle((0, 0, 0), (0.0, s, s), (1.0, 0.0, 0.0), 10.0)
    assert sloped.parts() == ["n", "u", "v", "ru"] and model_axis(sloped.v) is None
    assert h.describe("ru", 5.0) == "Tilt +5°"


def test_dragging_the_handle_in_the_window_on_occt(occt_kernel, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    win.resize(1200, 800)
    win.show()
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    s: Session = win.session
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    vp = win.viewport
    vp.set_view("front")
    vp.grab()                                         # paint once: the picture fixes the camera
    top = next(f for f in occt_kernel.subshapes(s.document.find(body).result, "face")
               if occt_kernel.selector_for(f)[1].get("normal") == "Z"
               and occt_kernel.selector_for(f)[1].get("value") == pytest.approx(10.0))
    win.act_drag_handle.setChecked(True)
    win._on_pick([(body, top)])
    h = win._handle_target[2]
    assert h.normal == pytest.approx((0, 0, 1)) and h.centre == pytest.approx((20, 15, 10))
    vp.grab()

    def pixel(p):                                     # model point -> widget pixel in the still view
        right, up, _t, scale, cx, cy = vp._cam
        return QPointF(vp.width() / 2 + (sum(a * b for a, b in zip(p, right)) - cx) * scale,
                       vp.height() / 2 - (sum(a * b for a, b in zip(p, up)) - cy) * scale)

    def mouse(kind, p, buttons=Qt.MouseButton.LeftButton):
        return QMouseEvent(kind, pixel(p), pixel(p), Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
    # grab the blue arrow half way up and drag it 4.8 mm higher: snaps to 5 mm
    up = (20.0, 15.0, 10.0 + 0.5 * h.size)
    vp.mousePressEvent(mouse(QMouseEvent.Type.MouseButtonPress, up))
    moved = (up[0], up[1], up[2] + 4.8)
    vp.mouseMoveEvent(mouse(QMouseEvent.Type.MouseMove, moved))
    assert win.statusBar().currentMessage() == "Push/pull +5 mm"
    vp.mouseReleaseEvent(mouse(QMouseEvent.Type.MouseButtonRelease, moved, Qt.MouseButton.NoButton))
    f = s.document.features[-1]
    assert f.type_name == "push_pull" and f.status == FeatureStatus.OK, f.message
    assert occt_kernel.signature(f.result).bbox[5] == pytest.approx(15.0)
    # the commands the other parts make are ones the kernel carries out
    for part, value in (("u", 3.0), ("ru", 5.0)):
        t = Session(occt_kernel)
        sk = t.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
        t.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sk, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
        b = t.execute_dict({"command": "create_extrude", "sketch_id": sk, "distance": 10.0})["feature_id"]
        g = t.document.find(t.execute_dict(h.command(part, value, b, {"select": "plane", "normal": "Z", "value": 10.0}))
                            ["feature_id"])
        assert g.status == FeatureStatus.OK, (part, g.message)
    s.document.dirty = False
    win.close()


def test_round_handles_and_typed_values_in_the_window_on_occt(occt_kernel, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    win.resize(1200, 800)
    win.show()
    monkeypatch.setattr(win, "_say", lambda *a: None)
    s = win.session
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 30.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": 20.0, "cy": 15.0, "radius": 1.0})
    s.execute_dict({"command": "create_hole", "sketch_id": top, "target": body, "size": "M6"})
    holed = s.document.bodies()[-1]
    vp = win.viewport
    vp.set_view("top")
    vp.grab()
    wall = next(f for f in occt_kernel.subshapes(holed.result, "face")
                if occt_kernel.selector_for(f)[1].get("select") == "cylinder")
    win.act_drag_handle.setChecked(True)
    win._on_pick([(holed.id, wall)])
    h = win._handle_target[2]
    assert h.round_kind == "hole" and h.radius == pytest.approx(3.3) and h.parts() == ["n"]
    vp.grab()

    def pixel(p):
        right, up, _t, scale, cx, cy = vp._cam
        return QPointF(vp.width() / 2 + (sum(a * b for a, b in zip(p, right)) - cx) * scale,
                       vp.height() / 2 - (sum(a * b for a, b in zip(p, up)) - cy) * scale)

    def mouse(kind, p, buttons=Qt.MouseButton.LeftButton):
        return QMouseEvent(kind, pixel(p), pixel(p), Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
    grip = tuple(c + 0.5 * h.size * n for c, n in zip(h.centre, h.normal))
    moved = tuple(g + 1.0 * n for g, n in zip(grip, h.normal))       # 1 mm out: Ø 6.6 -> 8.6
    vp.mousePressEvent(mouse(QMouseEvent.Type.MouseButtonPress, grip))
    vp.mouseMoveEvent(mouse(QMouseEvent.Type.MouseMove, moved))
    assert win.statusBar().currentMessage().startswith("Hole Ø 8.6 mm")
    vp.mouseReleaseEvent(mouse(QMouseEvent.Type.MouseButtonRelease, moved, Qt.MouseButton.NoButton))
    f = s.document.features[-1]
    assert f.type_name == "edit_hole" and f.status == FeatureStatus.OK, f.message
    assert any(abs(hh["diameter"] - 8.6) < 1e-6 for hh in occt_kernel.holes(f.result))
    # a click on the arrow without dragging: type the size
    wall2 = next(x for x in occt_kernel.subshapes(f.result, "face")
                 if occt_kernel.selector_for(x)[1].get("select") == "cylinder")
    win._on_pick([(f.id, wall2)])
    h2 = win._handle_target[2]
    vp.grab()
    monkeypatch.setattr(win, "_value", lambda *a, **k: 10.0)
    grip = tuple(c + 0.5 * h2.size * n for c, n in zip(h2.centre, h2.normal))
    vp.mousePressEvent(mouse(QMouseEvent.Type.MouseButtonPress, grip))
    vp.mouseReleaseEvent(mouse(QMouseEvent.Type.MouseButtonRelease, grip, Qt.MouseButton.NoButton))
    g = s.document.features[-1]
    assert g.type_name == "edit_hole" and any(abs(hh["diameter"] - 10.0) < 1e-6 for hh in occt_kernel.holes(g.result))
    # a fillet: the arrow changes its radius
    s.execute_dict({"command": "create_fillet", "target": g.id, "size": 3.0,
                    "edges": {"select": "parallel", "axis": "Z", "within": [39, 29, -1, 41, 31, 11]}})
    rounded = s.document.bodies()[-1]
    fil = next(x for x in occt_kernel.subshapes(rounded.result, "face")
               if occt_kernel.selector_for(x)[1].get("select") == "cylinder"
               and abs(occt_kernel.selector_for(x)[1].get("radius", 0) - 3.0) < 1e-6)
    win._on_pick([(rounded.id, fil)])
    h3 = win._handle_target[2]
    assert h3.round_kind == "round" and h3.radius == pytest.approx(3.0)
    params = h3.command("n", 1.5, rounded.id, win._handle_target[1])
    r = s.execute_dict(params)
    assert params["command"] == "resize_round" and s.document.find(r["feature_id"]).status == FeatureStatus.OK
    s.document.dirty = False
    win.close()
