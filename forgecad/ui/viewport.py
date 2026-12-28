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
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QWidget

log = logging.getLogger(__name__)

BODY_RGB = (0.62, 0.68, 0.74)
STALE_RGB = (0.85, 0.55, 0.30)     # last-good shape of a failed/blocked feature
SKETCH_RGB = (0.10, 0.35, 0.85)
BACKGROUND_RGB = (0.93, 0.94, 0.96)

VIEW_NAMES = ("front", "back", "left", "right", "top", "bottom", "iso")


class NullViewport(QLabel):
    """Stand-in used for headless tests or when the 3D viewer cannot start."""

    initFailed = Signal(str)
    selectionChanged = Signal(list)   # [(feature_id, Shape)]

    def __init__(self, message: str = "3D viewport disabled", parent=None):
        super().__init__(message, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)

    def show_document(self, document) -> None: ...
    def fit(self) -> None: ...
    def set_view(self, name: str) -> None: ...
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
        self._view.TriedronDisplay(Aspect_TypeOfTriedronPosition.Aspect_TOTP_LEFT_LOWER,
                                   Quantity_Color(0.1, 0.1, 0.1, Quantity_TypeOfColor.Quantity_TOC_RGB), 0.1)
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

    # --- navigation -------------------------------------------------------
    def _pixel(self, event) -> tuple[int, int]:
        ratio = self.devicePixelRatioF()
        pos = event.position()
        return int(pos.x() * ratio), int(pos.y() * ratio)

    def mousePressEvent(self, event) -> None:
        if not self._ready:
            return
        self._drag_button = event.button()
        self._last = self._pixel(event)
        self._press = self._last
        if self._drag_button == Qt.MouseButton.LeftButton:
            self._view.StartRotation(*self._last)

    def mouseMoveEvent(self, event) -> None:
        if not self._ready:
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
