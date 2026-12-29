# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""3D viewport: OCCT's AIS viewer embedded in a native Qt widget.

This is the only UI module that imports OCP. It receives documents and reads
`feature.result.native` for display; it never creates or modifies geometry.

Mouse: left-drag orbit, middle- or right-drag pan, wheel zoom.
"""
from __future__ import annotations

import ctypes
import logging
import math
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QWidget

log = logging.getLogger(__name__)

BODY_RGB = (0.62, 0.68, 0.74)
STALE_RGB = (0.85, 0.55, 0.30)     # last-good shape of a failed/blocked feature
SKETCH_RGB = (0.10, 0.35, 0.85)
BACKGROUND_RGB = (0.93, 0.94, 0.96)
GRADIENT_TOP = (0.98, 0.99, 1.00)
GRADIENT_BOTTOM = (0.74, 0.79, 0.86)

VIEW_NAMES = ("front", "back", "left", "right", "top", "bottom", "iso")


class NullViewport(QLabel):
    """Stand-in used for headless tests or when the 3D viewer cannot start. Given a
    kernel, it draws a still, shaded picture of the bodies (no picking or orbiting),
    so a machine without working 3D graphics still shows the model."""

    initFailed = Signal(str)
    selectionChanged = Signal(list)   # [(feature_id, Shape)]
    handleDragging = Signal(str, float, bool)    # part, raw value, fine (Shift held)
    handleDragged = Signal(str, float, bool)
    handleClicked = Signal(str)                  # a click without a drag: type the value
    VIEWS = {"iso": (45.0, 35.264), "front": (0.0, 0.0), "back": (180.0, 0.0), "right": (90.0, 0.0),
             "left": (-90.0, 0.0), "top": (0.0, 90.0), "bottom": (0.0, -90.0)}

    def __init__(self, message: str = "3D viewport disabled", parent=None, kernel=None):
        super().__init__(message, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self._kernel = kernel
        self._document = None
        self._triangles = None          # (n, 3, 3) array, or None when not built yet
        self._view = "iso"
        self._handle = None
        self._handle_drag = None        # (part, start ray)
        self._cam = None                # (right, up, towards, scale, cx, cy) of the last picture

    def show_document(self, document) -> None:
        self._document = document
        self._triangles = None           # rebuilt when next painted
        self.update()

    def fit(self) -> None:
        self.update()

    def set_view(self, name: str) -> None:
        if name in self.VIEWS:
            self._view = name
            self.update()

    # ---- drag handle (the still picture is an orthographic view, so rays are exact) ----
    def show_handle(self, handle) -> None:
        self._handle = handle
        self.update()

    def hide_handle(self) -> None:
        self._handle, self._handle_drag = None, None
        self.update()

    def ray_at(self, x: float, y: float):
        """(origin, direction into the screen) in model mm under widget pixel (x, y)."""
        if self._cam is None:
            return None
        right, up, towards, scale, cx, cy = self._cam
        a = cx + (x - self.width() / 2) / scale
        b = cy - (y - self.height() / 2) / scale
        o = right * a + up * b + towards * 1e5
        return tuple(float(c) for c in o), tuple(float(-c) for c in towards)

    def mm_per_pixel(self) -> float:
        return 1.0 / self._cam[3] if self._cam is not None else 1.0

    def mousePressEvent(self, event) -> None:
        if self._handle is None or event.button() != Qt.MouseButton.LeftButton:
            return
        ray = self.ray_at(event.position().x(), event.position().y())
        part = self._handle.hit(ray, 6 * self.mm_per_pixel()) if ray else None
        if part:
            self._handle_drag = (part, ray)

    def mouseMoveEvent(self, event) -> None:
        if self._handle_drag is None:
            return
        part, start = self._handle_drag
        value = self._handle.drag(part, start, self.ray_at(event.position().x(), event.position().y()))
        self.handleDragging.emit(part, value, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def mouseReleaseEvent(self, event) -> None:
        if self._handle_drag is None:
            return
        part, start = self._handle_drag
        self._handle_drag = None
        ray = self.ray_at(event.position().x(), event.position().y())
        if math.dist(ray[0], start[0]) < 3 * self.mm_per_pixel():
            self.handleClicked.emit(part)
            return
        value = self._handle.drag(part, start, ray)
        self.handleDragged.emit(part, value, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def _mesh(self):
        import os
        import tempfile

        import numpy as np
        if self._triangles is not None:
            return self._triangles
        tris = []
        bodies = self._document.valid_bodies() if self._document is not None else []
        if self._kernel is not None and bodies:
            folder = tempfile.mkdtemp(prefix="forgecad-preview-")
            try:
                for i, body in enumerate(bodies):
                    path = os.path.join(folder, f"{i}.stl")
                    self._kernel.export_stl(body.result, path, 0.05, 0.3)
                    with open(path, "rb") as fh:
                        data = fh.read()
                    count = int.from_bytes(data[80:84], "little")
                    if len(data) == 84 + 50 * count:
                        rec = np.frombuffer(data[84:], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)),
                                                                        ("a", "<u2")]), count=count)
                        tris.append(rec["v"].astype(float))
            finally:
                for name in os.listdir(folder):
                    os.remove(os.path.join(folder, name))
                os.rmdir(folder)
        self._triangles = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
        return self._triangles

    def paintEvent(self, event) -> None:
        import math

        import numpy as np
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
        p = QPainter(self)
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0, QColor.fromRgbF(*GRADIENT_TOP))
        grad.setColorAt(1, QColor.fromRgbF(*GRADIENT_BOTTOM))
        p.fillRect(self.rect(), grad)
        try:
            tris = self._mesh()
        except Exception:
            log.warning("Preview could not be drawn", exc_info=True)
            tris = np.zeros((0, 3, 3))
        if not len(tris):
            p.setPen(QColor("#5d6d7e"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
            p.end()
            return
        az, el = (math.radians(a) for a in self.VIEWS[self._view])
        # camera axes: right, up, towards the viewer (Z up in the model)
        towards = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
        right = np.cross(np.array([0.0, 0.0, 1.0]) if abs(el) < 1.5 else np.array([0.0, 1.0, 0.0]), towards)
        right /= np.linalg.norm(right)
        up = np.cross(towards, right)
        pts = tris.reshape(-1, 3)
        u, v, depth = pts @ right, pts @ up, pts @ towards
        span = max(np.ptp(u), np.ptp(v), 1e-9)
        scale = 0.8 * min(self.width(), self.height()) / span
        cx, cy = (u.max() + u.min()) / 2, (v.max() + v.min()) / 2
        self._cam = (right, up, towards, scale, cx, cy)
        sx = (self.width() / 2 + (u - cx) * scale).reshape(-1, 3)
        sy = (self.height() / 2 - (v - cy) * scale).reshape(-1, 3)
        d = depth.reshape(-1, 3).mean(axis=1)
        normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        keep = lengths > 1e-12
        normals[keep] /= lengths[keep, None]
        light = np.array([-0.35, 0.6, 0.72]) @ np.array([right, up, towards])
        light /= np.linalg.norm(light)
        shade = np.clip(0.35 + 0.65 * np.abs(normals @ light), 0, 1)
        facing = normals @ towards > 0
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = np.array([0.62, 0.70, 0.80])
        for i in np.argsort(d):                         # far to near
            if not keep[i] or not facing[i]:
                continue
            c = QColor.fromRgbF(*(base * shade[i]))
            p.setPen(QPen(c, 0.8))
            p.setBrush(c)
            p.drawPolygon(QPolygonF([QPointF(sx[i, k], sy[i, k]) for k in range(3)]))
        if self._handle is not None:
            colours = {"n": "#2e86de", "u": "#e67e22", "v": "#27ae60", "ru": "#8e44ad", "rv": "#8e44ad"}
            for part, pts in self._handle.lines():
                p.setPen(QPen(QColor(colours[part]), 2.5))
                q = [QPointF(self.width() / 2 + (np.dot(pt, right) - cx) * scale,
                             self.height() / 2 - (np.dot(pt, up) - cy) * scale) for pt in pts]
                p.drawPolyline(QPolygonF(q))
        p.end()

    def set_orthographic(self, enabled: bool) -> None: ...
    def set_grid(self, enabled: bool) -> None: ...
    def set_pick_mode(self, mode: str) -> None: ...
    def clear_selection(self) -> None: ...


def _native_handle_capsule(win_id: int):
    """OCP expects a native window handle as a PyCapsule; PySide6 gives an int."""
    new = ctypes.pythonapi.PyCapsule_New
    new.restype = ctypes.py_object
    new.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return new(int(win_id), None, None)


class OcctViewport(QWidget):
    """Click picks faces/edges of bodies (Shift adds/removes); drag orbits."""

    initFailed = Signal(str)
    selectionChanged = Signal(list)   # [(feature_id, Shape)]
    handleDragging = Signal(str, float, bool)    # part, raw value, fine (Shift held)
    handleDragged = Signal(str, float, bool)
    handleClicked = Signal(str)                  # a click without a drag: type the value

    def __init__(self, parent=None):
        super().__init__(parent)
        # OCCT renders straight into this widget's native window.
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(200, 150)
        self._ready = False
        self._failed = False
        self._document = None
        self._presentations: list = []
        self._had_content = False
        self._orthographic = True
        self._grid = True
        self._drag_button = None
        self._handle = None
        self._handle_ais: list = []
        self._handle_drag = None        # (part, start ray)
        self._last = (0, 0)
        self._press = (0, 0)
        self._owner: dict = {}            # presentation -> feature id
        self._pick_mode = "both"          # "faces" | "edges" | "both"

    def paintEngine(self):  # Qt must not paint over the OpenGL surface
        return None

    # --- OCCT viewer set-up ------------------------------------------------
    def _init_viewer(self) -> None:
        from OCP.AIS import AIS_InteractiveContext
        from OCP.Aspect import Aspect_DisplayConnection, Aspect_TypeOfTriedronPosition
        from OCP.OpenGl import OpenGl_GraphicDriver
        from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
        from OCP.V3d import V3d_Viewer

        self._connection = Aspect_DisplayConnection()
        self._driver = OpenGl_GraphicDriver(self._connection)
        self._viewer = V3d_Viewer(self._driver)
        self._view = self._viewer.CreateView()
        self._context = AIS_InteractiveContext(self._viewer)

        win_id = int(self.winId())
        if sys.platform == "win32":
            from OCP.WNT import WNT_Window
            self._window = WNT_Window(_native_handle_capsule(win_id))
        elif sys.platform == "darwin":
            from OCP.Cocoa import Cocoa_Window
            self._window = Cocoa_Window(_native_handle_capsule(win_id))
        else:
            from OCP.Xw import Xw_Window
            self._window = Xw_Window(self._connection, win_id)
        self._view.SetWindow(self._window)
        if not self._window.IsMapped():
            self._window.Map()

        self._viewer.SetDefaultLights()
        self._viewer.SetLightOn()
        self._view.SetBackgroundColor(
            Quantity_Color(*BACKGROUND_RGB, Quantity_TypeOfColor.Quantity_TOC_RGB))
        try:                                    # soft top-to-bottom gradient behind the model
            from OCP.Aspect import Aspect_GradientFillMethod
            self._view.SetBgGradientColors(
                Quantity_Color(*GRADIENT_TOP, Quantity_TypeOfColor.Quantity_TOC_RGB),
                Quantity_Color(*GRADIENT_BOTTOM, Quantity_TypeOfColor.Quantity_TOC_RGB),
                Aspect_GradientFillMethod.Aspect_GradientFillMethod_Vertical, False)
        except Exception:
            log.warning("Gradient background not available", exc_info=True)
        self._view.TriedronDisplay(Aspect_TypeOfTriedronPosition.Aspect_TOTP_LEFT_LOWER,
                                   Quantity_Color(0.1, 0.1, 0.1, Quantity_TypeOfColor.Quantity_TOC_RGB), 0.1)
        self._cube = None
        try:                                    # orientation cube, top right; click a face to look at it
            from OCP.AIS import AIS_ViewCube
            from OCP.Graphic3d import Graphic3d_TransformModeFlags, Graphic3d_TransformPers, Graphic3d_Vec2i
            cube = AIS_ViewCube()
            cube.SetSize(48)
            cube.SetFontHeight(11)
            cube.SetBoxColor(Quantity_Color(0.80, 0.85, 0.90, Quantity_TypeOfColor.Quantity_TOC_RGB))
            cube.SetTransformPersistence(Graphic3d_TransformPers(
                Graphic3d_TransformModeFlags.Graphic3d_TMF_TriedronPers,
                Aspect_TypeOfTriedronPosition.Aspect_TOTP_RIGHT_UPPER, Graphic3d_Vec2i(80, 80)))
            self._context.Display(cube, False)
            self._cube = cube
        except Exception:
            log.warning("View cube not available", exc_info=True)
        self._context.SetDisplayMode(1, False)                      # 1 = shaded
        self._context.DefaultDrawer().SetFaceBoundaryDraw(True)     # show edges on shaded solids
        self._ready = True
        self._apply_projection()
        self._apply_grid()
        self.set_view("iso")
        if self._document is not None:
            self.show_document(self._document)

    def paintEvent(self, event) -> None:
        if self._failed:
            return
        if not self._ready:
            try:
                self._init_viewer()
            except Exception as exc:
                self._failed = True
                log.exception("3D viewport initialisation failed")
                self.initFailed.emit(
                    "The 3D viewport could not start "
                    f"({type(exc).__name__}: {exc}). Modeling, saving and export still work. "
                    "Check that the graphics driver supports OpenGL; on Linux, run under X11.")
                return
        self._view.Redraw()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._ready:
            self._view.MustBeResized()

    # --- public API (same as NullViewport) --------------------------------
    def show_document(self, document) -> None:
        self._document = document
        if not self._ready:
            return
        from OCP.AIS import AIS_Shape
        from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor

        self._context.RemoveAll(False)
        self._presentations = []
        self._owner = {}
        self.selectionChanged.emit([])
        current = {f.id for f in document.bodies()}
        for feature in document.features:
            if feature.result is None or (feature.produces_body and feature.id not in current):
                continue
            if feature.produces_body:
                rgb = STALE_RGB if feature.result_is_stale else BODY_RGB
                own = document.properties.get("colours", {}).get(feature.id)
                if own and not feature.result_is_stale:
                    rgb = tuple(int(own[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
            else:
                rgb = SKETCH_RGB
            presentation = AIS_Shape(feature.result.native)
            presentation.SetColor(Quantity_Color(*rgb, Quantity_TypeOfColor.Quantity_TOC_RGB))
            self._context.Display(presentation, False)
            self._presentations.append(presentation)   # keep Python references alive
            if feature.produces_body and not feature.result_is_stale:
                self._owner[id(presentation)] = (presentation, feature.id)
                self._activate_modes(presentation)
        has_content = bool(self._presentations)
        if has_content and not self._had_content:
            self._view.FitAll(0.1, False)
            self._view.ZFitAll()
        self._had_content = has_content
        self._handle_ais = []                     # RemoveAll took them away
        if self._handle is not None:
            self.show_handle(self._handle)
        self._view.Redraw()

    def _activate_modes(self, presentation) -> None:
        from OCP.AIS import AIS_Shape
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
        self._context.Deactivate(presentation)
        if self._pick_mode in ("faces", "both"):
            self._context.Activate(presentation, AIS_Shape.SelectionMode_s(TopAbs_FACE))
        if self._pick_mode in ("edges", "both"):
            self._context.Activate(presentation, AIS_Shape.SelectionMode_s(TopAbs_EDGE))

    def set_pick_mode(self, mode: str) -> None:
        self._pick_mode = mode
        if self._ready:
            for presentation, _fid in self._owner.values():
                self._activate_modes(presentation)

    def clear_selection(self) -> None:
        if self._ready:
            self._context.ClearSelected(True)
        self.selectionChanged.emit([])

    def _pick(self, x: int, y: int, add: bool) -> None:
        from OCP.AIS import AIS_SelectionScheme
        from forgecad.kernel.types import Shape
        self._context.MoveTo(x, y, self._view, True)
        if self._cube is not None and self._cube_clicked():
            return
        scheme = AIS_SelectionScheme.AIS_SelectionScheme_XOR if add else AIS_SelectionScheme.AIS_SelectionScheme_Replace
        self._context.SelectDetected(scheme)
        self._context.UpdateCurrentViewer()
        picked = []
        self._context.InitSelected()
        while self._context.MoreSelected():
            if self._context.HasSelectedShape():
                sub = self._context.SelectedShape()
                owner = self._context.SelectedInteractive()
                fid = next((f for p, f in self._owner.values() if p is owner), None)
                if fid is None:   # wrapper identity can differ: find the body containing the item
                    fid = self._body_containing(sub)
                if fid is not None:
                    picked.append((fid, Shape(sub)))
            self._context.NextSelected()
        self.selectionChanged.emit(picked)

    def _cube_clicked(self) -> bool:
        """A click on the orientation cube turns the view to the face, edge or corner clicked."""
        try:
            from OCP.AIS import AIS_ViewCube, AIS_ViewCubeOwner
            if not self._context.HasDetected() or not isinstance(self._context.DetectedInteractive(), AIS_ViewCube):
                return False
            owner = self._context.DetectedOwner()
            if not isinstance(owner, AIS_ViewCubeOwner):
                owner = AIS_ViewCubeOwner.DownCast_s(owner)
            self._view.SetProj(owner.MainOrientation())
            self.fit()
            return True
        except Exception:
            log.warning("View cube click not handled", exc_info=True)
            return False

    def _body_containing(self, sub):
        from OCP.TopExp import TopExp
        from OCP.TopTools import TopTools_IndexedMapOfShape
        for presentation, fid in self._owner.values():
            found = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(presentation.Shape(), sub.ShapeType(), found)
            if found.Contains(sub):
                return fid
        return None

    def fit(self) -> None:
        if self._ready:
            self._view.FitAll(0.1, False)
            self._view.ZFitAll()
            self._view.Redraw()

    def set_view(self, name: str) -> None:
        if not self._ready:
            return
        from OCP.V3d import V3d_TypeOfOrientation as O
        directions = {"front": O.V3d_Yneg, "back": O.V3d_Ypos, "left": O.V3d_Xneg, "right": O.V3d_Xpos,
                      "top": O.V3d_Zpos, "bottom": O.V3d_Zneg, "iso": O.V3d_XposYnegZpos}
        self._view.SetProj(directions[name])
        self.fit()

    def set_orthographic(self, enabled: bool) -> None:
        self._orthographic = enabled
        if self._ready:
            self._apply_projection()
            self._view.Redraw()

    def set_grid(self, enabled: bool) -> None:
        self._grid = enabled
        if self._ready:
            self._apply_grid()
            self._view.Redraw()

    def _apply_projection(self) -> None:
        from OCP.Graphic3d import Graphic3d_Camera
        name = "Projection_Orthographic" if self._orthographic else "Projection_Perspective"
        # The nested enum is exposed differently across binding versions.
        value = getattr(Graphic3d_Camera, name, None)
        if value is None:
            value = getattr(Graphic3d_Camera.Projection, name)
        self._view.Camera().SetProjectionType(value)

    def _apply_grid(self) -> None:
        try:
            if self._grid:
                from OCP.Aspect import Aspect_GridDrawMode, Aspect_GridType
                self._viewer.SetRectangularGridValues(0.0, 0.0, 10.0, 10.0, 0.0)
                self._viewer.ActivateGrid(Aspect_GridType.Aspect_GT_Rectangular,
                                          Aspect_GridDrawMode.Aspect_GDM_Lines)
            else:
                self._viewer.DeactivateGrid()
        except Exception:  # the grid is cosmetic; never let it break the viewport
            log.exception("Could not change the viewport grid")

    # --- drag handle (NOT YET CHECKED ON A REAL SCREEN) ---------------------
    def show_handle(self, handle) -> None:
        self.hide_handle()
        self._handle = handle
        if not self._ready:
            return
        try:
            from OCP.AIS import AIS_Shape
            from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakePolygon
            from OCP.gp import gp_Pnt
            from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
            colours = {"n": (0.18, 0.53, 0.87), "u": (0.90, 0.49, 0.13), "v": (0.15, 0.68, 0.38),
                       "ru": (0.56, 0.27, 0.68), "rv": (0.56, 0.27, 0.68)}
            for part, pts in handle.lines():
                if len(pts) == 2:
                    shape = BRepBuilderAPI_MakeEdge(gp_Pnt(*pts[0]), gp_Pnt(*pts[1])).Edge()
                else:
                    poly = BRepBuilderAPI_MakePolygon()
                    for q in pts:
                        poly.Add(gp_Pnt(*q))
                    shape = poly.Wire()
                ais = AIS_Shape(shape)
                ais.SetColor(Quantity_Color(*colours[part], Quantity_TypeOfColor.Quantity_TOC_RGB))
                ais.SetWidth(3.0)
                self._context.Display(ais, False)
                self._context.Deactivate(ais)            # drawn only; hits come from DragHandle.hit
                self._handle_ais.append(ais)
            self._view.Redraw()
        except Exception:
            log.exception("Could not draw the drag handle")

    def hide_handle(self) -> None:
        if self._ready:
            for ais in self._handle_ais:
                self._context.Remove(ais, False)
            if self._handle_ais:
                self._view.Redraw()
        self._handle_ais, self._handle, self._handle_drag = [], None, None

    def ray_at(self, x: int, y: int):
        """(origin, unit direction into the screen) in model mm under device pixel (x, y)."""
        try:
            out = self._view.ConvertWithProj(int(x), int(y), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            px, py, pz, vx, vy, vz = out[-6:]
        except Exception:
            log.exception("Could not turn the mouse position into a ray")
            return None
        n = (vx * vx + vy * vy + vz * vz) ** 0.5 or 1.0
        d = (vx / n, vy / n, vz / n)
        # OCCT's direction points out of the screen towards the viewer in some versions:
        # make it point away from the eye, and start the ray well in front of the model
        eye = self._view.Camera().Eye()
        centre = self._view.Camera().Center()
        look = (centre.X() - eye.X(), centre.Y() - eye.Y(), centre.Z() - eye.Z())
        if d[0] * look[0] + d[1] * look[1] + d[2] * look[2] < 0:
            d = (-d[0], -d[1], -d[2])
        return (px - d[0] * 1e5, py - d[1] * 1e5, pz - d[2] * 1e5), d

    def mm_per_pixel(self) -> float:
        a, b = self.ray_at(0, 0), self.ray_at(10, 0)
        if a is None or b is None:
            return 1.0
        return max(1e-6, sum((p - q) ** 2 for p, q in zip(a[0], b[0])) ** 0.5 / 10)

    # --- navigation -------------------------------------------------------
    def _pixel(self, event) -> tuple[int, int]:
        ratio = self.devicePixelRatioF()
        pos = event.position()
        return int(pos.x() * ratio), int(pos.y() * ratio)

    def mousePressEvent(self, event) -> None:
        if not self._ready:
            return
        if self._handle is not None and event.button() == Qt.MouseButton.LeftButton:
            ray = self.ray_at(*self._pixel(event))
            part = self._handle.hit(ray, 6 * self.mm_per_pixel()) if ray else None
            if part:
                self._handle_drag = (part, ray)
                return
        self._drag_button = event.button()
        self._last = self._pixel(event)
        self._press = self._last
        if self._drag_button == Qt.MouseButton.LeftButton:
            self._view.StartRotation(*self._last)

    def mouseMoveEvent(self, event) -> None:
        if not self._ready:
            return
        if self._handle_drag is not None:
            part, start = self._handle_drag
            ray = self.ray_at(*self._pixel(event))
            if ray:
                self.handleDragging.emit(part, self._handle.drag(part, start, ray),
                                         bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            return
        if self._drag_button is None:          # hover highlight
            x, y = self._pixel(event)
            self._context.MoveTo(x, y, self._view, True)
            return
        x, y = self._pixel(event)
        if self._drag_button == Qt.MouseButton.LeftButton:
            self._view.Rotation(x, y)
        elif self._drag_button in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._view.Pan(x - self._last[0], self._last[1] - y)
        self._last = (x, y)

    def mouseReleaseEvent(self, event) -> None:
        if self._handle_drag is not None:
            part, start = self._handle_drag
            self._handle_drag = None
            ray = self.ray_at(*self._pixel(event))
            if ray and sum((a - b) ** 2 for a, b in zip(ray[0], start[0])) ** 0.5 < 3 * self.mm_per_pixel():
                self.handleClicked.emit(part)
            elif ray:
                self.handleDragged.emit(part, self._handle.drag(part, start, ray),
                                        bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            return
        button, self._drag_button = self._drag_button, None
        if not self._ready or button != Qt.MouseButton.LeftButton:
            return
        x, y = self._pixel(event)
        if abs(x - self._press[0]) + abs(y - self._press[1]) <= 4:     # a click, not an orbit
            try:
                self._pick(x, y, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            except Exception:
                log.exception("Picking failed")

    def wheelEvent(self, event) -> None:
        if self._ready and event.angleDelta().y():
            self._view.SetZoom(1.15 if event.angleDelta().y() > 0 else 1 / 1.15)
