# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Main window. A thin client of Session: every edit goes through a command."""
from __future__ import annotations

import json
import logging
import os
from typing import Callable

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QDockWidget, QFileDialog, QInputDialog, QLabel,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressDialog,
                               QSizePolicy, QStackedWidget, QToolBar, QVBoxLayout, QWidget)

from forgecad.app_info import APP_NAME, FILE_EXTENSION
from forgecad.commands.modeling import (AddArc, AddCircle, AddConstraint, AddLine, AddPolygon, AddSlot,
                                        FilletCorner,
                                        AddRectangle, SetConstraintValue,
                                        CreateExtrude, CreateSketch, DeleteFeature, ImportFile,
                                        CreateBoolean, CreateFillet, CreateHole, CreatePattern,
                                        CreateDraft, CreateLoft, CreatePushPull, CreateRemoveFaces, CreateShell,
                                        CreateSweep,
                                        SetMaterial,
                                        CreateRevolve,
                                        MoveSketchPoint,
                                        RemoveSketchEntities, SetCircleRadius, SetConstruction,
                                        SetFeatureParams, SetSuppressed)
from forgecad.core.errors import ForgeCadError
from forgecad.document.session import Session
from forgecad.features.builtin import SketchFeature
from forgecad.kernel.interface import GeometryKernel
from forgecad.ui.dialogs import (BooleanDialog, CircleDialog, ExtrudeDialog, FaceRuleDialog, FilletDialog,
                                HoleDialog,
                                PatternDialog, PlaneDialog, PointDialog, RectangleDialog, RevolveDialog)
from forgecad.ui.panels import ConstraintPanel, FeatureTree, PropertyEditor, VariablesPanel
from forgecad.ui.sketch_canvas import SketchCanvas
from forgecad.ui.viewport import NullViewport

log = logging.getLogger(__name__)
_DOC_FILTER = f"{APP_NAME} documents (*{FILE_EXTENSION})"
_STEP_FILTER = "STEP files (*.step *.stp)"
_IMPORT_FILTER = ("CAD files (*.step *.stp *.iges *.igs *.stl *.par *.psm *.sldprt *.ipt *.catpart *.f3d *.3dm);;"
                  "STEP files (*.step *.stp);;IGES files (*.iges *.igs);;STL meshes (*.stl);;Rhino models (*.3dm);;"
                  "Native CAD via cadmpeg (*.par *.psm *.asm *.sldprt *.ipt *.iam *.catpart *.f3d *.3dm *.sat)")
_EXPORT_FILTERS = {"step": "STEP files (*.step *.stp)", "iges": "IGES files (*.igs *.iges)", "stl": "STL mesh (*.stl)",
                   "3mf": "3MF for 3D printing (*.3mf)", "3dm": "Rhino model, meshes (*.3dm)"}
_EXPORT_EXT = {"step": ".step", "iges": ".igs", "stl": ".stl", "3mf": ".3mf", "3dm": ".3dm"}


class MainWindow(QMainWindow):
    def __init__(self, kernel: GeometryKernel, use_3d_viewport: bool = True, recovery_store=None,
                 autosave_seconds: int = 60, shortcuts_path: str | None = None, claude_settings: str | None = None):
        super().__init__()
        self.kernel = kernel
        self.recovery_store = recovery_store
        self._slot = None
        if recovery_store is not None:
            try:
                self._slot = recovery_store.open_slot()
            except ForgeCadError as exc:
                log.warning("Autosave disabled: %s", exc)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self.autosave)
        if self._slot is not None and autosave_seconds > 0:
            self._autosave_timer.start(autosave_seconds * 1000)
        self.session: Session = Session(kernel)
        self._active_sketch = ""
        self.resize(1280, 800)

        if use_3d_viewport:
            from forgecad.ui.viewport import OcctViewport
            self.viewport = OcctViewport()
        else:
            self.viewport = NullViewport("3D view is off: showing a still picture of the model.", kernel=kernel)
        self.viewport.initFailed.connect(self._on_viewport_failed)
        self.viewport.selectionChanged.connect(self._on_pick)
        if hasattr(self.viewport, "handleDragged"):
            self.viewport.handleDragging.connect(self._handle_dragging)
            self.viewport.handleDragged.connect(self._handle_dragged)
            self.viewport.handleClicked.connect(self._handle_clicked)
        self._handle_target = None
        self._picked: list = []
        self._related: tuple | None = None      # (body id, face rule, label) from Select Related Faces
        self.canvas = SketchCanvas()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.viewport)
        self.stack.addWidget(self.canvas)
        from forgecad.ui.drawing_editor import DrawingEditor
        self.drawing_editor = DrawingEditor()
        self.stack.addWidget(self.drawing_editor)
        self.drawing_editor.message.connect(lambda text: self.statusBar().showMessage(text, 30000))
        self.drawing_editor.changed.connect(self._drawing_changed)
        self.drawing_editor.add_button.clicked.connect(lambda: self.drawing_add_sheet())
        canvas = self.drawing_editor.canvas
        canvas.ask_text = self._ask_drawing_text
        canvas.ask_thread = self._ask_thread
        canvas.ask_fcf = self._ask_fcf
        centre = QWidget()
        column = QVBoxLayout(centre)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._view_bar = QToolBar("View")
        self._view_bar.setObjectName("ViewBar")
        self._view_bar.setIconSize(QSize(20, 20))
        column.addWidget(self._view_bar)
        column.addWidget(self.stack, 1)
        self.setCentralWidget(centre)

        self.tree = FeatureTree()
        self.props = PropertyEditor()
        self.messages = QPlainTextEdit()
        self.messages.setReadOnly(True)
        self.messages.setMaximumBlockCount(2000)
        # left: the model tree over the selected feature's properties (one panel, split);
        # variables sit behind it as a tab; constraints appear only while sketching
        from PySide6.QtWidgets import QSplitter
        side = QSplitter(Qt.Orientation.Vertical)
        side.addWidget(self.tree)
        side.addWidget(self.props)
        side.setStretchFactor(0, 3)
        side.setStretchFactor(1, 2)
        model_dock = self._dock("Model", side, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.constraints = ConstraintPanel()
        self._constraints_dock = self._dock("Constraints", self.constraints, Qt.DockWidgetArea.RightDockWidgetArea)
        self._constraints_dock.hide()
        self.constraints.constraintSelected.connect(self.canvas.set_highlight)
        self.constraints.valueEditRequested.connect(self._edit_constraint_value)
        self.constraints.removeRequested.connect(
            lambda ids: self._sketch_cmd(RemoveSketchEntities, list(ids)))
        self.variables = VariablesPanel()
        variables_dock = self._dock("Variables", self.variables, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.tabifyDockWidget(model_dock, variables_dock)
        model_dock.raise_()
        self.variables.setRequested.connect(self._edit_variable)
        self.variables.deleteRequested.connect(
            lambda name: self._run(lambda: self.session.execute_dict({"command": "delete_variable", "variable": name})))
        from forgecad.ui.assembly_panel import AssemblyPanel
        self.assembly_panel = AssemblyPanel()
        self._assembly_dock = self._dock("Assembly", self.assembly_panel, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.tabifyDockWidget(model_dock, self._assembly_dock)
        self._assembly_dock.hide()
        self.assembly_panel.visibilityChanged.connect(self._asm_visibility)
        self.assembly_panel.actionRequested.connect(self._asm_panel_action)
        self._return_to_assembly = ""
        from forgecad.ui.claude_panel import ClaudePanel
        self._claude_settings = claude_settings
        self.claude = ClaudePanel(lambda: self.session, self._selection_text, claude_settings)
        self._claude_dock = self._dock("Claude", self.claude, Qt.DockWidgetArea.RightDockWidgetArea)
        from forgecad.ai import settings as ai_settings
        if not ai_settings.load(claude_settings).get("enabled", True):
            self._claude_dock.hide()
        messages_dock = self._dock("Messages", self.messages, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.resizeDocks([model_dock], [290], Qt.Orientation.Horizontal)
        self.resizeDocks([messages_dock], [90], Qt.Orientation.Vertical)
        self._docks = {"model": model_dock, "variables": variables_dock, "messages": messages_dock}
        self._units_label = QLabel()
        self._cursor_label = QLabel()
        self.statusBar().addPermanentWidget(self._cursor_label)
        self.statusBar().addPermanentWidget(self._units_label)

        self._build_actions()
        self._setup_shortcuts(shortcuts_path)
        self.tree.featureSelected.connect(self._on_tree_selection)
        self.tree.featureActivated.connect(self._on_tree_activated)
        self.tree.menuRequested.connect(self._on_tree_menu)
        self.props.paramsEdited.connect(
            lambda fid, params: self._run(lambda: self.session.execute(SetFeatureParams(fid, params))))
        self.canvas.rectangleDrawn.connect(self._on_rectangle_drawn)
        self.canvas.lineDrawn.connect(lambda *a: self._sketch_cmd(AddLine, *a, self.act_auto_constrain.isChecked()))
        self.canvas.arcDrawn.connect(lambda *a: self._sketch_cmd(AddArc, *a))
        self.canvas.polygonDrawn.connect(
            lambda cx, cy, vx, vy: self._sketch_cmd(AddPolygon, cx, cy, vx, vy, self.canvas.polygon_sides))
        self.canvas.slotDrawn.connect(lambda *a: self._sketch_cmd(AddSlot, *a))
        from forgecad.commands.modeling import AddArc3pt, AddTangentArc, ExtendSketch, TrimSketch
        self.canvas.arc3Drawn.connect(lambda *a: self._sketch_cmd(AddArc3pt, *a))
        self.canvas.tangentArcDrawn.connect(lambda eid, end, x, y: self._sketch_cmd(AddTangentArc, eid, x, y, end))
        self.canvas.trimRequested.connect(lambda eid, x, y: self._sketch_cmd(TrimSketch, eid, x, y))
        self.canvas.extendRequested.connect(lambda lid, end: self._sketch_cmd(ExtendSketch, lid, end))
        self.canvas.pointMoved.connect(lambda pid, x, y: self._sketch_cmd(MoveSketchPoint, pid, x, y))
        self.canvas.pointEditRequested.connect(self._edit_point)
        self.canvas.circleEditRequested.connect(self._edit_circle)
        self.canvas.circleDrawn.connect(self._on_circle_drawn)
        self.canvas.deleteRequested.connect(self._on_sketch_delete)
        self.canvas.cursorMoved.connect(lambda x, y: self._cursor_label.setText(f"X {x:.3f}  Y {y:.3f} mm"))
        self.canvas.toolChanged.connect(self._sync_tool_actions)

        self._set_session(self.session)
        self._say(f"{APP_NAME} ready. Geometry kernel: {kernel.name} ({kernel.version()}).")

    # --- construction helpers --------------------------------------------
    def _dock(self, title: str, widget, area) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(title)
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.addDockWidget(area, dock)
        return dock

    def _action(self, text: str, slot: Callable, shortcut=None, checkable: bool = False) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.setCheckable(checkable)
        action.triggered.connect(lambda _checked=False: slot())
        return action

    def _build_actions(self) -> None:
        mb = self.menuBar()
        a = self._action
        K = QKeySequence.StandardKey

        file_menu = mb.addMenu("&File")
        self.act_new = a("&New", self.new_document, K.New)
        self.act_open = a("&Open...", self.open_document, K.Open)
        self.act_save = a("&Save", self.save_document, K.Save)
        self.act_save_as = a("Save &As...", self.save_document_as, "Ctrl+Shift+S")
        self.act_import = a("&Import...", self.import_file, "Ctrl+I")
        self.act_import_separate = a("Import as Separate &Bodies (names, colours)...", self.import_separate)
        self.act_mcmaster = a("McMaster-Carr &Part by Number...", self.mcmaster_part)
        self.act_export = a("&Export STEP...", lambda: self.export_file("step"), "Ctrl+E")
        self.act_export_iges = a("Export &IGES...", lambda: self.export_file("iges"))
        self.act_export_stl = a("Export ST&L...", lambda: self.export_file("stl"))
        self.act_export_3mf = a("Export &3MF (3D printing)...", lambda: self.export_file("3mf"))
        self.act_export_3dm = a("Export &Rhino 3DM (meshes)...", lambda: self.export_file("3dm"))
        self.act_batch = a("&Batch Export...", self.batch_export)
        self.act_export_section = a("Export &Section as DXF...", self.export_section_dxf)
        self.act_export_raster = a("Export 3D &Finishing G-code (mill)...", self.export_raster_gcode)
        self.act_export_rough = a("Export 3D &Roughing G-code (mill)...", self.export_rough_gcode)
        self.act_export_set = a("Export Se&t (several formats at once)...", self.export_set)
        self.act_export_set_again = a("Export Set A&gain", self.export_set_again, "Ctrl+Shift+E")
        self.act_export_drawing = a("Export &Drawing (DXF + printable SVG)...", self.export_drawing, "Ctrl+D")
        self._export_actions = [self.act_export, self.act_export_iges, self.act_export_stl, self.act_export_3mf, self.act_export_3dm]
        file_menu.addActions([self.act_new, self.act_open, self.act_save, self.act_save_as])
        file_menu.addSeparator()
        file_menu.addActions([self.act_import, self.act_import_separate, self.act_mcmaster])
        file_menu.addActions(self._export_actions)
        file_menu.addActions([self.act_export_set, self.act_export_set_again])
        file_menu.addAction(self.act_export_section)
        file_menu.addActions([self.act_export_rough, self.act_export_raster])
        file_menu.addAction(self.act_export_drawing)
        file_menu.addAction(self.act_batch)
        file_menu.addSeparator()
        file_menu.addAction(a("E&xit", self.close, K.Quit))

        edit_menu = mb.addMenu("&Edit")
        self.act_undo = a("&Undo", lambda: self._run(self.session.undo), K.Undo)
        self.act_redo = a("&Redo", lambda: self._run(self.session.redo), "Ctrl+Y")
        edit_menu.addActions([self.act_undo, self.act_redo])

        sketch_menu = mb.addMenu("&Sketch")
        self.act_new_sketch = a("&New Sketch...", self.new_sketch, "S")
        self.act_select = a("Se&lect", lambda: self.canvas.set_tool("select"), None, True)
        self.act_line = a("&Line", lambda: self.canvas.set_tool("line"), "L", True)
        self.act_rect = a("&Rectangle", lambda: self.canvas.set_tool("rectangle"), "R", True)
        self.act_circle = a("&Circle", lambda: self.canvas.set_tool("circle"), "C", True)
        self.act_arc = a("&Arc (centre, start, end)", lambda: self.canvas.set_tool("arc"), "A", True)
        self.act_arc3 = a("Arc Through &3 Points", lambda: self.canvas.set_tool("arc3"), None, True)
        self.act_tangent_arc = a("&Tangent Arc", lambda: self.canvas.set_tool("tangent_arc"), "Shift+T", True)
        self.act_trim = a("Tri&m", lambda: self.canvas.set_tool("trim"), "X", True)
        self.act_extend = a("E&xtend", lambda: self.canvas.set_tool("extend"), "Shift+X", True)
        self.act_polygon = a("&Polygon...", self._choose_polygon, None, True)
        self.act_slot = a("Sl&ot", lambda: self.canvas.set_tool("slot"), None, True)
        self.act_fillet_corner = a("Fillet &Corner...", self.fillet_corner)
        self.act_rect_size = a("Rectangle by Size...", self.rectangle_by_size)
        self.act_circle_size = a("Circle by Size...", self.circle_by_size)
        self.act_finish = a("&Finish Sketch", self.finish_sketch, "Ctrl+Return")
        self.act_construction = a("Toggle Co&nstruction", self.toggle_construction, "K")
        self.act_import_dxf = a("&Import DXF into Sketch...", self.import_dxf)
        self.act_export_sketch_dxf = a("E&xport Sketch as DXF...", self.export_sketch_dxf)
        self.act_sketch_offset = a("&Offset Loops...", self.offset_sketch)
        self.act_project = a("&Project Picked Faces / Edges", self.project_into_sketch, "Shift+P")
        self.act_sketch_mirror = a("&Mirror Selection (across the selected construction line)", self.mirror_sketch)
        self.act_auto_constrain = a("&Auto-Constrain While Drawing", lambda: None, None, True)
        self.act_auto_constrain.setChecked(True)
        self.act_construction_project = a("Project as Construction Geometry", lambda: None, None, True)
        self.act_sketch_gcode = a("Export Sketch as Cutting &G-code...", lambda: self.export_gcode("sketch"))
        tools = QActionGroup(self)
        self._tool_actions = {"select": self.act_select, "line": self.act_line, "rectangle": self.act_rect,
                              "circle": self.act_circle, "arc": self.act_arc, "polygon": self.act_polygon,
                              "slot": self.act_slot, "arc3": self.act_arc3, "tangent_arc": self.act_tangent_arc,
                              "trim": self.act_trim, "extend": self.act_extend}
        for act in self._tool_actions.values():
            tools.addAction(act)
        self._sketch_actions = [*self._tool_actions.values(), self.act_rect_size, self.act_circle_size,
                                self.act_fillet_corner, self.act_project, self.act_construction_project,
                                self.act_sketch_mirror, self.act_auto_constrain,
                                self.act_construction, self.act_import_dxf, self.act_export_sketch_dxf,
                                self.act_sketch_gcode, self.act_sketch_offset,
                                self.act_finish]
        sketch_menu.addAction(self.act_new_sketch)
        sketch_menu.addSeparator()
        sketch_menu.addActions(self._sketch_actions)

        select_menu = mb.addMenu("Se&lection")
        self.act_pick_faces = a("Pick &Faces", lambda: self._set_pick("faces"), None, True)
        self.act_pick_edges = a("Pick &Edges", lambda: self._set_pick("edges"), None, True)
        self.act_pick_both = a("Pick Faces and Edges", lambda: self._set_pick("both"), None, True)
        pick_group = QActionGroup(self)
        for act in (self.act_pick_faces, self.act_pick_edges, self.act_pick_both):
            pick_group.addAction(act)
        self.act_pick_both.setChecked(True)
        self.act_related = a("Include &Related Faces (same plane / radius)", self._describe_pick, "Shift+A", True)
        # live rules: kept with each edit and applied to the body as it is when the edit recomputes
        self.act_rule_coplanar = a("Live Rule: &Coplanar Faces Move Together", lambda: None, None, True)
        self.act_rule_coplanar.setChecked(True)
        self.act_rule_equal = a("Live Rule: &Equal Holes / Bosses Change Together", lambda: None, None, True)
        self.act_rule_concentric = a("Live Rule: Co&ncentric Faces Move Together", lambda: None, None, True)
        self.act_rule_concentric.setChecked(True)
        self.act_rule_symmetric = a("Live Rule: &Symmetric Faces Follow", lambda: None, None, True)
        self.act_sel_pushpull = a("&Push/Pull Selected Faces...", self.pushpull_selection, "Ctrl+P")
        self.act_sel_remove = a("&Remove Selected Faces", self.remove_selection, "Ctrl+Delete")
        self.act_sel_info = a("Hole / Boss &Info", self.feature_info_selection, "I")
        self.act_sel_edit_hole = a("&Edit Hole...", self.edit_hole_selection, "Ctrl+H")
        self.act_sel_hole_pattern = a("Edit Hole Pa&ttern (bolt circle, row, grid)...", self.edit_hole_pattern_selection)
        self.act_find_hole_patterns = a("Find &Hole Patterns", self.find_hole_patterns)
        self.act_sel_edit_cut = a("Edit &Pocket / Slot...", self.edit_cut_selection, "Ctrl+K")
        self.act_sel_thread = a("&Thread Hole...", self.thread_hole_selection)
        self.act_sel_thread_shaft = a("External Thread on Sha&ft...", self.thread_shaft_selection)
        self.act_sel_resize_round = a("Resize &Fillet / Chamfer...", self.resize_round_selection, "Ctrl+R")
        self.act_sel_remove_feature = a("Remove Whole Hole / &Boss", self.remove_feature_selection, "Shift+Delete")
        self.act_sel_flat = a("Export &Flat Pattern (sheet metal DXF)...", self.export_flat_pattern_selection)
        self.act_sel_stretch = a("&Stretch Selected Faces...", self.stretch_selection, "Ctrl+T")
        self.act_drag_handle = a("Drag &Handle on Picked Faces", self._update_handle, "Shift+H", True)
        self.act_sel_related = a("Select Re&lated Faces...", self.select_related, "Ctrl+L")
        self.act_sel_symmetric = a("S&ymmetric Push/Pull...", self.symmetric_pushpull_selection)
        self.act_sel_upto = a("Push/Pull &Up to Face (pick the target face last)", self.pushpull_up_to_selection)
        self.act_sel_dim = a("Driving &Dimension (pick the face to move first)...", self.dimension_selection, "Shift+D")
        self.act_rel_coplanar = a("Keep &Coplanar (pick the face to move first)", lambda: self.relate("coplanar"))
        self.act_rel_coaxial = a("Keep Co&axial (pick the hole to move first)", lambda: self.relate("coaxial"))
        self.act_rel_offset = a("Keep &Offset (pick the face to move first)...", lambda: self.relate("offset"))
        self.act_sel_fillet = a("&Fillet Selected Edges...", lambda: self.fillet_selection(False))
        self.act_sel_chamfer = a("C&hamfer Selected Edges...", lambda: self.fillet_selection(True))
        self.act_sel_shell = a("&Shell, Leaving Selected Faces Open...", self.shell_selection)
        self.act_sel_draft = a("&Draft Selected Faces...", self.draft_selection)
        self.act_sel_sketch = a("S&ketch on Selected Face", self.sketch_on_selection, "Shift+S")
        self.act_sel_dxf = a("Export Selected Face as D&XF...", self.export_face_dxf)
        self.act_sel_gcode = a("Export Selected Face as Cutting &G-code...", lambda: self.export_gcode("face"))
        self.act_clear_sel = a("&Clear Selection", self.viewport.clear_selection, "Esc")
        self.act_measure = a("&Measure Selection", self.measure_selection, "M")
        select_menu.addActions([self.act_pick_faces, self.act_pick_edges, self.act_pick_both])
        select_menu.addSeparator()
        select_menu.addAction(self.act_related)
        rules_menu = select_menu.addMenu("Live R&ules")
        rules_menu.addActions([self.act_rule_coplanar, self.act_rule_equal, self.act_rule_concentric,
                               self.act_rule_symmetric])
        select_menu.addSeparator()
        select_menu.addAction(self.act_sel_related)
        select_menu.addActions([self.act_sel_info, self.act_sel_hole_pattern, self.act_find_hole_patterns,
                                self.act_sel_edit_hole, self.act_sel_thread, self.act_sel_thread_shaft,
                                self.act_sel_edit_cut,
                                self.act_sel_resize_round,
                                self.act_sel_remove_feature, self.act_drag_handle])
        select_menu.addSeparator()
        select_menu.addAction(self.act_sel_dim)
        relate_menu = select_menu.addMenu("&Relate Faces")
        relate_menu.addActions([self.act_rel_coplanar, self.act_rel_coaxial, self.act_rel_offset])
        select_menu.addActions([self.act_sel_pushpull, self.act_sel_symmetric, self.act_sel_stretch, self.act_sel_upto, self.act_sel_remove, self.act_sel_fillet,
                                self.act_sel_chamfer, self.act_sel_shell, self.act_sel_draft, self.act_sel_sketch,
                                self.act_sel_dxf, self.act_sel_gcode, self.act_sel_flat])
        select_menu.addSeparator()
        select_menu.addActions([self.act_measure, self.act_clear_sel])

        constrain_menu = mb.addMenu("&Constrain")
        self._constraint_actions = [
            a("&Horizontal", lambda: self.constrain("horizontal"), "H"),
            a("&Vertical", lambda: self.constrain("vertical"), "V"),
            a("&Parallel", lambda: self.constrain("parallel")),
            a("Pe&rpendicular", lambda: self.constrain("perpendicular")),
            a("&Equal", lambda: self.constrain("equal")),
            a("&Tangent", lambda: self.constrain("tangent"), "T"),
            a("&Coincident / Point On", lambda: self.constrain("coincident")),
            a("C&oncentric", lambda: self.constrain("concentric")),
            a("&Midpoint", lambda: self.constrain("midpoint")),
            a("&Symmetric about Line", lambda: self.constrain("symmetric")),
            a("&Fix Point", lambda: self.constrain("fix")),
            a("Point to &Origin", lambda: self.constrain("origin")),
            a("&Dimension", lambda: self.constrain("dimension"), "D"),
            a("Horizontal Dimension", lambda: self.constrain("horizontal_distance")),
            a("Vertical Dimension", lambda: self.constrain("vertical_distance")),
        ]
        constrain_menu.addActions(self._constraint_actions)
        self._sketch_actions += self._constraint_actions

        model_menu = mb.addMenu("&Model")
        self.act_extrude = a("&Extrude...", self.extrude, "E")
        self.act_cut = a("&Cut (Pocket)...", lambda: self.extrude(operation="cut"), "Shift+E")
        self.act_revolve = a("&Revolve...", self.revolve, "Shift+R")
        self.act_helical = a("&Helical Sweep (spring, coil)...", self.helical_sweep)
        self.act_revolved_cut = a("Revolved C&ut...", lambda: self.revolve(operation="cut"))
        self.act_boolean = a("&Boolean...", self.boolean)
        self.act_hole = a("&Hole...", self.hole)
        self.act_pushpull = a("&Push/Pull Faces...", lambda: self.direct_edit(True))
        self.act_remove = a("Remove Faces (holes, bosses)...", lambda: self.direct_edit(False))
        self.act_fillet = a("&Fillet...", lambda: self.fillet(False))
        self.act_chamfer = a("C&hamfer...", lambda: self.fillet(True))
        self.act_linear = a("&Linear Pattern...", lambda: self.pattern("linear"))
        self.act_circular = a("Circular P&attern...", lambda: self.pattern("circular"))
        self.act_mirror = a("&Mirror...", lambda: self.pattern("mirror"))
        self.act_move_body = a("M&ove / Rotate Body...", self.move_body)
        self.act_merge_faces = a("Clean &Up Faces...", self.merge_faces)
        self.act_mesh_features = a("Rebuild Holes and Rounds from &Mesh...", self.mesh_to_features)
        self.act_mesh_features.setStatusTip("Turn the facet strips of an STL body back into true holes, bosses and rounds")
        self.act_scale_body = a("Sc&ale Body...", self.scale_body)
        self.act_thin_wall = a("&Thin Wall from Sketch...", self.thin_wall)
        self.act_plane_offset = a("Plane &Offset from Face...", lambda: self.reference_plane("offset"))
        self.act_plane_angle = a("Plane at &Angle through Edge...", lambda: self.reference_plane("angle"))
        self.act_plane_tangent = a("Plane &Tangent to Cylinder...", lambda: self.reference_plane("tangent"))
        self.act_plane_mid = a("&Midplane between Faces", lambda: self.reference_plane("mid"))
        self.act_plane_points = a("Plane through &3 Points", lambda: self.reference_plane("points"))
        self.act_sketch_on_plane = a("New Sketch on &Reference Plane...", self.sketch_on_reference_plane)
        self.act_body_colour = a("Body &Colour...", self.body_colour)
        self.act_rib = a("&Rib...", self.rib)
        self.act_path_pattern = a("Pattern Along &Path...", self.path_pattern)
        self.act_fill_pattern = a("&Fill Pattern (grid inside an outline)...", self.fill_pattern)
        self.act_fastener = a("Screw / &Bolt / Nut (from tables)...", self.fastener)
        self.act_insert_part = a("&Insert Part (another .fcad)...", self.insert_part)
        self.act_text = a("Engrave / Raise &Text on Picked Face...", self.text_on_face)
        self.act_edit_pattern = a("Edit Patter&n...", self.edit_pattern)
        self.act_plane_cut = a("Cut With &Plane...", self.plane_cut)
        self.act_merge_faces.setStatusTip("Join faces that lie on one surface but are split (imported STEP, fused parts)")
        self._body_actions = [self.act_move_body, self.act_pushpull, self.act_remove, self.act_hole, self.act_fillet, self.act_chamfer, self.act_linear, self.act_circular, self.act_mirror, self.act_merge_faces, self.act_scale_body, self.act_plane_cut, self.act_mesh_features,
                                self.act_thin_wall, self.act_rib, self.act_path_pattern, self.act_fill_pattern,
                                self.act_edit_pattern,
                                self.act_body_colour, self.act_plane_offset, self.act_plane_angle,
                                self.act_plane_tangent, self.act_plane_mid, self.act_plane_points,
                                self.act_sketch_on_plane]
        model_menu.addActions([self.act_extrude, self.act_cut, self.act_revolve, self.act_revolved_cut, self.act_helical])
        model_menu.addSeparator()
        model_menu.addActions([self.act_hole, self.act_fillet, self.act_chamfer])
        model_menu.addSeparator()
        planes_menu = model_menu.addMenu("Reference &Planes")
        planes_menu.addActions([self.act_plane_offset, self.act_plane_angle, self.act_plane_tangent,
                                self.act_plane_mid, self.act_plane_points])
        planes_menu.addSeparator()
        planes_menu.addAction(self.act_sketch_on_plane)
        model_menu.addActions([self.act_thin_wall, self.act_rib])
        model_menu.addActions([self.act_linear, self.act_circular, self.act_mirror, self.act_path_pattern,
                               self.act_fill_pattern, self.act_edit_pattern, self.act_fastener,
                               self.act_insert_part, self.act_text,
                               self.act_move_body,
                               self.act_scale_body, self.act_plane_cut, self.act_merge_faces,
                               self.act_mesh_features, self.act_body_colour])
        model_menu.addSeparator()
        model_menu.addAction(self.act_boolean)
        model_menu.addSeparator()
        model_menu.addActions([self.act_pushpull, self.act_remove])
        model_menu.addSeparator()
        self.act_loft = a("&Loft Between Sketches...", self.loft)
        self.act_sweep = a("S&weep Along Path...", self.sweep)
        self.act_shell = a("S&hell...", self.shell)
        model_menu.addActions([self.act_loft, self.act_sweep, self.act_shell])
        model_menu.addSeparator()
        self.act_material = a("Material...", self.choose_material)
        model_menu.addAction(self.act_material)

        dwg_menu = mb.addMenu("&Drawing")
        self.act_dwg_new = a("&New Drawing from Part...", self.new_drawing)
        self.act_dwg_open = a("&Open Drawing...", self.open_drawing)
        self.act_dwg_save = a("&Save Drawing", self.save_drawing)
        self.act_dwg_save_as = a("Save Drawing &As...", lambda: self.save_drawing(ask=True))
        self.act_dwg_close = a("&Close Drawing", self.close_drawing)
        self.act_dwg_generate = a("Add &Standard Views...", self.drawing_generate)
        self.act_dwg_add_view = a("Add &View...", self.drawing_add_view)
        self.act_dwg_scale = a("View S&cale...", self.drawing_view_scale)
        self.act_dwg_hidden = a("Show / Hide &Hidden Lines", self.drawing_toggle_hidden)
        self.act_dwg_unbreak = a("Remove &Broken-out Sections", self.drawing_remove_breakouts)
        self.act_dwg_sheet_add = a("Add S&heet", self.drawing_add_sheet)
        self.act_dwg_sheet_size = a("Sheet Si&ze...", self.drawing_sheet_size)
        self.act_dwg_sheet_delete = a("Delete Sheet", self.drawing_delete_sheet)
        self.act_dwg_callouts = a("Call Out All &Holes on This Sheet", self.drawing_callout_holes)
        self.act_dwg_parts_list = a("&Parts List (assemblies)", self.drawing_parts_list)
        self.act_dwg_balloon_parts = a("&Balloon All Parts in the Selected View", self.drawing_balloon_parts)
        self.act_dwg_undo = a("Undo (Drawing)", self.drawing_undo)
        self.act_dwg_redo = a("Redo (Drawing)", self.drawing_redo)
        self.act_dwg_delete = a("Delete Selected", lambda: self.drawing_editor.canvas.delete_selected())
        self.act_dwg_edit = a("Edit Selected Text...", lambda: self.drawing_editor.canvas.edit_selected())
        self.act_dwg_refresh = a("&Refresh from Part", self.drawing_refresh)
        self.act_dwg_title = a("&Title Block...", self.drawing_title_block)
        self.act_dwg_style = a("&Units and Style...", self.drawing_style)
        self.act_dwg_pdf = a("Export &PDF (all sheets)...", self.drawing_export_pdf)
        self.act_dwg_dxf = a("Export D&XF (one per sheet)...", self.drawing_export_dxf)
        self._dwg_tools = {}
        tool_group = QActionGroup(self)
        for tool, text in (("select", "Select"), ("dimension", "Smart Dimension"), ("horizontal", "Horizontal Dimension"),
                           ("vertical", "Vertical Dimension"), ("aligned", "Aligned Dimension"),
                           ("radius", "Radius"), ("diameter", "Diameter"), ("hole", "Hole Callout"),
                           ("note", "Note"), ("leader", "Leader Note"), ("balloon", "Balloon"),
                           ("angle", "Angle Dimension"), ("section", "Section View"), ("detail", "Detail View"),
                           ("fcf", "Geometric Tolerance (GD&&T Frame)"), ("datum", "Datum Feature"),
                           ("finish", "Surface Finish"), ("ordinate_x", "Ordinate Dimensions (Horizontal)"),
                           ("ordinate_y", "Ordinate Dimensions (Vertical)"), ("centerline", "Centre Line"),
                           ("offset_section", "Offset Section View"), ("auxiliary", "Auxiliary View"),
                           ("breakout", "Broken-out Section")):
            act = a(text, lambda t=tool: self.drawing_editor.canvas.set_tool(t), None, True)
            tool_group.addAction(act)
            self._dwg_tools[tool] = act
        self._dwg_tools["select"].setChecked(True)
        self._drawing_actions = [self.act_dwg_save, self.act_dwg_save_as, self.act_dwg_close, self.act_dwg_generate,
                                 self.act_dwg_add_view, self.act_dwg_scale, self.act_dwg_hidden,
                                 self.act_dwg_unbreak, self.act_dwg_sheet_add, self.act_dwg_sheet_size, self.act_dwg_sheet_delete,
                                 self.act_dwg_callouts, self.act_dwg_parts_list, self.act_dwg_balloon_parts,
                                 self.act_dwg_undo, self.act_dwg_redo, self.act_dwg_delete,
                                 self.act_dwg_edit, self.act_dwg_refresh, self.act_dwg_title, self.act_dwg_style,
                                 self.act_dwg_pdf, self.act_dwg_dxf, *self._dwg_tools.values()]
        dwg_menu.addActions([self.act_dwg_new, self.act_dwg_open, self.act_dwg_save, self.act_dwg_save_as,
                             self.act_dwg_close])
        dwg_menu.addSeparator()
        dwg_menu.addActions([self.act_dwg_generate, self.act_dwg_add_view, self.act_dwg_scale, self.act_dwg_hidden,
                             self.act_dwg_unbreak])
        dwg_menu.addSeparator()
        dwg_menu.addActions([self.act_dwg_sheet_add, self.act_dwg_sheet_size, self.act_dwg_sheet_delete])
        dwg_menu.addSeparator()
        dwg_menu.addActions(list(self._dwg_tools.values()))
        dwg_menu.addActions([self.act_dwg_callouts, self.act_dwg_parts_list, self.act_dwg_balloon_parts])
        dwg_menu.addSeparator()
        dwg_menu.addActions([self.act_dwg_undo, self.act_dwg_redo, self.act_dwg_edit, self.act_dwg_delete,
                             self.act_dwg_refresh])
        dwg_menu.addSeparator()
        dwg_menu.addActions([self.act_dwg_title, self.act_dwg_style, self.act_dwg_pdf, self.act_dwg_dxf])
        asm_menu = mb.addMenu("&Assembly")
        self.act_new_assembly = asm_menu.addAction("&New Assembly from Parts...", self.new_assembly)
        self.act_open_assembly = asm_menu.addAction("&Open Assembly...", self.open_assembly)
        self.act_add_part = asm_menu.addAction("&Add Part...", self.add_assembly_part)
        asm_menu.addSeparator()
        for kind, label in (("mate", "&Mate (flat faces touching)"), ("align", "A&lign (flat faces flush)"),
                            ("axial", "A&xial (same axis: round faces, circular or straight edges)"),
                            ("insert", "&Insert (pin or bolt into a hole: round + shoulder face each)"),
                            ("connect", "&Connect (point, edge or face onto point, edge or face)"),
                            ("parallel", "&Parallel (faces, axes or edges)"),
                            ("angle", "An&gle (between faces, axes or edges)"),
                            ("turn", "T&urn (signed angle about an axis: gears, cranks, wheels)"),
                            ("tangent", "&Tangent (round face against flat or round face)"),
                            ("center", "Cen&ter (centred between two faces)"),
                            ("rigid", "&Lock Together (keep present position)")):
            setattr(self, f"act_asm_{kind}", asm_menu.addAction(label, lambda k=kind: self.assembly_mate(k)))
        self.act_asm_ground = asm_menu.addAction("&Ground / Unground Picked Part", self.toggle_ground)
        self.act_asm_undo = asm_menu.addAction("&Remove Last Mate", self.remove_last_mate)
        self.act_asm_couple = asm_menu.addAction("Coup&le Two Mates (gear, rack, screw, cam)...", self.couple_mates)
        self.act_asm_uncouple = asm_menu.addAction("Remove Last Coupl&ing", self.remove_last_coupling)
        self.act_asm_limits = asm_menu.addAction("Mate Li&mits (stops)...", self.mate_limits)
        asm_menu.addSeparator()
        self.act_asm_edit_part = asm_menu.addAction("&Edit Part (picked or selected in the list)", self.edit_assembly_part)
        self.act_asm_back = asm_menu.addAction("&Back to Assembly", self.back_to_assembly)
        self.act_asm_isolate = asm_menu.addAction("Hide &Others", lambda: self._asm_panel_action("isolate", []))
        self.act_asm_show_all = asm_menu.addAction("Show All &Parts", lambda: self._asm_panel_action("show_all", []))
        asm_menu.addSeparator()
        self.act_asm_auto_explode = asm_menu.addAction("&Auto Explode...", self.auto_explode)
        self.act_asm_explode_parts = asm_menu.addAction("Explode &Selected Parts...",
                                                        lambda: self._asm_panel_action("explode", []))
        self.act_asm_toggle_explode = asm_menu.addAction("Show E&xploded / Assembled", self.toggle_exploded)
        self.act_asm_clear_explode = asm_menu.addAction("Clear Explode Steps", self.clear_explode)
        asm_menu.addSeparator()
        self.act_asm_motion = asm_menu.addAction("&Motion Study (drive a mate, find collisions)...", self.motion_study)
        self.act_asm_check = asm_menu.addAction("Check &Interference", self.check_interference)
        self.act_asm_step = asm_menu.addAction("&Export Assembly STEP...", self.export_assembly_step)
        view_menu = mb.addMenu("&View")
        self._view_actions = []
        for key, name in (("1", "front"), ("Ctrl+1", "back"), ("3", "right"), ("Ctrl+3", "left"),
                          ("7", "top"), ("Ctrl+7", "bottom"), ("0", "iso")):
            act = a(name.capitalize() if name != "iso" else "Isometric",
                    lambda n=name: self.viewport.set_view(n), key)
            self._view_actions.append(act)
        view_menu.addActions(self._view_actions)
        view_menu.addSeparator()
        self.act_fit = a("&Fit Model to Screen", self.viewport.fit, "F")
        self.act_persp = a("&Perspective Projection", lambda: self.viewport.set_orthographic(
            not self.act_persp.isChecked()), "P", True)
        self.act_grid = a("Show &Grid", lambda: self.viewport.set_grid(self.act_grid.isChecked()), "G", True)
        self.act_grid.setChecked(True)
        view_menu.addActions([self.act_fit, self.act_persp, self.act_grid])
        view_menu.addSeparator()
        for key, label in (("model", "Model Tree and Properties"), ("variables", "Variables"), ("messages", "Messages")):
            toggle = self._docks[key].toggleViewAction()
            toggle.setText(f"Show {label}")
            view_menu.addAction(toggle)

        tools_menu = mb.addMenu("&Tools")
        self.act_claude = self._claude_dock.toggleViewAction()
        self.act_claude.setText("&Claude Assistant")
        self.act_claude.setShortcut(QKeySequence("Ctrl+Shift+Space"))
        self.act_claude_settings = a("Claude &Settings (API key, model)...", self.claude_settings)
        self.act_shortcuts = a("&Keyboard Shortcuts...", self.edit_shortcuts, "Ctrl+Alt+K")
        self.act_mcmaster_settings = a("&McMaster-Carr Settings (API certificate)...", self.mcmaster_settings)
        tools_menu.addActions([self.act_claude, self.act_claude_settings, self.act_mcmaster_settings])
        tools_menu.addSeparator()
        tools_menu.addAction(self.act_shortcuts)

        help_menu = mb.addMenu("&Help")
        self.act_about = a(f"&About {APP_NAME}", self.show_about)
        self.act_shortcut_list = a("&Shortcut List", self.show_shortcut_list)
        help_menu.addActions([self.act_shortcut_list, self.act_about])

        self._build_ribbon()

    def _build_ribbon(self) -> None:
        """The command ribbon: tabs by task, groups by purpose (menus keep every command too)."""
        from forgecad.ui.ribbon import Ribbon
        r = self.ribbon = Ribbon()
        c = {name: act for name, act in zip(
            ("horizontal", "vertical", "parallel", "perpendicular", "equal", "tangent", "coincident",
             "concentric", "midpoint", "symmetric", "fix", "origin", "dimension", "hdim", "vdim"),
            self._constraint_actions)}

        home = r.page("Home")
        g = home.group("File")
        g.large(self.act_open, "Open", "open")
        g.small(self.act_new, "New", "new")
        g.small(self.act_save, "Save", "save")
        g.small(self.act_save_as, "Save As", "save")
        g = home.group("Edit")
        g.small(self.act_undo, "", "undo")            # its text names what it undoes
        g.small(self.act_redo, "", "redo")
        g.small(self.act_clear_sel, "Clear", "clear")
        g = home.group("Sketch")
        g.large(self.act_new_sketch, "Sketch", "sketch")
        g.large(self.act_sel_sketch, "On Face", "sketch_face")
        g = home.group("Solids")
        g.large(self.act_extrude, "Extrude", "extrude")
        g.large(self.act_cut, "Cut", "cut")
        g.large(self.act_revolve, "Revolve", "revolve")
        g.large(self.act_hole, "Hole", "hole")
        g = home.group("Edges and Faces")
        g.small(self.act_sel_fillet, "Fillet", "fillet")
        g.small(self.act_sel_chamfer, "Chamfer", "chamfer")
        g.small(self.act_sel_shell, "Shell", "shell")
        g.large(self.act_sel_pushpull, "Push/Pull", "pushpull")
        g = home.group("Planes")
        g.small(self.act_plane_offset, "Offset", "plane_offset")
        g.small(self.act_plane_tangent, "Tangent", "plane_tangent")
        g.small(self.act_plane_angle, "At Angle", "plane_angle")
        g = home.group("Inspect")
        g.large(self.act_measure, "Measure", "measure")
        g.small(self.act_fit, "Fit", "fit")
        g.small(self.act_export_set_again, "Export Set", "export_again")

        sk = r.page("Sketch")
        g = sk.group("Draw")
        g.large(self.act_line, "Line", "line")
        g.large(self.act_rect, "Rectangle", "rect")
        g.large(self.act_circle, "Circle", "circle")
        g.small(self.act_arc, "Arc", "arc")
        g.small(self.act_arc3, "3-Point Arc", "arc3")
        g.small(self.act_tangent_arc, "Tangent Arc", "tangent_arc")
        g.small(self.act_polygon, "Polygon", "polygon")
        g.small(self.act_slot, "Slot", "slot")
        g.small(self.act_select, "Select", "pick_both")
        g = sk.group("Exact Size")
        g.small(self.act_rect_size, "Rectangle", "rect")
        g.small(self.act_circle_size, "Circle", "circle")
        g.small(self.act_fillet_corner, "Corner Fillet", "fillet")
        g = sk.group("Modify")
        g.small(self.act_trim, "Trim", "trim")
        g.small(self.act_extend, "Extend", "extend")
        g.small(self.act_sketch_offset, "Offset", "offset")
        g.small(self.act_sketch_mirror, "Mirror", "mirror")
        g.small(self.act_construction, "Construction", "construction")
        g = sk.group("Relationships")
        g.grid([(c[k], "c_" + k) for k in ("horizontal", "vertical", "parallel", "perpendicular", "equal",
                                            "tangent", "coincident", "concentric", "midpoint", "symmetric",
                                            "fix", "origin")], 4)
        g.small(self.act_auto_constrain, "Auto", "related")
        g = sk.group("Dimension")
        g.large(c["dimension"], "Smart", "dim")
        g.small(c["hdim"], "Horizontal", "hdim")
        g.small(c["vdim"], "Vertical", "vdim")
        g = sk.group("Bring In")
        g.small(self.act_project, "Project Edges", "project")
        g.small(self.act_import_dxf, "Import DXF", "import_dxf")
        g.small(self.act_construction_project, "As Construction", "construction")
        g = sk.group("Close")
        g.large(self.act_finish, "Finish", "finish")

        ft = r.page("Features")
        g = ft.group("Add")
        g.large(self.act_extrude, "Extrude", "extrude")
        g.large(self.act_revolve, "Revolve", "revolve")
        g.small(self.act_loft, "Loft", "loft")
        g.small(self.act_sweep, "Sweep", "sweep")
        g.small(self.act_helical, "Helix", "helix")
        g.small(self.act_thin_wall, "Thin Wall", "thin")
        g.small(self.act_rib, "Rib", "rib")
        g = ft.group("Remove")
        g.large(self.act_cut, "Cut", "cut")
        g.large(self.act_hole, "Hole", "hole")
        g.small(self.act_revolved_cut, "Revolved Cut", "revolve_cut")
        g.small(self.act_plane_cut, "Plane Cut", "plane_cut")
        g = ft.group("Treat")
        g.small(self.act_fillet, "Fillet", "fillet")
        g.small(self.act_chamfer, "Chamfer", "chamfer")
        g.small(self.act_shell, "Shell", "shell")
        g.small(self.act_sel_draft, "Draft", "plane_angle")
        g = ft.group("Pattern")
        g.small(self.act_linear, "Linear", "pattern_linear")
        g.small(self.act_circular, "Circular", "pattern_circular")
        g.small(self.act_mirror, "Mirror", "pattern_mirror")
        g.small(self.act_path_pattern, "Along Path", "pattern_path")
        g.small(self.act_fill_pattern, "Fill", "pattern_fill")
        g.small(self.act_fastener, "Screw / Nut", "hole")
        g.small(self.act_insert_part, "Insert Part", "import")
        g.small(self.act_text, "Text", "note")
        g = ft.group("Reference Planes")
        g.small(self.act_plane_offset, "Offset", "plane_offset")
        g.small(self.act_plane_angle, "At Angle", "plane_angle")
        g.small(self.act_plane_tangent, "Tangent", "plane_tangent")
        g.small(self.act_plane_mid, "Midplane", "plane_mid")
        g.small(self.act_plane_points, "3 Points", "plane_points")
        g.small(self.act_sketch_on_plane, "Sketch on Plane", "plane_sketch")
        g = ft.group("Body")
        g.small(self.act_boolean, "Boolean", "boolean")
        g.small(self.act_move_body, "Move / Rotate", "move")
        g.small(self.act_scale_body, "Scale", "scale")
        g.small(self.act_body_colour, "Colour", "colour")

        de = r.page("Direct Edit")
        g = de.group("Select")
        g.small(self.act_pick_faces, "Faces", "pick_faces")
        g.small(self.act_pick_edges, "Edges", "pick_edges")
        g.small(self.act_pick_both, "Both", "pick_both")
        g.small(self.act_related, "Include Related", "related")
        g.small(self.act_sel_related, "Related Faces...", "select_related")
        g = de.group("Move Faces")
        g.large(self.act_sel_pushpull, "Push/Pull", "pushpull")
        g.small(self.act_sel_upto, "Up to Face", "pushpull_upto")
        g.small(self.act_sel_symmetric, "Symmetric", "symmetric")
        g.small(self.act_sel_stretch, "Stretch", "stretch")
        g.small(self.act_drag_handle, "Drag Handle", "move")
        g.small(self.act_sel_remove, "Remove Faces", "remove_faces")
        g = de.group("Live Rules")
        g.small(self.act_rule_coplanar, "Coplanar", "rule_coplanar")
        g.small(self.act_rule_equal, "Equal Holes", "rule_equal")
        g.small(self.act_rule_concentric, "Concentric", "rule_concentric")
        g.small(self.act_rule_symmetric, "Symmetric", "rule_symmetric")
        g = de.group("Keep Related")
        g.large(self.act_sel_dim, "Dimension", "drive_dim")
        g.small(self.act_rel_coplanar, "Coplanar", "rel_coplanar")
        g.small(self.act_rel_coaxial, "Coaxial", "rel_coaxial")
        g.small(self.act_rel_offset, "Offset", "rel_offset")
        g = de.group("Holes and Rounds")
        g.small(self.act_sel_info, "Info", "info")
        g.small(self.act_sel_edit_hole, "Edit Hole", "edit_hole")
        g.small(self.act_sel_hole_pattern, "Hole Pattern", "pattern_circular")
        g.small(self.act_find_hole_patterns, "Find Patterns", "info")
        g.small(self.act_sel_thread, "Thread", "thread")
        g.small(self.act_sel_thread_shaft, "Ext. Thread", "thread")
        g.small(self.act_sel_edit_cut, "Edit Pocket", "edit_pocket")
        g.small(self.act_sel_resize_round, "Resize Round", "resize_round")
        g.small(self.act_sel_remove_feature, "Remove Feature", "remove_feature")
        g = de.group("Repair")
        g.small(self.act_merge_faces, "Clean Up Faces", "cleanup")
        g.small(self.act_mesh_features, "Mesh to Features", "mesh")
        g.small(self.act_remove, "Remove (dialog)", "remove_faces")

        asm = r.page("Assembly")
        g = asm.group("Assembly")
        g.large(self.act_new_assembly, "New", "asm_new")
        g.small(self.act_open_assembly, "Open", "asm_open")
        g.small(self.act_add_part, "Add Part", "asm_add")
        g = asm.group("Relationships")
        g.large(self.act_asm_mate, "Mate", "mate")
        g.large(self.act_asm_insert, "Insert", "insert")
        g.small(self.act_asm_align, "Align", "align")
        g.small(self.act_asm_axial, "Axial", "axial")
        g.small(self.act_asm_connect, "Connect", "connect")
        g.small(self.act_asm_parallel, "Parallel", "parallel")
        g.small(self.act_asm_angle, "Angle", "angle")
        g.small(self.act_asm_turn, "Turn", "angle")
        g.small(self.act_asm_tangent, "Tangent", "tangent")
        g.small(self.act_asm_center, "Center", "center")
        g.small(self.act_asm_rigid, "Lock", "rigid")
        g.small(self.act_asm_ground, "Ground", "ground")
        g = asm.group("Parts")
        g.large(self.act_asm_edit_part, "Edit Part", "pushpull")
        g.small(self.act_asm_back, "Back to Assembly", "asm_open")
        g.small(self.act_asm_isolate, "Hide Others", "pick_faces")
        g.small(self.act_asm_show_all, "Show All", "view_iso")
        g = asm.group("Explode")
        g.large(self.act_asm_auto_explode, "Auto Explode", "move")
        g.small(self.act_asm_explode_parts, "Explode Parts", "move")
        g.small(self.act_asm_toggle_explode, "Exploded / Assembled", "asm_open")
        g.small(self.act_asm_clear_explode, "Clear", "clear")
        g = asm.group("Check")
        g.large(self.act_asm_check, "Interference", "interference")
        g.small(self.act_asm_undo, "Remove Last", "mate_undo")
        g.small(self.act_asm_step, "Export STEP", "asm_step")
        g = asm.group("Motion")
        g.large(self.act_asm_motion, "Motion Study", "move")
        g.small(self.act_asm_couple, "Couple Mates", "angle")
        g.small(self.act_asm_uncouple, "Remove Coupling", "mate_undo")
        g.small(self.act_asm_limits, "Mate Limits", "ground")

        out = r.page("Export")
        g = out.group("Several at Once")
        g.large(self.act_export_set, "Export Set", "export_set")
        g.large(self.act_export_set_again, "Again", "export_again")
        g.small(self.act_batch, "Batch Folder", "batch")
        g = out.group("Solid")
        g.small(self.act_export, "STEP", "export_step")
        g.small(self.act_export_iges, "IGES", "export_iges")
        g.small(self.act_export_3dm, "Rhino 3DM", "export_3dm")
        g = out.group("3D Printing")
        g.small(self.act_export_stl, "STL", "export_stl")
        g.small(self.act_export_3mf, "3MF", "export_3mf")
        g = out.group("Drawings and Profiles")
        g.large(self.act_export_drawing, "Drawing", "drawing")
        g.small(self.act_export_section, "Section DXF", "export_dxf")
        g.small(self.act_sel_dxf, "Face DXF", "export_dxf")
        g.small(self.act_sel_flat, "Flat Pattern", "flat")
        g.small(self.act_export_sketch_dxf, "Sketch DXF", "export_dxf")
        g = out.group("Machining")
        g.small(self.act_sel_gcode, "Face G-code", "gcode")
        g.small(self.act_sketch_gcode, "Sketch G-code", "gcode")
        g.small(self.act_export_rough, "3D Roughing", "gcode")
        g.small(self.act_export_raster, "3D Finishing", "gcode")
        g = out.group("Bring In")
        g.large(self.act_import, "Import", "import")

        dw = r.page("Drawing")
        g = dw.group("Drawing")
        g.large(self.act_dwg_new, "New from Part", "drawing_new")
        g.small(self.act_dwg_open, "Open", "drawing_open")
        g.small(self.act_dwg_save, "Save", "save")
        g.small(self.act_dwg_close, "Close", "close_drawing")
        g = dw.group("Views")
        g.large(self.act_dwg_generate, "Standard Views", "views_all")
        g.small(self.act_dwg_add_view, "Add View", "view_add")
        g.small(self.act_dwg_scale, "Scale", "view_scale")
        g.small(self.act_dwg_hidden, "Hidden Lines", "hidden_lines")
        g.small(self._dwg_tools["section"], "Section", "section_view")
        g.small(self._dwg_tools["detail"], "Detail", "detail_view")
        g.small(self._dwg_tools["offset_section"], "Offset Section", "section_view")
        g.small(self._dwg_tools["auxiliary"], "Auxiliary", "view_add")
        g.small(self._dwg_tools["breakout"], "Broken-out", "breakout_view")
        g = dw.group("Sheets")
        g.small(self.act_dwg_sheet_add, "Add Sheet", "sheet_add")
        g.small(self.act_dwg_sheet_size, "Sheet Size", "sheet_size")
        g.small(self.act_dwg_sheet_delete, "Delete Sheet", "close_drawing")
        g = dw.group("Dimension")
        g.large(self._dwg_tools["select"], "Select", "select")
        g.large(self._dwg_tools["dimension"], "Smart", "dim")
        g.small(self._dwg_tools["horizontal"], "Horizontal", "hdim")
        g.small(self._dwg_tools["vertical"], "Vertical", "vdim")
        g.small(self._dwg_tools["aligned"], "Aligned", "dim")
        g.small(self._dwg_tools["radius"], "Radius", "dim_radius")
        g.small(self._dwg_tools["diameter"], "Diameter", "dim_diameter")
        g.small(self._dwg_tools["angle"], "Angle", "dim_angle")
        g.small(self._dwg_tools["ordinate_x"], "Ordinate X", "ordinate")
        g.small(self._dwg_tools["ordinate_y"], "Ordinate Y", "ordinate")
        g = dw.group("Tolerance")
        g.large(self._dwg_tools["fcf"], "GD&&T Frame", "gdt")
        g.small(self._dwg_tools["datum"], "Datum", "datum")
        g.small(self._dwg_tools["finish"], "Surface Finish", "finish")
        g.small(self._dwg_tools["centerline"], "Centre Line", "centerline")
        g = dw.group("Callouts")
        g.large(self._dwg_tools["hole"], "Hole", "hole_callout")
        g.large(self.act_dwg_callouts, "All Holes", "hole_callout")
        g.small(self._dwg_tools["note"], "Note", "note")
        g.small(self._dwg_tools["leader"], "Leader", "leader")
        g.small(self._dwg_tools["balloon"], "Balloon", "balloon")
        g = dw.group("Assembly")
        g.small(self.act_dwg_parts_list, "Parts List", "title_block")
        g.small(self.act_dwg_balloon_parts, "Balloon Parts", "balloon")
        g = dw.group("Edit")
        g.small(self.act_dwg_undo, "Undo", "undo")
        g.small(self.act_dwg_redo, "Redo", "redo")
        g.small(self.act_dwg_delete, "Delete", "remove_faces")
        g.small(self.act_dwg_edit, "Edit Text", "note")
        g.small(self.act_dwg_refresh, "Refresh", "refresh")
        g = dw.group("Sheet Info")
        g.small(self.act_dwg_title, "Title Block", "title_block")
        g.small(self.act_dwg_style, "Units", "style")
        g = dw.group("Output")
        g.large(self.act_dwg_pdf, "PDF", "pdf")
        g.small(self.act_dwg_dxf, "DXF", "export_dxf")

        vw = r.page("View")
        g = vw.group("Orient")
        names = ("front", "back", "right", "left", "top", "bottom", "iso")
        for act, name in zip(self._view_actions, names):
            (g.large if name == "iso" else g.small)(act, act.text().replace("&", ""), "view_" + name)
        g = vw.group("Display")
        g.large(self.act_fit, "Fit", "fit")
        g.small(self.act_persp, "Perspective", "persp")
        g.small(self.act_grid, "Grid", "grid")
        g.small(self.act_material, "Material", "material")

        bar = QToolBar("Ribbon")
        bar.setObjectName("Ribbon")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setStyleSheet("QToolBar#Ribbon { border: none; padding: 0; spacing: 0; background: #eef2f6; }")
        bar.addWidget(r)
        bar.toggleViewAction().setEnabled(False)
        self.addToolBar(bar)
        r.show_page("Home")
        r.currentChanged.connect(self._on_ribbon_page)
        self._sync_drawing_actions()
        # the bar over the model: views on the left, picking and measuring on the right
        vb = self._view_bar
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        vb.addWidget(spacer)
        vb.addActions([self.act_fit, *self._view_actions[-1:], self._view_actions[0], self._view_actions[4],
                       self._view_actions[2]])
        vb.addSeparator()
        vb.addActions([self.act_persp, self.act_grid])
        vb.addSeparator()
        vb.addActions([self.act_pick_faces, self.act_pick_edges, self.act_pick_both, self.act_measure,
                       self.act_clear_sel])

    # ---- Claude ---------------------------------------------------------------------------
    def _selection_text(self) -> str:
        """What the user has picked, for Claude: body ids and face/edge rules."""
        parts = []
        for fid, sub in getattr(self, "_picked", []):
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError:
                continue
            body = self.session.document.find(fid)
            parts.append(f"{kind} on body {fid} ({body.name if body else '?'}): {json.dumps(rule)}")
        return "; ".join(parts)

    def claude_settings(self) -> None:
        from forgecad.ai import settings as ai_settings
        from forgecad.ui.claude_panel import ClaudeSettingsDialog
        dlg = ClaudeSettingsDialog(ai_settings.load(self._claude_settings), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        values = dlg.values()
        try:
            ai_settings.save(values, self._claude_settings)
        except OSError as exc:
            self._say(f"Could not save the Claude settings: {exc}")
            return
        self._claude_dock.setVisible(values["enabled"])
        self._say("Claude settings saved." + ("" if values["api_key"] or values.get("key_from_env")
                                              else " Add an API key to use the assistant."))

    # ---- keyboard shortcuts ---------------------------------------------------------------
    def _setup_shortcuts(self, path: str | None) -> None:
        from forgecad.ui.shortcuts import ShortcutError, ShortcutManager
        if path is None:
            from forgecad.app_info import user_data_dir
            path = str(user_data_dir() / "shortcuts.json")
        self.shortcuts = ShortcutManager(path)
        self.shortcuts.collect(self, self.menuBar())
        try:
            skipped = self.shortcuts.load()
        except ShortcutError as exc:
            log.warning("Shortcuts not loaded: %s", exc)
            self._say(f"Your keyboard shortcuts were not loaded: {exc} The defaults are in use.")
            return
        if skipped:
            self._say("Some saved shortcuts are for commands this version does not have: " + ", ".join(skipped) + ".")

    def edit_shortcuts(self) -> None:
        from forgecad.ui.shortcuts_dialog import ShortcutsDialog
        ShortcutsDialog(self.shortcuts, self).exec()

    def show_shortcut_list(self) -> None:
        rows = sorted((c["menu"], c["name"], self.shortcuts.keys(cid)) for cid, c in self.shortcuts.commands.items()
                      if self.shortcuts.keys(cid))
        self._say("Keyboard shortcuts (change them in Tools > Keyboard Shortcuts):\n" +
                  "\n".join(f"{keys:>14}  {name}  ({menu})" for menu, name, keys in rows))

    def show_about(self) -> None:
        from forgecad import __version__
        from forgecad.app_info import LEGAL_NOTICE
        QMessageBox.about(self, f"About {APP_NAME}", f"{APP_NAME} {__version__}\n"
                          f"Geometry kernel: {self.kernel.name} ({self.kernel.version()})\n\n{LEGAL_NOTICE}")

    # --- plumbing ---------------------------------------------------------
    def _say(self, text: str) -> None:
        self.messages.appendPlainText(text)
        self.statusBar().showMessage(text, 15000)

    def _run(self, operation: Callable):
        """Run a user operation; turn errors into messages, never tracebacks."""
        try:
            return operation()
        except ForgeCadError as exc:
            self._say(f"Not done: {exc}")
            QMessageBox.warning(self, APP_NAME, str(exc))
        except Exception:
            log.exception("Unexpected error in a user operation")
            self._say("An unexpected internal error occurred. Details were written to the log.")
            QMessageBox.critical(self, APP_NAME,
                                 "An unexpected internal error occurred. Your document was not changed "
                                 "by this operation. Details were written to the log file.")
        return None

    # --- autosave / recovery --------------------------------------------
    def autosave(self) -> bool:
        """Write the recovery copy if there are unsaved changes since the last one."""
        if self._slot is None:
            return False
        doc = self.session.document
        marker = (id(self.session), len(self.session.bus.log), doc.dirty)
        if not doc.dirty:
            if self._slot.last_marker is not None:
                self._slot.clear()
            return False
        if marker == self._slot.last_marker:
            return False
        try:
            self._slot.write(doc, marker)
            return True
        except (ForgeCadError, OSError) as exc:
            log.warning("Autosave failed: %s", exc)
            self.statusBar().showMessage(f"Autosave failed: {exc}", 10000)
            return False

    def offer_recovery(self) -> bool:
        """Offer to restore work left by a crashed session. Returns True if restored."""
        if self.recovery_store is None:
            return False
        entries = self.recovery_store.orphans()
        if not entries:
            return False
        entry = entries[0]
        more = f"\n\n{len(entries) - 1} older recovery file(s) will be offered next time." if len(entries) > 1 else ""
        box = QMessageBox(QMessageBox.Icon.Question, APP_NAME,
                          f"{APP_NAME} did not close normally last time.\n\nRecover unsaved work from "
                          f"{entry.describe()}?{more}", parent=self)
        restore = box.addButton("Recover", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Decide Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is discard:
            self.recovery_store.discard(entry)
            self._say(f"Discarded recovery file for {entry.name}.")
            return False
        if box.clickedButton() is not restore:
            return False
        session = self._run(lambda: self.recovery_store.restore(entry, self.kernel))
        if session is None:
            return False
        self._set_session(session)
        self.autosave()                         # our own slot now holds the work
        self.recovery_store.discard(entry)
        self._say(f"Recovered {entry.name}. Save it to keep the changes.")
        return True

    def _set_session(self, session: Session) -> None:
        self._assembly = None            # an assembly view is replaced by whatever opens next
        if hasattr(self, "claude"):
            self.claude.session_changed()
        if hasattr(self, "_assembly_dock"):
            self._assembly_dock.hide()
        if self._slot is not None:
            self._slot.clear()
        self.session = session
        self._active_sketch = ""
        self._last_summary = ""
        session.subscribe(self._refresh)
        self.stack.setCurrentWidget(self.viewport)
        self.canvas.set_sketch(None)
        self._refresh()
        self.viewport.fit()
        for warning in session.load_warnings:
            self._say("Warning: " + warning)

    def _refresh(self) -> None:
        doc = self.session.document
        self.setWindowTitle(f"{doc.name}{'*' if doc.dirty else ''} - {APP_NAME}")
        self._units_label.setText(f"Units: {doc.units}")
        if self._active_sketch and not isinstance(doc.find(self._active_sketch), SketchFeature):
            self._active_sketch = ""   # e.g. the sketch was undone away
        in_sketch = bool(self._active_sketch)
        self.stack.setCurrentWidget(self.canvas if in_sketch else self.viewport)
        if in_sketch:
            sketch = doc.find(self._active_sketch).sketch
            analysis = sketch.analysis()
            self.canvas.set_sketch(sketch, analysis)
            self.constraints.show_sketch(sketch, analysis)
        else:
            self.canvas.set_sketch(None)
            self.constraints.show_sketch(None, None)
        from forgecad.core.materials import DEFAULT_MATERIAL
        self.props.material = doc.properties.get("material", DEFAULT_MATERIAL)
        self.tree.populate(doc)
        self.props.show_feature(doc.find(self.tree.selected_id()))
        self.variables.show_variables(doc.variables)
        self.viewport.show_document(doc)

        bus = self.session.bus
        self.act_undo.setEnabled(bus.can_undo())
        self.act_redo.setEnabled(bus.can_redo())
        self.act_undo.setText(f"&Undo {bus.undo_label()}".rstrip())
        self.act_redo.setText(f"&Redo {bus.redo_label()}".rstrip())
        for act in self._sketch_actions:
            act.setEnabled(in_sketch)
        if in_sketch != getattr(self, "_was_sketching", None):
            self._was_sketching = in_sketch
            self._constraints_dock.setVisible(in_sketch)
            self.ribbon.show_page("Sketch" if in_sketch else "Home")
        for act in (*self._view_actions, self.act_fit, self.act_persp, self.act_grid, self.act_clear_sel,
                    self.act_sel_pushpull, self.act_sel_remove, self.act_sel_fillet, self.act_sel_chamfer,
                    self.act_sel_shell, self.act_sel_draft, self.act_sel_sketch, self.act_sel_upto,
                    self.act_sel_info, self.act_sel_remove_feature, self.act_sel_dxf, self.act_sel_gcode,
                    self.act_measure, self.act_sel_flat, self.act_sel_edit_hole, self.act_sel_stretch,
                    self.act_sel_hole_pattern, self.act_find_hole_patterns,
                    self.act_sel_resize_round, self.act_sel_edit_cut, self.act_sel_related, self.act_sel_dim,
                       self.act_rel_coplanar, self.act_rel_coaxial, self.act_rel_offset,
                    self.act_sel_symmetric, self.act_sel_thread):
            act.setEnabled(not in_sketch)
        has_sketch = any(isinstance(f, SketchFeature) for f in doc.features)
        has_body = bool(doc.bodies())
        self.act_extrude.setEnabled(has_sketch)
        self.act_revolve.setEnabled(has_sketch)
        self.act_helical.setEnabled(has_sketch)
        self.act_cut.setEnabled(has_sketch and has_body)
        self.act_revolved_cut.setEnabled(has_sketch and has_body)
        self.act_boolean.setEnabled(len(doc.bodies()) >= 2)
        for act in self._body_actions:
            act.setEnabled(has_body)
        for act in self._export_actions:
            act.setEnabled(bool(doc.valid_bodies()))
        self._sync_tool_actions(self.canvas.tool())

        summary = self.session.report.summary()
        if summary != self._last_summary:
            self._last_summary = summary
            self._say(summary)

    def _sync_tool_actions(self, tool: str) -> None:
        self._tool_actions[tool].setChecked(True)

    def _on_viewport_failed(self, message: str) -> None:
        self._say(message)
        QMessageBox.warning(self, APP_NAME, message)

    # --- tree -------------------------------------------------------------
    def _on_tree_selection(self, feature_id: str) -> None:
        self.props.show_feature(self.session.document.find(feature_id) if feature_id else None)

    def _on_tree_activated(self, feature_id: str) -> None:
        if isinstance(self.session.document.find(feature_id), SketchFeature):
            self._enter_sketch(feature_id)

    def _on_tree_menu(self, feature_id: str, global_pos) -> None:
        feature = self.session.document.find(feature_id)
        if feature is None:
            return
        menu = QMenu(self)
        if isinstance(feature, SketchFeature):
            menu.addAction("Edit Sketch", lambda: self._enter_sketch(feature_id))
            menu.addAction("Extrude...", lambda: self.extrude(feature_id))
        menu.addAction("Drive by Expression...", lambda: self._bind_parameter(feature_id))
        toggle = "Unsuppress" if feature.suppressed else "Suppress"
        menu.addAction(toggle, lambda: self._run(lambda: self.session.execute(
            SetSuppressed(feature_id, not feature.suppressed))))
        menu.addAction("Delete", lambda: self._run(lambda: self.session.execute(DeleteFeature(feature_id))))
        menu.exec(global_pos)

    # --- parametric variables --------------------------------------------
    def _edit_variable(self, name: str, expression: str) -> None:
        if not name:
            name, ok = QInputDialog.getText(self, "New variable", "Name (letters, digits, _):")
            if not ok or not name.strip():
                return
            name = name.strip()
        expr, ok = QInputDialog.getText(self, f"Variable {name}",
                                        "Value or expression (e.g. 40, width/2, 1.5in, sqrt(a**2+b**2)):",
                                        text=expression)
        if ok and expr.strip():
            self._run(lambda: self.session.execute_dict(
                {"command": "set_variable", "variable": name, "expression": expr.strip()}))

    def _bind_parameter(self, feature_id: str) -> None:
        doc = self.session.document
        feature = doc.find(feature_id)
        choices: dict[str, str] = {}
        for spec in feature.param_specs():
            if spec.kind in ("length", "angle"):
                choices[spec.label] = spec.name
        sketch = getattr(feature, "sketch", None)
        if sketch is not None:
            for c in sketch.constraints.values():
                if c.is_dimension:
                    choices[f"Dimension {c.label()} ({c.id})"] = f"constraint:{c.id}"
        if not choices:
            self._say(f"'{feature.name}' has no numbers that can be driven by an expression.")
            return
        label, ok = QInputDialog.getItem(self, "Drive by expression", "Parameter:", list(choices), 0, False)
        if not ok:
            return
        param = choices[label]
        current = doc.bindings.get(feature_id, {}).get(param, "")
        names = ", ".join(doc.variables) or "none yet - add some in the Variables panel"
        expr, ok = QInputDialog.getText(self, "Drive by expression",
                                        f"Expression (variables: {names}).\nLeave empty to stop driving it:",
                                        text=current)
        if ok:
            self._run(lambda: self.session.execute_dict({"command": "bind_parameter", "feature_id": feature_id,
                                                         "param": param, "expression": expr.strip()}))

    # --- sketching --------------------------------------------------------
    def new_sketch(self) -> None:
        dialog = PlaneDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        plane, offset = dialog.value()
        result = self._run(lambda: self.session.execute(CreateSketch(plane=plane, offset=offset)))
        if result:
            self._enter_sketch(result["feature_id"])
            self.canvas.set_tool("rectangle")

    def _enter_sketch(self, feature_id: str) -> None:
        self._active_sketch = feature_id
        self.canvas.set_tool("select")
        self._refresh()
        self.tree.populate(self.session.document, feature_id)
        self.props.show_feature(self.session.document.find(feature_id))
        self.canvas.setFocus()
        name = self.session.document.find(feature_id).name
        self._say(f"Editing {name}. Draw with Line (L), Rectangle (R), Circle (C), Arc (A) or Polygon; Ctrl+Enter finishes.")

    def finish_sketch(self) -> None:
        if not self._active_sketch:
            return
        sketch = self.session.document.find(self._active_sketch)
        self._active_sketch = ""
        self._refresh()
        self.viewport.fit()
        if sketch is not None:
            self._say(f"Finished {sketch.name}. Constraints: {sketch.sketch.constraint_status()}.")

    def _edit_constraint_value(self, constraint_id: str) -> None:
        feature = self.session.document.find(self._active_sketch)
        c = feature.sketch.constraints.get(constraint_id) if feature else None
        if c is None or not c.is_dimension:
            return
        unit = "degrees" if c.type == "angle" else "mm"
        value = self._value("Dimension", f"{c.label().split(' ')[0]} ({unit}):",
                            abs(c.value) if c.type != "angle" else c.value)
        if value is not None:
            self._sketch_cmd(SetConstraintValue, constraint_id, value)

    def constrain(self, kind: str) -> None:
        """Turn the current selection into a constraint of the requested kind."""
        feature = self.session.document.find(self._active_sketch)
        if feature is None:
            return
        sk = feature.sketch
        sel = self.canvas.selected_ids()
        lines = [i for i in sel if i in sk.lines]
        rounds = [i for i in sel if i in sk.circles or i in sk.arcs]
        points = [i for i in sel if i in sk.points]
        plan = self._plan_constraint(kind, sk, lines, rounds, points)
        if plan is None:
            needs = {"horizontal": "one or more lines", "vertical": "one or more lines",
                     "parallel": "two lines", "perpendicular": "two lines",
                     "equal": "two lines, or two circles/arcs", "tangent": "a line or circle/arc and a circle/arc",
                     "coincident": "two points, or a point and a line/circle", "concentric": "two circles/arcs",
                     "fix": "one or more points", "origin": "one point",
                     "midpoint": "a point and a line", "symmetric": "two points and a line (the axis)",
                     "dimension": "a line, a circle/arc, two points, or two lines",
                     "horizontal_distance": "two points", "vertical_distance": "two points"}[kind]
            self._say(f"Select {needs} first (click points and geometry; Shift adds to the selection).")
            return
        for ctype, refs, needs_value in plan:
            value = None
            if needs_value:
                from forgecad.sketch.constraints import measure
                current = measure(sk, ctype, tuple(refs))
                unit = "degrees" if ctype == "angle" else "mm"
                shown = current if ctype == "angle" else abs(current)
                value = self._value("Dimension", f"{ctype.replace('_', ' ').capitalize()} ({unit}):", shown)
                if value is None:
                    return
            if self._run(lambda: self.session.execute(AddConstraint(self._active_sketch, ctype, list(refs), value))) is None:
                return
        self.canvas.clear_selection()

    @staticmethod
    def _plan_constraint(kind, sk, lines, rounds, points):
        """List of (type, refs, needs_value) or None if the selection does not fit."""
        if kind in ("horizontal", "vertical") and lines and not rounds and not points:
            return [(kind, [lid], False) for lid in lines]
        if kind in ("parallel", "perpendicular") and len(lines) == 2 and not rounds and not points:
            return [(kind, lines, False)]
        if kind == "equal" and not points:
            if len(lines) == 2 and not rounds:
                return [("equal_length", lines, False)]
            if len(rounds) == 2 and not lines:
                return [("equal_radius", rounds, False)]
        if kind == "tangent" and not points and len(lines) + len(rounds) == 2 and rounds:
            return [("tangent", (lines + rounds) if lines else rounds, False)]
        if kind == "coincident":
            if len(points) == 2 and not lines and not rounds:
                return [("coincident", points, False)]
            if len(points) == 1 and len(lines) == 1 and not rounds:
                return [("point_on_line", [points[0], lines[0]], False)]
            if len(points) == 1 and len(rounds) == 1 and not lines:
                return [("point_on_circle", [points[0], rounds[0]], False)]
        if kind == "midpoint" and len(points) == 1 and len(lines) == 1 and not rounds:
            return [("midpoint", [points[0], lines[0]], False)]
        if kind == "symmetric" and len(points) == 2 and len(lines) == 1 and not rounds:
            return [("symmetric", [points[0], points[1], lines[0]], False)]
        if kind == "concentric" and len(rounds) == 2 and not lines and not points:
            return [("concentric", rounds, False)]
        if kind == "fix" and points and not lines and not rounds:
            return [("fix", [p], False) for p in points]
        if kind == "origin" and len(points) == 1 and not lines and not rounds:
            return [("coincident", [points[0], "origin"], False)]
        if kind in ("horizontal_distance", "vertical_distance") and len(points) == 2 and not lines and not rounds:
            return [(kind, points, True)]
        if kind == "dimension":
            if len(lines) == 1 and not rounds and not points:
                return [("length", lines, True)]
            if len(rounds) == 1 and not lines and not points:
                return [("diameter" if rounds[0] in sk.circles else "radius", rounds, True)]
            if len(points) == 2 and not lines and not rounds:
                return [("distance", points, True)]
            if len(lines) == 2 and not rounds and not points:
                return [("angle", lines, True)]
        return None

    def _sketch_cmd(self, command_cls, *args) -> None:
        if self._active_sketch:
            self._run(lambda: self.session.execute(command_cls(self._active_sketch, *args)))

    def fillet_corner(self) -> None:
        feature = self.session.document.find(self._active_sketch)
        if feature is None:
            return
        points = [i for i in self.canvas.selected_ids() if i in feature.sketch.points]
        if len(points) != 1:
            self._say("Select one corner point where two lines meet, then choose Fillet Corner.")
            return
        radius = self._value("Fillet corner", "Radius (mm):", 2.0, 0.0001)
        if radius is not None:
            self._sketch_cmd(FilletCorner, points[0], radius)

    def _choose_polygon(self) -> None:
        sides, ok = QInputDialog.getInt(self, "Polygon", "Number of sides:", self.canvas.polygon_sides, 3, 128)
        if ok:
            self.canvas.polygon_sides = sides
            self.canvas.set_tool("polygon")
        else:
            self._sync_tool_actions(self.canvas.tool())

    def _edit_point(self, point_id: str) -> None:
        feature = self.session.document.find(self._active_sketch)
        if feature is None or point_id not in feature.sketch.points:
            return
        p = feature.sketch.points[point_id]
        dialog = PointDialog(p.x, p.y, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._sketch_cmd(MoveSketchPoint, point_id, *dialog.value())

    def _edit_circle(self, circle_id: str) -> None:
        feature = self.session.document.find(self._active_sketch)
        if feature is None or circle_id not in feature.sketch.circles:
            return
        diameter = self._value("Circle", "Diameter (mm):", 2 * feature.sketch.circles[circle_id].radius, 0.0001)
        if diameter is not None:
            self._sketch_cmd(SetCircleRadius, circle_id, diameter / 2)

    def _on_rectangle_drawn(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run(lambda: self.session.execute(AddRectangle(self._active_sketch, x1, y1, x2, y2)))

    def _on_circle_drawn(self, cx: float, cy: float, radius: float) -> None:
        self._run(lambda: self.session.execute(AddCircle(self._active_sketch, cx, cy, radius)))

    def _on_sketch_delete(self, entity_ids: list) -> None:
        feature = self.session.document.find(self._active_sketch)
        if feature is None:
            return
        ids = [e for e in entity_ids if e in feature.sketch.entity_ids()]
        if ids:
            self._run(lambda: self.session.execute(RemoveSketchEntities(self._active_sketch, ids)))

    def rectangle_by_size(self) -> None:
        dialog = RectangleDialog(self)
        if self._active_sketch and dialog.exec() == QDialog.DialogCode.Accepted:
            self._on_rectangle_drawn(*dialog.value())

    def circle_by_size(self) -> None:
        dialog = CircleDialog(self)
        if self._active_sketch and dialog.exec() == QDialog.DialogCode.Accepted:
            self._on_circle_drawn(*dialog.value())

    # --- modeling ---------------------------------------------------------
    def _target_sketch(self, sketch_id: str = ""):
        doc = self.session.document
        candidates = [sketch_id, self._active_sketch, self.tree.selected_id()]
        candidates += [f.id for f in reversed(doc.features)]
        return next((doc.find(c) for c in candidates if isinstance(doc.find(c), SketchFeature)), None)

    def _after_create(self, result) -> None:
        doc = self.session.document
        if result:
            self.tree.populate(doc, result["feature_id"])
            self.props.show_feature(doc.find(result["feature_id"]))
            self.viewport.fit()
        else:
            self._refresh()

    def extrude(self, sketch_id: str = "", operation: str = "new") -> None:
        target = self._target_sketch(sketch_id)
        if target is None:
            QMessageBox.information(self, APP_NAME, "Create a sketch first, then extrude it.")
            return
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        dialog = ExtrudeDialog(target.name, self, bodies, operation)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        distance, reverse, symmetric, op, body = dialog.value()
        self._active_sketch = ""
        self._after_create(self._run(lambda: self.session.execute(
            CreateExtrude(target.id, distance, reverse, symmetric, op, body))))

    def revolve(self, sketch_id: str = "", operation: str = "new") -> None:
        target = self._target_sketch(sketch_id)
        if target is None:
            QMessageBox.information(self, APP_NAME, "Create a sketch first, then revolve it.")
            return
        sk = target.sketch
        lines = [(lid, f"Line {lid}" + (" (construction)" if lid in sk.construction else ""))
                 for lid in sk.lines]
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        dialog = RevolveDialog(target.name, lines, self, bodies, operation)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        axis, angle, reverse, op, body = dialog.value()
        self._active_sketch = ""
        self._after_create(self._run(lambda: self.session.execute(
            CreateRevolve(target.id, axis, angle, reverse, op, body))))

    def helical_sweep(self) -> None:
        target = self._target_sketch("")
        if target is None:
            QMessageBox.information(self, APP_NAME, "Draw the profile in a sketch first (in a plane through the axis).")
            return
        from forgecad.ui.dialogs import HelicalSweepDialog
        sk = target.sketch
        lines = [(lid, f"Line {lid}" + (" (construction)" if lid in sk.construction else "")) for lid in sk.lines]
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        dialog = HelicalSweepDialog(target.name, lines, self, bodies)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        params = {"command": "create_helical_sweep", "sketch_id": target.id, **dialog.value()}
        self._active_sketch = ""
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def thread_hole_selection(self) -> None:
        found = self._picked_feature()
        if not found:
            return
        body_id, feature = found
        if feature["kind"] != "hole":
            self._say("That is a boss, not a hole.")
            return
        from forgecad.features.builtin import THREAD_SIZES
        labels = [label for _v, label in THREAD_SIZES[1:]] + ["Custom pitch"]
        d = feature["info"]["diameter"]
        # Suggest the size whose tap drill is closest to this hole (metric first on a tie).
        from forgecad.core.threads import THREADS
        guess = min(range(len(THREAD_SIZES) - 1), key=lambda i: abs(THREADS[THREAD_SIZES[i + 1][0]]["tap_drill"] - d))
        choice, ok = QInputDialog.getItem(self, "Thread hole", f"Thread for this Ø{d:g} mm hole:", labels, guess, False)
        if not ok:
            return
        params = {"command": "thread_hole", "target": body_id, "face": self._picked_rules("face")[1]}
        if choice == "Custom pitch":
            pitch = self._value("Thread hole", "Pitch (mm):", 1.0, 0.001)
            if pitch is None:
                return
            params.update(size="custom", pitch=pitch)
        else:
            params["size"] = THREAD_SIZES[labels.index(choice) + 1][0]
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def thread_shaft_selection(self) -> None:
        """An external thread on the picked round shaft face, from its free end."""
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if rule.get("select") != "cylinder":
            self._say("Pick the round outside face of a shaft or pin.")
            return
        from forgecad.core.threads import THREADS
        from forgecad.features.builtin import THREAD_SIZES
        labels = [label for _v, label in THREAD_SIZES[1:]] + ["Custom pitch"]
        d = 2 * float(rule.get("radius", 0.0))
        guess = min(range(len(THREAD_SIZES) - 1), key=lambda i: abs(THREADS[THREAD_SIZES[i + 1][0]]["major"] - d))
        choice, ok = QInputDialog.getItem(self, "External thread", f"Thread for this Ø{d:g} mm shaft:", labels,
                                          guess, False)
        if not ok:
            return
        length = self._value("External thread", "Thread length from the end (mm, 0 = whole shaft):", 0.0, 0.0)
        if length is None:
            return
        params = {"command": "thread_shaft", "target": body_id, "face": rule, "length": length}
        if choice == "Custom pitch":
            pitch = self._value("External thread", "Pitch (mm):", 1.0, 0.001)
            if pitch is None:
                return
            params.update(size="custom", pitch=pitch)
        else:
            params["size"] = THREAD_SIZES[labels.index(choice) + 1][0]
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def fastener(self) -> None:
        from forgecad.ui.dialogs import FastenerDialog
        dialog = FastenerDialog(self.session.document.units, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        params = {"command": "create_fastener", **dialog.values()}
        result = self._run(lambda: self.session.execute_dict(params))
        self._after_create(result)
        if result:
            self._say(f"Made {result['callout']} ({dialog.kind.currentText().lower()}).")

    def text_on_face(self) -> None:
        """Engrave or raise text on the picked flat face."""
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if rule.get("select") != "plane":
            self._say("Pick one flat face for the text.")
            return
        text, ok = QInputDialog.getText(self, "Text", "Text:", text="")
        if not ok or not text.strip():
            return
        height = self._value("Text", "Letter height (mm):", 5.0, 0.01)
        if height is None:
            return
        depth = self._value("Text", "Depth (mm):", 0.5, 0.001)
        if depth is None:
            return
        how, ok = QInputDialog.getItem(self, "Text", "Engrave or raise:", ["Engrave (cut in)", "Raise (emboss)"], 0,
                                       False)
        if not ok:
            return
        self._after_create(self._run(lambda: self.session.execute_dict(
            {"command": "create_text", "target": body_id, "face": rule, "text": text, "height": height,
             "depth": depth, "operation": "cut" if how.startswith("Engrave") else "add"})))
        self._say("Text placed at the face's centre: move, turn, change the font or size in Properties.")

    def insert_part(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Insert part", "", "ForgeCAD part (*.fcad)")
        if not path:
            return
        values = []
        for label in ("Move X (mm):", "Move Y (mm):", "Move Z (mm):"):
            v = self._value("Insert part", label, 0.0, -1e6)
            if v is None:
                return
            values.append(v)
        self._after_create(self._run(lambda: self.session.execute_dict(
            {"command": "insert_part", "path": path, "dx": values[0], "dy": values[1], "dz": values[2]})))
        self._say("Inserted. Model > Boolean > Subtract (tick Keep tool bodies) cuts it out of another body "
                  "and keeps it.")

    def boolean(self) -> None:
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        if len(bodies) < 2:
            QMessageBox.information(self, APP_NAME, "A Boolean needs at least two bodies.")
            return
        dialog = BooleanDialog(bodies, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        op, target, tools = dialog.value()
        keep = dialog.keep.isChecked()
        self._after_create(self._run(lambda: self.session.execute(CreateBoolean(op, target, tools, keep))))

    def hole(self) -> None:
        target = self._target_sketch()
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        if target is None or not bodies:
            QMessageBox.information(self, APP_NAME, "Holes need a body and a sketch with circles marking "
                                    "the hole positions (e.g. a sketch on the top face's plane).")
            return
        dialog = HoleDialog(target.name, bodies, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        r = dialog.result()
        command = CreateHole(sketch_id=target.id, **r)
        self._active_sketch = ""
        self._after_create(self._run(lambda: self.session.execute(command)))

    def direct_edit(self, push_pull: bool) -> None:
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        if not bodies:
            return
        dialog = FaceRuleDialog("Push/pull faces" if push_pull else "Remove faces", bodies, push_pull, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target, faces, distance = dialog.result()
        command = CreatePushPull(target, faces, distance) if push_pull else CreateRemoveFaces(target, faces)
        result = self._run(lambda: self.session.execute(command))
        self._after_create(result)
        if result:
            f = self.session.document.find(result["feature_id"])
            if f.status.name == "OK":
                self._say(f"{f.name}: {f.face_count} face(s).")

    # --- picking in the 3D view --------------------------------------------
    def _set_pick(self, mode: str) -> None:
        self.viewport.set_pick_mode(mode)

    def _on_pick(self, picked: list) -> None:
        self._picked = list(picked)
        self._related = None
        self._describe_pick()
        self._update_handle()

    # ---- drag handle -----------------------------------------------------------------------
    def _update_handle(self) -> None:
        """Show the drag handle on the first picked flat face while Drag Handle is on."""
        from forgecad.ui.handle import DragHandle
        self._handle_target = None
        hide = getattr(self.viewport, "hide_handle", None)
        if not self.act_drag_handle.isChecked() or not self._picked or hide is None:
            if hide:
                hide()
            return
        faces = [(fid, sub) for fid, sub in self._picked if self.kernel.selector_for(sub)[0] == "face"]
        picked = self._picked_rules("face") if faces else None
        if picked is None:
            hide()
            return
        body_id, rule = picked
        body = self.session.document.find(body_id)
        first = self.kernel.selector_for(faces[0][1])[1]
        bb = self.kernel.signature(body.result).bbox
        size = max(2.0, 0.3 * max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]))
        try:
            frame = self.kernel.face_frame(body.result, first)
            handle = DragHandle(frame.origin, frame.normal, frame.x_dir, size)
        except ForgeCadError:
            handle = self._round_handle(body, first, faces[0][1], size)
            if handle is None:
                self._say("The drag handle goes on a flat face, a hole wall or a fillet: pick one.")
                hide()
                return
            rule = first
        self._handle_target = (body_id, rule, handle)
        self.viewport.show_handle(self._handle_target[2])
        self._say("Drag an arrow to push/pull (blue) or slide (orange, green) the face, a ring to tilt it; "
                  "Shift for fine steps.")

    def _round_handle(self, body, rule: dict, sub, size: float):
        """A one-arrow handle on a hole wall (changes the diameter) or a fillet (its radius)."""
        import numpy as np
        from forgecad.ui.handle import DragHandle
        kind = "round"
        try:
            found = self.kernel.find_feature(body.result, rule)
            if found["kind"] == "hole":
                kind = "hole"
            elif found["kind"] == "boss":
                return None
        except ForgeCadError:
            pass
        try:
            geo = self.kernel.mate_geometry(body.result, rule)
        except ForgeCadError:
            return None
        if geo.get("kind") != "axis":
            return None
        p, d, r = np.array(geo["point"], float), np.array(geo["dir"], float), float(geo["radius"])
        d /= np.linalg.norm(d)
        b = self.kernel.signature(sub).bbox
        mid = np.array([(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2])
        on_axis = p + ((mid - p) @ d) * d
        out = mid - on_axis
        if np.linalg.norm(out) < 1e-9 * max(1.0, r):    # a whole hole: its middle is on the axis
            ref = np.array([0.0, 0.0, 1.0]) if abs(d[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            out = ref - (ref @ d) * d
        out /= np.linalg.norm(out)
        centre = on_axis + r * out
        return DragHandle(tuple(centre), tuple(out), tuple(d), max(2.0, min(size, 4 * r + 5)), kind, r)

    def _handle_clicked(self, part: str) -> None:
        """A click on a handle arrow (no drag): type the exact distance, angle or size."""
        if self._handle_target is None:
            return
        body_id, rule, handle = self._handle_target
        if handle.round_kind == "hole":
            v = self._value("Hole", "New diameter (mm):", 2 * handle.radius, 0.001)
            value = None if v is None else v / 2 - handle.radius
        elif handle.round_kind:
            v = self._value("Round", "New radius (mm):", handle.radius, 0.001)
            value = None if v is None else v - handle.radius
        elif part in ("ru", "rv"):
            value = self._value("Tilt", "Tilt (degrees):", 0.0, -360.0)
        else:
            value = self._value("Move face", "Distance (mm, along the arrow):", 0.0, -1e6)
        if not value:
            return
        try:
            params = handle.command(part, value, body_id, rule)
        except ValueError as exc:
            self._say(str(exc))
            return
        self._say(handle.describe(part, value))
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def _snapped(self, part: str, value: float, fine: bool) -> float:
        from forgecad.ui.handle import DragHandle
        return DragHandle.snap(part, value, fine, self.session.document.units == "inch")

    def _handle_dragging(self, part: str, value: float, fine: bool) -> None:
        if self._handle_target is not None:
            self.statusBar().showMessage(self._handle_target[2].describe(part, self._snapped(part, value, fine)))

    def _handle_dragged(self, part: str, value: float, fine: bool) -> None:
        if self._handle_target is None:
            return
        body_id, rule, handle = self._handle_target
        value = self._snapped(part, value, fine)
        if not value:
            self._say("No change (drag further, or hold Shift for small steps).")
            return
        try:
            params = handle.command(part, value, body_id, rule)
        except ValueError as exc:
            self._say(str(exc))
            return
        self._say(handle.describe(part, value))
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def _picked_rules(self, want: str):
        """(body id, combined rule) for the picked faces or edges, or None with a message.
        After Select Related Faces, faces come from that rule until the next pick."""
        if want == "face" and self._related is not None:
            return self._related[0], self._related[1]
        items = []
        for fid, sub in self._picked:
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError as exc:
                self._say(str(exc))
                continue
            if kind == want:
                if want == "face" and self.act_related.isChecked():
                    rule = {k: v for k, v in rule.items() if k != "within"}
                items.append((fid, rule))
        if not items:
            self._say(f"Select one or more {want}s in the 3D view first (click; Shift adds).")
            return None
        bodies = {fid for fid, _r in items}
        if len(bodies) > 1:
            self._say("Select items from one body at a time.")
            return None
        rules = [r for _f, r in items]
        return items[0][0], (rules[0] if len(rules) == 1 else {"any": rules})

    def _describe_pick(self) -> None:
        if not self._picked:
            self.statusBar().showMessage("Nothing selected", 3000)
            return
        names = []
        for fid, sub in self._picked:
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError:
                kind, rule = "item", {}
            feature = self.session.document.find(fid)
            what = rule.get("select", "")
            if kind == "face" and what == "plane" and isinstance(rule.get("normal"), str):
                detail = f"flat face, {rule['normal']} = {rule.get('value', 0):g}"
            elif kind == "face" and what == "cylinder":
                detail = f"cylindrical face, R {rule['radius']:g}"
            else:
                detail = kind
            names.append(f"{detail} of {feature.name if feature else fid}")
        extra = " (+ related faces)" if self.act_related.isChecked() else ""
        self.statusBar().showMessage("Selected: " + "; ".join(names) + extra, 15000)

    def _value(self, title: str, label: str, value: float, low: float = -1e6) -> float | None:
        """Ask for a length (units like 1.5in or 3/8\" can be typed)."""
        from forgecad.ui.widgets import ask_length
        return ask_length(self, title, label, value, low)

    def _pick_sketch(self, title: str, prompt: str, exclude: tuple = ()) -> str | None:
        sketches = [f for f in self.session.document.features if isinstance(f, SketchFeature) and f.id not in exclude]
        if not sketches:
            self._say("Not enough sketches for this operation.")
            return None
        name, ok = QInputDialog.getItem(self, title, prompt, [f.name for f in sketches], 0, False)
        return next(f.id for f in sketches if f.name == name) if ok else None

    def loft(self) -> None:
        first = self._pick_sketch("Loft", "First profile sketch:")
        second = self._pick_sketch("Loft", "Second profile sketch:", (first,)) if first else None
        if first and second:
            self._after_create(self._run(lambda: self.session.execute(CreateLoft([first, second]))))

    def sweep(self) -> None:
        profile = self._pick_sketch("Sweep", "Profile sketch (one closed shape):")
        path = self._pick_sketch("Sweep", "Path sketch (chain of lines/arcs):", (profile,)) if profile else None
        if profile and path:
            self._after_create(self._run(lambda: self.session.execute(CreateSweep(profile, path))))

    def shell(self) -> None:
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        if not bodies:
            return
        dialog = FaceRuleDialog("Shell - faces to leave open", bodies, False, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target, faces, _ = dialog.result()
        thickness = self._value("Shell", "Wall thickness (mm):", 2.0, 0.001)
        if thickness:
            self._after_create(self._run(lambda: self.session.execute(CreateShell(target, faces, thickness))))

    def measure_selection(self) -> None:
        """Faces, edges or points picked in the 3D view; with nothing picked, the last body."""
        from forgecad.core.measure_text import format_report
        if not self._picked:
            bodies = self.session.document.valid_bodies()
            if not bodies:
                self._say("Select faces, edges or points to measure (or build a body to measure it).")
                return
            from forgecad.core.materials import DEFAULT_MATERIAL, MATERIALS
            material = self.session.document.properties.get("material", DEFAULT_MATERIAL)
            kg_per_m3 = MATERIALS.get(material, MATERIALS[DEFAULT_MATERIAL]) * 1000.0     # stored in g/cm^3
            result = self._run(lambda: self.kernel.body_report(bodies[-1].result, kg_per_m3))
            if result:
                self._say(f"{bodies[-1].name} ({material}): " + format_report({"items": [result]}).split(": ", 1)[1])
            return
        if len({fid for fid, _sub in self._picked}) > 1:
            self._say("Measure items of one body at a time.")
            return
        body = self.session.document.find(self._picked[0][0])
        items = [sub for _fid, sub in self._picked]
        result = self._run(lambda: self.kernel.measure_report(items, body.result if body is not None else None))
        if result:
            for line in format_report(result).splitlines():
                self._say("Measure - " + line)

    def choose_material(self) -> None:
        from forgecad.core.materials import DEFAULT_MATERIAL, MATERIALS
        names = list(MATERIALS)
        current = self.session.document.properties.get("material", DEFAULT_MATERIAL)
        name, ok = QInputDialog.getItem(self, "Material", "Material (for mass):", names,
                                        names.index(current) if current in names else 0, False)
        if ok:
            self._run(lambda: self.session.execute(SetMaterial(name)))

    def _live_rules(self, kind: str = "offset") -> list[str]:
        """The live rules switched on that apply to this kind of edit ("offset": push/pull
        and dimensions, "move": stretch)."""
        from forgecad.kernel.interface import RULES_FOR
        rules = []
        if self.act_rule_coplanar.isChecked():
            rules.append("coplanar")
        if self.act_rule_equal.isChecked():
            rules.append("equal_radius")
        if self.act_rule_concentric.isChecked():
            rules.append("concentric")
        if self.act_rule_symmetric.isChecked():
            rules.append("symmetric")
        return [r for r in rules if r in RULES_FOR[kind]]

    def pushpull_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        distance = self._value("Push/pull", "Distance (mm, + adds material, - removes):", 5.0)
        if distance:
            self._after_create(self._run(lambda: self.session.execute(
                CreatePushPull(picked[0], picked[1], distance, rules=self._live_rules()))))

    def select_related(self) -> None:
        self._related = None
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if "any" in rule:
            self._say("Pick one face to find the faces related to it.")
            return
        body = self.session.document.find(body_id)
        try:
            found = self.kernel.related_faces(body.result, rule)
        except ForgeCadError as exc:
            self._say(str(exc))
            return
        if not found:
            self._say("No related faces: nothing else is coplanar, parallel, equal-radius, coaxial or symmetric to it.")
            return
        labels = [f"{r['label']} ({r['count']} more)" for r in found]
        choice, ok = QInputDialog.getItem(self, "Select related faces", "Add the faces that are:", labels, 0, False)
        if not ok:
            return
        r = found[labels.index(choice)]
        self._related = (body_id, r["faces"], r["label"])
        self._say(f"Selected the picked face and {r['count']} {r['label'].lower()} face(s); "
                  "the next Selection action uses them all (pick again to clear).")

    def symmetric_pushpull_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        distance = self._value("Symmetric push/pull", "Distance (mm, + adds material on both sides):", 5.0)
        if distance:
            self._after_create(self._run(lambda: self.session.execute(
                CreatePushPull(picked[0], picked[1], distance, None, True, self._live_rules()))))

    def relate(self, kind: str) -> None:
        """Keep the first picked face coplanar with, coaxial with or offset from the second."""
        items = []
        for fid, sub in self._picked:
            try:
                what, rule = self.kernel.selector_for(sub)
            except ForgeCadError:
                continue
            if what == "face":
                items.append((fid, rule))
        if len(items) != 2 or items[0][0] != items[1][0]:
            self._say("Pick two faces of one body: the one that moves first, then the one it keeps to.")
            return
        value = 0.0
        if kind == "offset":
            value = self._value("Keep offset", "Distance between the faces (mm):", 10.0, 0.0001)
            if value is None:
                return
        result = self._run(lambda: self.session.execute_dict(
            {"command": "create_relation", "target": items[0][0], "kind": kind, "face": items[0][1],
             "to": items[1][1], "value": value}))
        self._after_create(result)

    def dimension_selection(self) -> None:
        """Two flat faces: their distance, the first one moving. One cylindrical face: its radius."""
        items = []
        for fid, sub in self._picked:
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError as exc:
                self._say(str(exc))
                return
            if kind == "face":
                items.append((fid, rule))
        if not items or len({fid for fid, _r in items}) != 1 or len(items) > 2:
            self._say("Pick two parallel flat faces (the one to move first) or one hole / boss wall, on one body.")
            return
        body_id, faces = items[0][0], [r for _f, r in items]
        kind = "distance" if len(faces) == 2 else "radius"
        body = self.session.document.find(body_id)
        current = None
        if kind == "distance":
            try:
                current = self.kernel.dimension_value(body.result, "distance", faces)
            except ForgeCadError:
                kind = "angle"          # two faces that are not parallel: their angle
        if current is None:
            current = self._run(lambda: self.kernel.dimension_value(body.result, kind, faces))
        if current is None:
            return
        label = {"distance": "Distance between the faces (mm):", "radius": "Radius (mm):",
                 "angle": "Angle between the faces, inside the material (degrees):"}[kind]
        unit = "degrees" if kind == "angle" else "mm"
        value = self._value("Driving dimension", f"{label}\n(now {current[0]:.4g} {unit})", round(current[0], 4), 0.0001)
        if value:
            from forgecad.commands.modeling import CreateDimension
            self._after_create(self._run(lambda: self.session.execute(
                CreateDimension(body_id, kind, faces, value, self._live_rules()))))

    def pushpull_up_to_selection(self) -> None:
        """The faces picked first move until they reach the face picked last."""
        items = []
        for fid, sub in self._picked:
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError as exc:
                self._say(str(exc))
                return
            if kind == "face":
                items.append((fid, rule))
        if len(items) < 2 or len({fid for fid, _r in items}) != 1:
            self._say("Pick the face(s) to move, then Shift-click the target face last, all on one body.")
            return
        moving = [r for _f, r in items[:-1]]
        if self.act_related.isChecked():
            moving = [{k: v for k, v in r.items() if k != "within"} for r in moving]
        faces = moving[0] if len(moving) == 1 else {"any": moving}
        self._after_create(self._run(lambda: self.session.execute(
            CreatePushPull(items[0][0], faces, 0.0, items[-1][1], rules=self._live_rules()))))

    def _picked_feature(self):
        """(body id, found feature) for exactly one picked face of a hole or boss, else None."""
        picked = self._picked_rules("face")
        if picked is None:
            return None
        body_id, rule = picked
        if "any" in rule:
            self._say("Pick just one face of the hole or boss.")
            return None
        try:
            return body_id, self.session.find_feature(body_id, rule)
        except ForgeCadError as exc:
            self._say(str(exc))
            return None

    def export_flat_pattern_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if "any" in rule:
            self._say("Pick one face on the side of the sheet the flat pattern should be seen from.")
            return
        k = self._value("Flat pattern", "K-factor (neutral layer position, typically 0.3 to 0.5):", 0.33, 0.0)
        if k is None:
            return
        path = self._dxf_save_path("Export flat pattern", "_flat")
        if path:
            self._dxf_done(self._run(lambda: self.session.export_flat_pattern(body_id, rule, path, k)))

    def edit_cut_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if "any" in rule:
            self._say("Pick one wall or the floor of the pocket or slot.")
            return
        labels = (("grow", "Grow every wall (mm, - shrinks):"), ("grow_length", "Longer at each end (mm):"),
                  ("grow_width", "Wider at each side (mm):"), ("depth", "Depth (mm, 0 = keep):"),
                  ("dx", "Move X (mm):"), ("dy", "Move Y (mm):"), ("dz", "Move Z (mm):"))
        params = {"command": "edit_cut", "target": body_id, "face": rule}
        for key, label in labels:
            v = self._value("Edit pocket / slot", label, 0.0, 0.0 if key == "depth" else -1e6)
            if v is None:
                return
            params[key] = v
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def resize_round_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if "any" in rule:
            self._say("Pick one face of the fillet or chamfer.")
            return
        chamfer = rule.get("select") == "plane"
        title = "Resize chamfer" if chamfer else "Resize fillet"
        size = self._value(title, "Distance (mm, 0 = sharp edge):" if chamfer else "Radius (mm, 0 = sharp edge):",
                           1.0, 0.0)
        if size is None:
            return
        second = 0.0
        if chamfer:
            second = self._value(title, "Second distance (mm, 0 = same as the first):", 0.0, 0.0)
            if second is None:
                return
        params = {"command": "resize_round", "target": body_id, "face": rule, "size": size, "chamfer": chamfer,
                  "second": second}
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def stretch_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        values = []
        for label in ("Move X (mm):", "Move Y (mm):", "Move Z (mm):"):
            v = self._value("Stretch", label, 0.0)
            if v is None:
                return
            values.append(v)
        band = self._value("Stretch", "Band length (mm, 0 = automatic):", 0.0, 0.0)
        if band is None:
            return
        params = {"command": "create_stretch", "target": picked[0], "faces": picked[1],
                  "dx": values[0], "dy": values[1], "dz": values[2], "band": band, "rules": self._live_rules("move")}
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def edit_hole_selection(self) -> None:
        found = self._picked_feature()
        if not found:
            return
        body_id, feature = found
        if feature["kind"] != "hole":
            self._say("That is a boss, not a hole.")
            return
        from forgecad.ui.dialogs import EditHoleDialog
        dialog = EditHoleDialog(feature["info"], self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        params = {"command": "edit_hole", "target": body_id, "face": self._picked_rules("face")[1], **dialog.values(),
                  "all_equal": self.act_rule_equal.isChecked()}
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def find_hole_patterns(self) -> None:
        """List the hole patterns of every body in the messages."""
        lines = []
        for body in self.session.document.bodies():
            try:
                _holes, patterns = self.session.hole_patterns(body.id)
            except ForgeCadError as exc:
                lines.append(f"{body.name}: {exc}")
                continue
            if not patterns:
                lines.append(f"{body.name}: no holes found.")
            for p in patterns:
                lines.append(f"{body.name}: {p['summary']}")
        self._say("\n".join(lines) if lines else "There are no bodies to look at.")

    def edit_hole_pattern_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        body_id, rule = picked
        if "any" in rule:
            self._say("Pick one wall of one hole in the pattern.")
            return
        try:
            holes, patterns = self.session.hole_patterns(body_id)
            found = self.session.find_feature(body_id, rule)
        except ForgeCadError as exc:
            self._say(str(exc))
            return
        info = found.get("info", {})
        entry = info.get("entry")
        mine = next((p for p in patterns for i in p["holes"]
                     if entry is not None and max(abs(a - b) for a, b in zip(holes[i]["entry"], entry)) < 1e-6), None)
        if mine is None or mine["pattern"] not in ("circle", "row", "grid"):
            self._say(f"That hole is not part of a bolt circle, row or grid ({mine['summary'] if mine else 'not found'}). "
                      "Edit Hole changes it alone.")
            return
        title = "Edit hole pattern"
        self._say(mine["summary"])
        params = {"command": "edit_hole_pattern", "target": body_id, "face": rule, "pattern": mine["pattern"]}
        if mine["pattern"] == "circle":
            v = self._value(title, "Bolt circle diameter (mm):", 2 * mine["radius"], 0.001)
            if v is None:
                return
            turn = self._value(title, "Turn the pattern (degrees):", 0.0, -360.0)
            if turn is None:
                return
            params.update(bolt_diameter=v if abs(v - 2 * mine["radius"]) > 1e-9 else 0.0, rotate=turn)
        else:
            v = self._value(title, "Spacing (mm):", mine["spacing"], 0.001)
            if v is None:
                return
            params["spacing"] = v if abs(v - mine["spacing"]) > 1e-9 else 0.0
            if mine["pattern"] == "grid":
                v2 = self._value(title, "Spacing across (mm):", mine["spacing2"], 0.001)
                if v2 is None:
                    return
                params["spacing2"] = v2 if abs(v2 - mine["spacing2"]) > 1e-9 else 0.0
        d = self._value(title, "Hole diameter (mm):", mine["diameter"], 0.001)
        if d is None:
            return
        params["diameter"] = d if abs(d - mine["diameter"]) > 1e-9 else 0.0
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def feature_info_selection(self) -> None:
        found = self._picked_feature()
        if found:
            self._say(found[1]["summary"])

    def remove_feature_selection(self) -> None:
        found = self._picked_feature()
        if found:
            body_id, feature = found
            self._say("Removing " + feature["summary"][0].lower() + feature["summary"][1:])
            self._after_create(self._run(lambda: self.session.execute(CreateRemoveFaces(body_id, feature["faces"]))))

    def remove_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is not None:
            self._after_create(self._run(lambda: self.session.execute(CreateRemoveFaces(picked[0], picked[1]))))

    def fillet_selection(self, chamfer: bool) -> None:
        picked = self._picked_rules("edge")
        if picked is None:
            return
        size = self._value("Chamfer" if chamfer else "Fillet", "Distance (mm):" if chamfer else "Radius (mm):", 1.0, 0.0001)
        if size:
            self._after_create(self._run(lambda: self.session.execute(CreateFillet(picked[0], size, chamfer, picked[1]))))

    def shell_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        thickness = self._value("Shell", "Wall thickness (mm):", 2.0, 0.001)
        if thickness:
            self._after_create(self._run(lambda: self.session.execute(CreateShell(picked[0], picked[1], thickness))))

    def draft_selection(self) -> None:
        picked = self._picked_rules("face")
        if picked is None:
            return
        angle = self._value("Draft", "Angle (degrees, + makes the part narrower going up +Z):", 3.0, -44.0)
        if angle is None:
            return
        neutral = self._value("Draft", "Neutral plane Z (mm, where the faces keep their size):", 0.0)
        if neutral is None:
            return
        self._after_create(self._run(lambda: self.session.execute(
            CreateDraft(picked[0], picked[1], angle, "Z", neutral))))

    def sketch_on_selection(self) -> None:
        """Start a sketch on a picked flat face, at any slope; its outline comes in as
        construction geometry to draw against."""
        faces = []
        for fid, sub in self._picked:
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError:
                continue
            if kind == "face":
                faces.append((fid, rule))
        if len(faces) != 1 or faces[0][1].get("select") != "plane":
            self._say("Select exactly one flat face to sketch on.")
            return
        from forgecad.commands.modeling import CreateSketchOnFace
        result = self._run(lambda: self.session.execute(CreateSketchOnFace(faces[0][0], faces[0][1])))
        if result:
            self._enter_sketch(result["feature_id"])
            self.canvas.set_tool("rectangle")

    def mirror_sketch(self) -> None:
        feature = self.session.document.find(self._active_sketch) if self._active_sketch else None
        if feature is None:
            return
        sk = feature.sketch
        sel = self.canvas.selected_ids()
        axes = [i for i in sel if i in sk.lines and i in sk.construction]
        items = [i for i in sel if i not in axes and (i in sk.lines or i in sk.arcs or i in sk.circles)]
        if len(axes) != 1 or not items:
            self._say("Select the entities to mirror and one construction line to mirror them across.")
            return
        from forgecad.commands.modeling import MirrorSketch
        result = self._run(lambda: self.session.execute(MirrorSketch(self._active_sketch, items, axes[0])))
        if result:
            self._say(f"Mirrored {len(result['entity_ids'])} entit{'y' if len(result['entity_ids']) == 1 else 'ies'}.")

    def project_into_sketch(self) -> None:
        """Bring the faces' outlines and edges picked in the 3D view into the open sketch."""
        if not self._active_sketch:
            self._say("Open a sketch first, then project faces or edges picked in the 3D view.")
            return
        items, bodies = [], set()
        for fid, sub in self._picked:
            try:
                kind, rule = self.kernel.selector_for(sub)
            except ForgeCadError:
                continue
            if kind in ("face", "edge"):
                items.append({kind: rule})
                bodies.add(fid)
        if not items or len(bodies) != 1:
            self._say("Pick faces or edges of one body in the 3D view, then Project.")
            return
        from forgecad.commands.modeling import ProjectIntoSketch
        result = self._run(lambda: self.session.execute(
            ProjectIntoSketch(self._active_sketch, bodies.pop(), items, self.act_construction_project.isChecked())))
        if result:
            self._say(f"Projected {len(result['entity_ids'])} curve(s) into the sketch.")

    def fillet(self, chamfer: bool = False) -> None:
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        if not bodies:
            return
        dialog = FilletDialog(bodies, chamfer, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target, size, edges = dialog.result()
        mode, size2 = dialog.round_mode()
        result = self._run(lambda: self.session.execute(CreateFillet(target, size, chamfer, edges, size2, mode)))
        self._after_create(result)
        if result:
            feature = self.session.document.find(result["feature_id"])
            if feature.status.name == "OK":
                self._say(f"{feature.name}: {feature.edge_count} edge(s).")

    def pattern(self, kind: str) -> None:
        bodies = [(f.id, f.name) for f in self.session.document.bodies()]
        if not bodies:
            return
        dialog = PatternDialog(bodies, kind, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target, options = dialog.result()
        self._after_create(self._run(lambda: self.session.execute(CreatePattern(target, kind, options))))

    def move_body(self) -> None:
        bodies = self.session.document.bodies()
        if not bodies:
            return
        names = [f.name for f in bodies]
        choice, ok = QInputDialog.getItem(self, "Move / rotate body", "Body:", names, len(names) - 1, False)
        if not ok:
            return
        target = bodies[names.index(choice)].id
        values = []
        for label in ("Move X (mm):", "Move Y (mm):", "Move Z (mm):"):
            v = self._value("Move / rotate body", label, 0.0)
            if v is None:
                return
            values.append(v)
        axis, ok = QInputDialog.getItem(self, "Move / rotate body", "Rotate about axis (through the origin):",
                                        ["Z", "X", "Y"], 0, False)
        if not ok:
            return
        angle = self._value("Move / rotate body", "Rotation (degrees, applied before the move):", 0.0, -360.0)
        if angle is None:
            return
        from forgecad.commands.modeling import CreateMoveBody
        self._after_create(self._run(lambda: self.session.execute(CreateMoveBody(target, *values, axis, angle))))

    def _pick_body(self, title: str) -> str | None:
        bodies = self.session.document.bodies()
        if not bodies:
            return None
        names = [f.name for f in bodies]
        choice, ok = QInputDialog.getItem(self, title, "Body:", names, len(names) - 1, False)
        return bodies[names.index(choice)].id if ok else None

    def body_colour(self) -> None:
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog
        target = self._pick_body("Body colour")
        if target is None:
            return
        now = self.session.document.properties.get("colours", {}).get(target, "#B4B9C3")
        chosen = QColorDialog.getColor(QColor(now), self, "Body colour (kept in STEP files)")
        if chosen.isValid():
            self._run(lambda: self.session.execute_dict(
                {"command": "set_body_colour", "target": target, "colour": chosen.name().upper()}))
            self._refresh()

    _PLANE_PICKS = {"offset": "one flat face", "angle": "one straight edge and the flat face it lies on",
                    "tangent": "one cylindrical face", "mid": "two parallel flat faces",
                    "points": "three points (corners, edge middles or face centres)"}

    def reference_plane(self, kind: str) -> None:
        """A construction plane from what is picked in the 3D view."""
        faces, edges, bodies = [], [], set()
        for fid, sub in self._picked:
            if kind == "points":
                continue
            try:
                what, rule = self.kernel.selector_for(sub)
            except ForgeCadError:
                continue
            (faces if what == "face" else edges).append(rule)
            bodies.add(fid)
        hint = f"For this plane pick {self._PLANE_PICKS[kind]} in the 3D view first."
        params: dict = {}
        target = bodies.pop() if len(bodies) == 1 else ""
        if kind == "points":
            if len(self._picked) != 3:
                self._say(hint)
                return
            points = self._run(lambda: [list(self.kernel.point_of(sub)) for _f, sub in self._picked])
            if not points:
                return
            params = {"p1": points[0], "p2": points[1], "p3": points[2]}
        elif not target or bodies:
            self._say(hint)
            return
        elif kind == "offset" and len(faces) == 1:
            distance = self._value("Offset plane", "Distance out from the face (mm, - goes into the part):", 10.0)
            if distance is None:
                return
            params = {"face": faces[0], "distance": distance}
        elif kind == "angle" and len(faces) == 1 and len(edges) == 1:
            angle = self._value("Plane at angle", "Angle from the face, turning about the edge (degrees):", 45.0)
            if angle is None:
                return
            params = {"edge": edges[0], "face": faces[0], "angle": angle}
        elif kind == "tangent" and len(faces) == 1:
            angle = self._value("Tangent plane", "Where round the cylinder (degrees; 0 = toward +X):", 0.0)
            if angle is None:
                return
            params = {"face": faces[0], "angle": angle}
        elif kind == "mid" and len(faces) == 2:
            params = {"face": faces[0], "face2": faces[1]}
        else:
            self._say(hint)
            return
        result = self._run(lambda: self.session.execute_dict(
            {"command": "create_ref_plane", "kind": kind, "target": target, "params": params}))
        self._after_create(result)
        if result:
            self._say("Plane added. Use Model > Reference Planes > New Sketch on Reference Plane to draw on it.")

    def sketch_on_reference_plane(self) -> None:
        planes = [f for f in self.session.document.features if f.type_name == "ref_plane"]
        if not planes:
            self._say("Make a reference plane first (Model > Reference Planes).")
            return
        names = [f.name for f in planes]
        choice, ok = QInputDialog.getItem(self, "Sketch on plane", "Reference plane:", names, len(names) - 1, False)
        if not ok:
            return
        result = self._run(lambda: self.session.execute_dict(
            {"command": "create_sketch_on_plane", "plane_id": planes[names.index(choice)].id}))
        if result:
            self._enter_sketch(result["feature_id"])

    def thin_wall(self) -> None:
        sketch = self._pick_sketch("Thin wall", "Sketch with the lines and arcs of the wall:")
        if sketch is None:
            return
        thickness = self._value("Thin wall", "Wall thickness (mm):", 2.0, 0.0001)
        if thickness is None:
            return
        height = self._value("Thin wall", "Height (extrude distance, mm):", 10.0, 0.0001)
        if height is None:
            return
        bodies = self.session.document.bodies()
        names = ["New body"] + [f"Add to {b.name}" for b in bodies]
        choice, ok = QInputDialog.getItem(self, "Thin wall", "Result:", names, 0, False)
        if not ok:
            return
        params = {"command": "create_thin_extrude", "sketch_id": sketch, "thickness": thickness, "distance": height}
        if choice != "New body":
            params.update(operation="add", target=bodies[names.index(choice) - 1].id)
        self._after_create(self._run(lambda: self.session.execute_dict(params)))

    def rib(self) -> None:
        sketch = self._pick_sketch("Rib", "Sketch with the rib's line (its ends must reach the body):")
        if sketch is None:
            return
        target = self._pick_body("Rib")
        if target is None:
            return
        thickness = self._value("Rib", "Rib thickness (mm):", 3.0, 0.0001)
        if thickness is not None:
            self._after_create(self._run(lambda: self.session.execute_dict(
                {"command": "create_rib", "sketch_id": sketch, "target": target, "thickness": thickness})))

    def path_pattern(self) -> None:
        target = self._pick_body("Pattern along path")
        if target is None:
            return
        path = self._pick_sketch("Pattern along path", "Sketch with the path (lines and arcs, start to end):")
        if path is None:
            return
        count, ok = QInputDialog.getInt(self, "Pattern along path", "Number of copies (with the original):", 4, 2, 1000)
        if not ok:
            return
        spacing = self._value("Pattern along path", "Spacing along the path (mm, 0 = spread evenly):", 0.0, 0.0)
        if spacing is None:
            return
        align = QMessageBox.question(self, "Pattern along path", "Turn the copies to follow the path?") \
            == QMessageBox.StandardButton.Yes
        self._after_create(self._run(lambda: self.session.execute_dict(
            {"command": "create_pattern", "target": target, "kind": "path",
             "options": {"sketch": path, "count": count, "spacing": spacing, "align": align}})))

    def fill_pattern(self, current_feature: str = "") -> None:
        from forgecad.ui.dialogs import FillPatternDialog
        doc = self.session.document
        bodies = [(f.id, f.name) for f in doc.bodies()]
        sketches = [(f.id, f.name) for f in doc.features if isinstance(f, SketchFeature)]
        if not bodies or not sketches:
            self._say("A fill pattern needs a body to copy and a sketch with a closed outline to fill.")
            return
        current = doc.find(current_feature) if current_feature else None
        if current is not None:
            bodies = [(current.target, doc.find(current.target).name)] + \
                ([(current.options["cut_from"], doc.find(current.options["cut_from"]).name)]
                 if current.options.get("cut_from") else []) + bodies
        dialog = FillPatternDialog(bodies, sketches, self, current.options if current is not None else None)
        if current is not None:
            dialog.target.setEnabled(False)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target, options = dialog.result()
        if current is not None:
            self._after_create(self._run(lambda: self.session.execute_dict(
                {"command": "edit_pattern", "feature_id": current.id, "options": options})))
        else:
            self._after_create(self._run(lambda: self.session.execute_dict(
                {"command": "create_pattern", "target": target, "kind": "fill", "options": options})))

    def edit_pattern(self) -> None:
        pats = [f for f in self.session.document.features if f.type_name == "pattern"]
        if not pats:
            self._say("There is no pattern to edit.")
            return
        names = [f.name for f in pats]
        name, ok = QInputDialog.getItem(self, "Edit pattern", "Pattern:", names, len(names) - 1, False)
        if not ok:
            return
        f = pats[names.index(name)]
        if f.kind == "fill":
            self.fill_pattern(f.id)
            return
        o = dict(f.options)
        keys = [k for k in ("count", "count2", "dx", "dy", "dz", "dx2", "dy2", "dz2", "angle", "spacing", "offset")
                if k in o]
        for k in keys:
            if isinstance(o[k], int) and not isinstance(o[k], bool):
                v, ok = QInputDialog.getInt(self, "Edit pattern", f"{k}:", o[k], 1, 1000)
                if not ok:
                    return
            else:
                v = self._value("Edit pattern", f"{k}:", float(o[k]), -1e6)
                if v is None:
                    return
            o[k] = v
        self._after_create(self._run(lambda: self.session.execute_dict(
            {"command": "edit_pattern", "feature_id": f.id, "options": o})))

    def scale_body(self) -> None:
        target = self._pick_body("Scale body")
        if target is None:
            return
        factor = self._value("Scale body", "Scale factor about the origin (25.4 = inches to mm):", 2.0, 0.000001)
        if factor:
            from forgecad.commands.modeling import CreateScaleBody
            self._after_create(self._run(lambda: self.session.execute(CreateScaleBody(target, factor))))

    def plane_cut(self) -> None:
        target = self._pick_body("Cut with plane")
        if target is None:
            return
        plane, ok = QInputDialog.getItem(self, "Cut with plane", "Plane:", ["XY", "XZ", "YZ"], 0, False)
        if not ok:
            return
        offset = self._value("Cut with plane", f"Offset of the {plane} plane along its normal (mm):", 0.0, -1e6)
        if offset is None:
            return
        keep, ok = QInputDialog.getItem(self, "Cut with plane", "Keep:",
                                        ["below (- side)", "above (+ side)"], 0, False)
        if not ok:
            return
        from forgecad.commands.modeling import CreatePlaneCut
        self._after_create(self._run(lambda: self.session.execute(
            CreatePlaneCut(target, plane, offset, keep.split()[0]))))

    def mesh_to_features(self) -> None:
        target = self._pick_body("Rebuild holes and rounds from mesh")
        if target is None:
            return
        from forgecad.commands.modeling import CreateMeshToFeatures
        result = self._run(lambda: self.session.execute(CreateMeshToFeatures(target)))
        self._after_create(result)
        if result:
            feature = self.session.document.find(result["feature_id"])
            if feature is not None and getattr(feature, "rebuilt", None):
                from forgecad.exchange.importer import _tally
                self._say("Rebuilt: " + _tally(feature.rebuilt) + ".")
                if feature.skipped:
                    self._say("Left as facets: " + _tally(feature.skipped) + ".")

    def merge_faces(self) -> None:
        bodies = self.session.document.bodies()
        if not bodies:
            return
        names = [f.name for f in bodies]
        choice, ok = QInputDialog.getItem(self, "Clean up faces", "Body:", names, len(names) - 1, False)
        if not ok:
            return
        from forgecad.commands.modeling import CreateMergeFaces
        result = self._run(lambda: self.session.execute(CreateMergeFaces(bodies[names.index(choice)].id)))
        self._after_create(result)
        if result:
            feature = self.session.document.find(result["feature_id"])
            if feature is not None and getattr(feature, "removed", 0):
                self._say(f"Joined split faces: {feature.removed} fewer.")

    def toggle_construction(self) -> None:
        feature = self.session.document.find(self._active_sketch)
        if feature is None:
            return
        sk = feature.sketch
        ids = [i for i in self.canvas.selected_ids() if i in sk.lines or i in sk.arcs or i in sk.circles]
        if not ids:
            self._say("Select lines, arcs or circles to switch between normal and construction geometry.")
            return
        make = not all(i in sk.construction for i in ids)
        self._sketch_cmd(SetConstruction, ids, make)

    # --- files ------------------------------------------------------------
    def _confirm_discard(self) -> bool:
        if not self._confirm_drawing_discard():
            return False
        if not self.session.document.dirty:
            return True
        answer = QMessageBox.question(
            self, APP_NAME, f"Save changes to '{self.session.document.name}'?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_document()
        return answer == QMessageBox.StandardButton.Discard

    def new_document(self) -> None:
        if self._confirm_discard():
            self._set_session(Session(self.kernel))
            self._say("New document.")

    def open_document(self, path: str = "") -> None:
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open document", "", _DOC_FILTER)
        if not path:
            return
        session = self._run(lambda: Session.open(path, self.kernel))
        if session is not None:
            self._set_session(session)
            self._say(f"Opened {path} and rebuilt {len(session.document.features)} feature(s).")

    def save_document(self) -> bool:
        if not self.session.document.path:
            return self.save_document_as()
        saved = self._run(self.session.save)
        if saved:
            self._say(f"Saved {saved}")
            self.autosave()          # clears the recovery copy now that nothing is unsaved
            self._report_publish(self.session.last_publish)
        return bool(saved)

    def save_document_as(self) -> bool:
        suggested = self.session.document.path or self.session.document.name + FILE_EXTENSION
        path, _ = QFileDialog.getSaveFileName(self, "Save document", suggested, _DOC_FILTER)
        if not path:
            return False
        if not path.lower().endswith(FILE_EXTENSION):
            path += FILE_EXTENSION
        saved = self._run(lambda: self.session.save(path))
        if saved:
            self._say(f"Saved {saved}")
            self.autosave()
            self._report_publish(self.session.last_publish)
        return bool(saved)

    # --- export sets: several formats at once, verified and backed up -----------
    def export_set(self) -> None:
        """Choose formats and folder, remember them in the document, and write the set."""
        from forgecad.exchange.publish import default_folder, settings_of
        from forgecad.ui.dialogs import ExportSetDialog
        doc = self.session.document
        try:
            current, suggested = settings_of(doc), (default_folder(doc) if doc.path else "")
        except ForgeCadError as exc:
            self._say(str(exc))
            return
        dialog = ExportSetDialog(current, suggested, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        if not values["folder"] and not doc.path:
            self._say("Save the document first, or choose a folder for the export set.")
            return
        if self._run(lambda: self.session.execute_dict({"command": "set_export_set", **values})) is None:
            return
        self.export_set_again()

    def export_set_again(self) -> None:
        """Write the export set with the settings last chosen for this document."""
        doc = self.session.document
        if "publish" not in doc.properties:
            self.export_set()
            return
        self._report_publish(self._run(self.session.publish), popup=True)

    def _report_publish(self, result, popup: bool = False) -> None:
        if result is None:
            return
        if isinstance(result, str):          # the save worked but its export set could not start
            self._say("Saved, but the export set was not written: " + result)
            QMessageBox.warning(self, APP_NAME, "Saved, but the export set was not written:\n\n" + result)
            return
        self._say(result.summary())
        if not result.ok:
            QMessageBox.warning(self, APP_NAME, result.summary()
                                + "\n\nThe files that failed were not replaced; the earlier ones are unchanged.")
        elif popup:
            QMessageBox.information(self, APP_NAME, result.summary())

    def export_file(self, fmt: str) -> None:
        base = os.path.splitext(self.session.document.path or self.session.document.name)[0]
        path, _ = QFileDialog.getSaveFileName(self, f"Export {fmt.upper()}", base + _EXPORT_EXT[fmt],
                                              _EXPORT_FILTERS[fmt])
        if not path:
            return
        if os.path.splitext(path)[1].lower() not in {".step", ".stp", ".igs", ".iges", ".stl", ".3mf", ".3dm"}:
            path += _EXPORT_EXT[fmt]
        quality = "fine"
        if fmt in ("stl", "3mf", "3dm"):
            from forgecad.exchange.stl import STL_QUALITY
            labels = [v[0] for v in STL_QUALITY.values()]
            choice, ok = QInputDialog.getItem(self, "STL quality", "Mesh accuracy:", labels, 0, False)
            if not ok:
                return
            quality = next(k for k, v in STL_QUALITY.items() if v[0] == choice)
        report = self._run(lambda: self.session.export(path, fmt=fmt, quality=quality))
        if report is None:
            return
        for note in report.warnings:
            self._say("Note: " + note)
        self._say(report.summary())
        if report.ok:
            QMessageBox.information(self, APP_NAME, report.summary())
        else:
            QMessageBox.warning(self, APP_NAME, report.summary()
                                + "\n\nDo not rely on this file until the problem is understood.")

    def export_step(self) -> None:
        self.export_file("step")

    # --- DXF (2D profiles for laser / plasma / waterjet / router) ---------------
    def _dxf_save_path(self, title: str, suffix: str) -> str:
        base = os.path.splitext(self.session.document.path or self.session.document.name)[0]
        path, _ = QFileDialog.getSaveFileName(self, title, base + suffix + ".dxf", "DXF drawing (*.dxf)")
        if path and not path.lower().endswith(".dxf"):
            path += ".dxf"
        return path

    def _dxf_done(self, report) -> None:
        if report:
            self._say(report["summary"])
            QMessageBox.information(self, APP_NAME, report["summary"])

    def import_dxf(self) -> None:
        if not self._active_sketch:
            self._say("Open a sketch first, then import the DXF into it.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import DXF", "", "DXF drawing (*.dxf)")
        if not path:
            return
        from forgecad.commands.modeling import ImportDxf
        result = self._run(lambda: self.session.execute(ImportDxf(self._active_sketch, path)))
        if result:
            msg = f"Imported {len(result['entity_ids'])} sketch entities from {os.path.basename(path)}."
            if result.get("skipped"):
                msg += " Skipped (not supported): " + ", ".join(f"{n} {t}" for t, n in result["skipped"].items()) + "."
            self._say(msg)

    def offset_sketch(self) -> None:
        if not self._active_sketch:
            self._say("Open a sketch first.")
            return
        d = self._value("Offset loops", "Distance (mm, + makes each loop bigger, - smaller):", 2.0)
        if d:
            result = self._run(lambda: self.session.execute_dict(
                {"command": "sketch_offset", "sketch_id": self._active_sketch, "distance": d}))
            if result:
                self._say(f"Offset {result['loops']} loop(s) by {d:g} mm.")

    def export_sketch_dxf(self) -> None:
        if not self._active_sketch:
            self._say("Open a sketch first.")
            return
        path = self._dxf_save_path("Export sketch as DXF", "_sketch")
        if path:
            self._dxf_done(self._run(lambda: self.session.export_sketch_dxf(self._active_sketch, path)))

    def export_drawing(self) -> None:
        path = self._dxf_save_path("Export drawing", "_drawing")
        if path:
            self._dxf_done(self._run(lambda: self.session.export_drawing(path)))

    def export_section_dxf(self) -> None:
        plane, ok = QInputDialog.getItem(self, "Section DXF", "Cut with plane:", ["XY", "XZ", "YZ"], 0, False)
        if not ok:
            return
        offset = self._value("Section DXF", "Plane offset (mm):", 0.0, -1e6)
        if offset is None:
            return
        path = self._dxf_save_path("Export section as DXF", f"_section_{plane}")
        if path:
            self._dxf_done(self._run(lambda: self.session.export_section_dxf(path, plane, offset)))

    def export_gcode(self, source: str) -> None:
        from forgecad.ui.dialogs import CutSettingsDialog
        kwargs: dict = {}
        if source == "sketch":
            if not self._active_sketch:
                self._say("Open a sketch first.")
                return
            kwargs["sketch_id"] = self._active_sketch
        else:
            faces = [sub for _fid, sub in self._picked if self._is_face(sub)]
            if len(faces) != 1:
                self._say("Select exactly one flat face to cut.")
                return
            kwargs["face"] = faces[0]
        dialog = CutSettingsDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        base = os.path.splitext(self.session.document.path or self.session.document.name)[0]
        path, _ = QFileDialog.getSaveFileName(self, "Save cutting G-code", base + ".nc",
                                              "G-code (*.nc *.ngc *.tap *.gcode)")
        if not path:
            return
        if os.path.splitext(path)[1].lower() not in (".nc", ".ngc", ".tap", ".gcode"):
            path += ".nc"
        report = self._run(lambda: self.session.export_gcode(source, path, dialog.settings(), **kwargs))
        if report:
            for note in report["notes"]:
                self._say("Note: " + note)
            self._say(report["summary"])
            QMessageBox.information(self, APP_NAME, report["summary"])

    # --- assemblies: part files placed by mates ------------------------------------
    # The assembly is its own file (.fcasm); the view is a document with one body per
    # component, rebuilt after every change. Part files are never changed from here.
    def open_assembly(self, path: str | None = None) -> None:
        """Solve an assembly file and show its placed parts, one body per component."""
        if not self._confirm_discard():
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open assembly", "", "ForgeCAD assemblies (*.fcasm)")
            if not path:
                return
        from forgecad.assembly.model import load_assembly
        asm = self._run(lambda: load_assembly(path))
        if asm is not None:
            self._show_assembly(asm)

    def new_assembly(self, parts: list[str] | None = None, path: str | None = None) -> None:
        """Start an assembly from part files; the first one stays fixed (grounded)."""
        if not self._confirm_discard():
            return
        if parts is None:
            parts, _ = QFileDialog.getOpenFileNames(self, "Parts for the assembly (the first stays fixed)", "",
                                                    "Parts (*.fcad *.step *.stp *.iges *.igs *.stl *.3dm)")
            if not parts:
                return
        if path is None:
            folder = os.path.dirname(parts[0])
            path, _ = QFileDialog.getSaveFileName(self, "Save assembly as", os.path.join(folder, "assembly.fcasm"),
                                                  "ForgeCAD assemblies (*.fcasm)")
            if not path:
                return
        if not path.lower().endswith(".fcasm"):
            path += ".fcasm"
        from forgecad.assembly.model import Assembly, save_assembly
        asm = Assembly(path=path)
        for i, part in enumerate(parts):
            asm.add(self._component_name(asm, part), self._relative(part, path), grounded=(i == 0))
        if self._show_assembly(asm):
            self._run(lambda: save_assembly(asm, path))

    @staticmethod
    def _component_name(asm, part: str) -> str:
        base = os.path.splitext(os.path.basename(part))[0] or "part"
        names = {c.name for c in asm.components}
        name, n = base, 1
        while name in names:
            n += 1
            name = f"{base} ({n})"
        return name

    @staticmethod
    def _relative(part: str, asm_path: str) -> str:
        try:
            return os.path.relpath(part, os.path.dirname(os.path.abspath(asm_path)))
        except ValueError:                 # another drive on Windows
            return os.path.abspath(part)

    def add_assembly_part(self, part: str | None = None) -> None:
        if not self._assembly:
            self._say("Open or start an assembly first (Assembly menu).")
            return
        if part is None:
            part, _ = QFileDialog.getOpenFileName(self, "Add part", os.path.dirname(self._assembly.path),
                                                  "Parts (*.fcad *.step *.stp *.iges *.igs *.stl *.3dm)")
            if not part:
                return
        asm = self._assembly
        name = self._component_name(asm, part)
        asm.add(name, self._relative(part, asm.path))
        if not self._save_and_show(asm, f"Added {name}. Pick a face on it and a face on a placed part, "
                                        "then choose a mate."):
            asm.components.pop()

    _MATE_HELP = {
        "mate": "Pick a flat face on the part that should move, then a flat face on the part it goes to.",
        "align": "Pick a flat face on the part that should move, then a flat face on the part it lines up with.",
        "axial": "Pick a round face or edge on the part that should move, then one on the part it goes to.",
        "insert": "Pick the round face and the shoulder face on the part that goes in, then the hole "
                  "and the face around it on the other part.",
        "connect": "Pick a circular edge (its centre), straight edge or flat face on the part that "
                   "should move, then a point, edge or face on the part it goes to.",
        "parallel": "Pick a face, round face or edge on each of two parts.",
        "angle": "Pick a face, round face or edge on each of two parts.",
        "turn": "Pick a flat face or straight edge on the part that turns, then on the other part a flat face "
                "or edge to measure from and the round face or edge it turns about.",
        "tangent": "Pick a round face on one part and a flat or round face on the other.",
        "center": "Pick one or two faces on the part to centre, then two parallel faces on the part "
                  "it centres between.",
        "rigid": "Pick anything on the part to lock, then anything on the part it locks to.",
    }

    def _assembly_picks(self) -> list:
        """[(component, rule in its part's own terms, what was picked)] in picking order."""
        from forgecad.assembly.model import part_edge, part_face
        out = []
        for fid, sub in self._picked:
            if fid not in self._asm_bodies:
                continue
            name = self._asm_bodies[fid]
            comp = self._assembly.component(name)
            what, rule = self.kernel.selector_for(sub)
            if what == "face":
                rule = part_face(self.kernel, self._asm_parts[name], comp.placement,
                                 self._asm_result["placed"][name], rule)
            else:
                rule = part_edge(comp.placement, self.kernel.edge_geometry(sub))
            out.append((name, rule, what))
        return out

    def assembly_mate(self, kind: str) -> None:
        """Make a mate from the picked faces and edges: the first part picked is the one that moves."""
        if not self._assembly:
            self._say("Open or start an assembly first (Assembly menu).")
            return
        from forgecad.assembly.model import relative_placement
        picks = self._run(self._assembly_picks)
        if picks is None:
            return
        parts = list(dict.fromkeys(name for name, _r, _w in picks))
        mine = [p for p in picks if parts and p[0] == parts[0]]
        theirs = [p for p in picks if len(parts) > 1 and p[0] == parts[1]]
        want = {"insert": (2, 2), "center": ((1, 2), 2), "rigid": ((1, 99), (1, 99)),
                "turn": (1, 2)}.get(kind, (1, 1))
        fits = lambda n, w: n in (range(w[0], w[1] + 1) if isinstance(w, tuple) else (w,))   # noqa: E731
        if len(parts) != 2 or not fits(len(mine), want[0]) or not fits(len(theirs), want[1]):
            self._say(self._MATE_HELP[kind])
            return
        asm = self._assembly
        a, b = parts
        new = []
        try:
            if kind == "rigid":
                new.append(asm.mate("rigid", a, {}, b, {}, relative=relative_placement(
                    asm.component(a).placement, asm.component(b).placement)))
            elif kind == "insert":
                def split(items, who):
                    rnd = [r for _n, r, _w in items if r.get("select") in ("cylinder", "cone") or r.get("curve") == "circle"]
                    flat = [r for _n, r, _w in items if r.get("select") == "plane"]
                    if len(rnd) != 1 or len(flat) != 1:
                        raise ForgeCadError(f"On {who}, pick one round face and one flat face.")
                    return rnd[0], flat[0]
                ra, fa = split(mine, a)
                rb, fb = split(theirs, b)
                new.append(asm.mate("axial", a, ra, b, rb))
                new.append(asm.mate("mate", a, fa, b, fb, 0.0))
            else:
                offset = 0.0
                if kind in ("mate", "align", "tangent", "center"):
                    offset = self._value("Gap", "Gap or offset (mm, 0 for touching / flush / centred):", 0.0, -1e6)
                elif kind == "angle":
                    offset = self._value("Angle", "Angle between them (degrees):", 90.0, 0.0)
                elif kind == "turn":
                    offset = self._value("Turn", "Turned by (degrees, either way, any number of turns):", 0.0, -1e6)
                if offset is None:
                    return
                if kind == "turn":
                    # of the two picks on the other part, the round face or edge is the axis;
                    # two alike: the first is measured from, the second is the axis
                    flat = [r for _n, r, _w in theirs if r.get("select") == "plane"]
                    ref, axis = theirs[0][1], theirs[1][1]
                    if len(flat) == 1 and theirs[0][1] is not flat[0]:
                        ref, axis = axis, ref
                    new.append(asm.mate("turn", a, mine[0][1], b, ref, offset, face_b2=axis))
                elif kind == "center":
                    new.append(asm.mate("center", a, mine[0][1], b, theirs[0][1], offset,
                                        mine[1][1] if len(mine) > 1 else None, theirs[1][1]))
                else:
                    new.append(asm.mate(kind, a, mine[0][1], b, theirs[0][1], offset))
        except ForgeCadError as exc:
            for m in new:
                asm.mates.remove(m)
            self._say(str(exc))
            return
        label = "Insert" if kind == "insert" else ("Lock" if kind == "rigid" else kind.capitalize())
        if not self._save_and_show(asm, f"{label}: {a} to {b}."):
            for m in new:                        # it could not be solved: the assembly stays as it was
                asm.mates.remove(m)

    def toggle_ground(self) -> None:
        if not self._assembly:
            self._say("Open or start an assembly first (Assembly menu).")
            return
        names = [n for n in dict.fromkeys(self._asm_bodies.get(fid) for fid, _s in self._picked) if n]
        if len(names) != 1:
            self._say("Pick something on one part to ground or unground it.")
            return
        comp = self._assembly.component(names[0])
        comp.grounded = not comp.grounded
        if not self._save_and_show(self._assembly, f"{comp.name} is {'grounded' if comp.grounded else 'free to move'}."):
            comp.grounded = not comp.grounded

    def remove_last_mate(self) -> None:
        if not self._assembly or not self._assembly.mates:
            self._say("There is no mate to remove.")
            return
        asm = self._assembly
        index = len(asm.mates) - 1
        m, couplings = asm.remove_mate(index)
        gone = len(couplings) - len(asm.couplings)
        note = f" and the coupling{'s' if gone > 1 else ''} that used it" if gone else ""
        if not self._save_and_show(asm, f"Removed the {m.kind} mate between {m.a} and {m.b}{note}."):
            asm.restore_mate(index, m, couplings)

    def couple_mates(self, kind: str | None = None, driver: int | None = None, follower: int | None = None,
                     value=None) -> dict | None:
        """Tie one mate's angle or distance to another's: gear (value: ratio, or "20:40"
        teeth), rack (pinion pitch diameter), screw (lead per turn) or cam (a table,
        "0:0, 90:5, 180:10, 270:5, 360:0")."""
        from forgecad.assembly.motion import TURNING, drivable_mates
        asm = self._assembly
        if not asm:
            self._say("Open an assembly first.")
            return None
        idx = [i for i in drivable_mates(asm) if asm.mates[i].kind not in ("axial", "connect")]
        if len(idx) < 2:
            self._say("Coupling needs two mates with an angle or a distance: add turn, angle, mate or align mates first.")
            return None
        if kind is None:
            names = {"Gear pair (angle drives angle)": "gear", "Rack and pinion (angle drives distance)": "rack",
                     "Screw (angle drives distance)": "screw", "Cam (table of values)": "cam"}
            text, ok = QInputDialog.getItem(self, "Couple mates", "Kind:", list(names), 0, False)
            if not ok:
                return None
            kind = names[text]
        labels = [f"{i + 1}. {asm.mates[i].kind}: {asm.mates[i].a} to {asm.mates[i].b} (now {asm.mates[i].offset:g})"
                  for i in idx]
        if driver is None:
            text, ok = QInputDialog.getItem(self, "Couple mates", "Mate that drives:", labels, 0, False)
            if not ok:
                return None
            driver = idx[labels.index(text)]
        if follower is None:
            rest = [t for t, i in zip(labels, idx) if i != driver]
            text, ok = QInputDialog.getItem(self, "Couple mates", "Mate that follows:", rest, 0, False)
            if not ok:
                return None
            follower = idx[labels.index(text)]
        if value is None:
            prompt, default = {
                "gear": ("Teeth, driver:follower (20:40; add + for gears turning the same way), or a ratio:", "20:40"),
                "rack": ("Pinion pitch diameter (mm; negative runs the rack the other way):", "20"),
                "screw": ("Lead (mm per turn; negative for a left-hand thread):", "2"),
                "cam": ("Driver:follower values, in order (a full turn ends where it starts):",
                        "0:0, 90:5, 180:10, 270:5, 360:0")}[kind]
            value, ok = QInputDialog.getText(self, "Couple mates", prompt, text=default)
            if not ok:
                return None
        try:
            text = str(value).replace(" ", "")
            if kind == "cam":
                args = {"table": [[float(v) for v in pair.split(":")] for pair in text.split(",") if pair]}
                if any(len(pair) != 2 for pair in args["table"]):
                    raise ValueError
            elif kind == "gear" and ":" in text:
                args = {"teeth": [int(v) for v in text.rstrip("+").split(":")], "same_way": text.endswith("+")}
                if len(args["teeth"]) != 2:
                    raise ValueError
            else:
                args = {{"gear": "ratio", "rack": "diameter", "screw": "lead"}[kind]: float(text)}
        except ValueError:
            self._say("That value could not be read. Use numbers, such as 20:40 for teeth or 0:0, 180:10, 360:0 "
                      "for a cam.")
            return None
        before = ([dict(c) for c in asm.couplings], [m.offset for m in asm.mates])
        c = self._run(lambda: asm.couple(kind, driver, follower, **args))
        if c is None:
            return None
        d, f = asm.mates[driver], asm.mates[follower]
        how = "by its table" if kind == "cam" else (f"{c['ratio']:.6g}{'°' if f.kind in TURNING else ' mm'} per "
                                                    f"{'degree' if d.kind in TURNING else 'mm'}")
        if not self._save_and_show(asm, f"{kind.capitalize()} coupling: the {f.kind} mate between {f.a} and {f.b} "
                                        f"follows the {d.kind} mate between {d.a} and {d.b} ({how})."):
            asm.couplings = before[0]
            for mate, offset in zip(asm.mates, before[1]):
                mate.offset = offset
            return None
        return c

    def mate_limits(self, index: int | None = None, text: str | None = None) -> None:
        """Set, change or clear the lowest and highest value a mate may take ("-30, 90";
        a side left empty has no limit; nothing at all clears them)."""
        from forgecad.assembly.model import LIMITABLE
        asm = self._assembly
        if not asm:
            self._say("Open an assembly first.")
            return
        idx = [i for i, m in enumerate(asm.mates) if m.kind in LIMITABLE]
        if not idx:
            self._say("No mate with a distance or an angle to limit.")
            return
        if index is None:
            labels = [f"{i + 1}. {asm.mates[i].kind}: {asm.mates[i].a} to {asm.mates[i].b} (now {asm.mates[i].offset:g})"
                      for i in idx]
            choice, ok = QInputDialog.getItem(self, "Mate limits", "Mate:", labels, 0, False)
            if not ok:
                return
            index = idx[labels.index(choice)]
        mate = asm.mates[index]
        if text is None:
            now = "" if not mate.limits else ", ".join("" if v is None else f"{v:g}" for v in mate.limits)
            text, ok = QInputDialog.getText(self, "Mate limits", "Lowest, highest (a side left empty has no limit; "
                                                                 "empty clears):", text=now)
            if not ok:
                return
        parts = [p.strip() for p in text.split(",")] if text.strip() else ["", ""]
        try:
            if len(parts) != 2:
                raise ValueError
            low, high = (float(p) if p else None for p in parts)
        except ValueError:
            self._say("Type the lowest and highest value with a comma between them, such as -30, 90.")
            return
        before = mate.limits
        if self._run(lambda: asm.set_limits(index, low, high) or True) is None:
            return
        said = "no limits" if mate.limits is None else "limits " + " to ".join("any" if v is None else f"{v:g}"
                                                                               for v in mate.limits)
        if not self._save_and_show(asm, f"The {mate.kind} mate between {mate.a} and {mate.b} has {said}."):
            mate.limits = before

    def remove_last_coupling(self) -> None:
        asm = self._assembly
        if not asm or not asm.couplings:
            self._say("There is no coupling to remove.")
            return
        c = asm.couplings.pop()
        if not self._save_and_show(asm, f"Removed the {c['kind']} coupling."):
            asm.couplings.append(c)

    def _asm_names(self, names: list) -> list:
        """Parts chosen in the list, else the bodies picked in the 3D view."""
        if names:
            return names
        names = self.assembly_panel.selected_names()
        if not names:
            names = list(dict.fromkeys(self._asm_bodies.get(fid) for fid, _s in self._picked
                                       if self._asm_bodies.get(fid)))
        return names

    def _asm_visibility(self, name: str, shown: bool) -> None:
        if not self._assembly:
            return
        comp = self._assembly.component(name)
        comp.hidden = not shown
        if not self._save_and_show(self._assembly, f"{name} {'shown' if shown else 'hidden'}."):
            comp.hidden = shown

    def _asm_panel_action(self, action: str, names: list) -> None:
        asm = self._assembly
        if not asm:
            self._say("Open or start an assembly first (Assembly menu).")
            return
        if action == "show_all":
            before = {c.name: c.hidden for c in asm.components}
            for c in asm.components:
                c.hidden = False
            if not self._save_and_show(asm, "All parts shown."):
                for c in asm.components:
                    c.hidden = before[c.name]
            return
        names = self._asm_names(names)
        if not names:
            self._say("Choose parts in the Assembly list (or pick them in the view) first.")
            return
        if action == "edit":
            self.edit_assembly_part(names[0])
        elif action in ("isolate", "hide"):
            before = {c.name: c.hidden for c in asm.components}
            for c in asm.components:
                c.hidden = (c.name not in names) if action == "isolate" else (c.hidden or c.name in names)
            if not self._save_and_show(asm, ("Showing only " if action == "isolate" else "Hidden: ") + ", ".join(names) + "."):
                for c in asm.components:
                    c.hidden = before[c.name]
        elif action == "ground":
            comp = asm.component(names[0])
            comp.grounded = not comp.grounded
            if not self._save_and_show(asm, f"{comp.name} is {'grounded' if comp.grounded else 'free to move'}."):
                comp.grounded = not comp.grounded
        elif action == "explode":
            move = []
            for axis in "XYZ":
                v = self._value("Explode parts", f"Move {', '.join(names)} in {axis} (mm):", 0.0, -1e6)
                if v is None:
                    return
                move.append(v)
            try:
                asm.add_explode_step(names, move)
            except ForgeCadError as exc:
                self._say(str(exc))
                return
            asm.exploded = True
            if not self._save_and_show(asm, "Explode step added."):
                asm.explode.pop()

    def edit_assembly_part(self, name: str | None = None) -> None:
        """Open a part of the assembly to change it; Back to Assembly re-solves with the change."""
        asm = self._assembly
        if not asm:
            self._say("Open an assembly first.")
            return
        names = [name] if name else self._asm_names([])
        if not names:
            self._say("Choose the part in the Assembly list (or pick it in the view), then Edit Part.")
            return
        comp = asm.component(names[0])
        base = os.path.dirname(os.path.abspath(asm.path))
        path = comp.source if os.path.isabs(comp.source) else os.path.join(base, comp.source)
        if not path.lower().endswith(".fcad"):
            self._say(f"{comp.name} comes from {os.path.basename(path)}, which is not a ForgeCAD part: "
                      "import it, save it as .fcad and point the assembly at that to edit it here.")
            return
        asm_path = asm.path
        self.open_document(path)
        if self.session.document.path and os.path.samefile(self.session.document.path, path):
            self._return_to_assembly = asm_path
            self.act_asm_back.setEnabled(True)
            self._say(f"Editing {comp.name}. Assembly > Back to Assembly saves it and puts it back in place.")

    def back_to_assembly(self) -> None:
        path = self._return_to_assembly
        if not path:
            self._say("No assembly to go back to.")
            return
        if self.session.document.dirty and not self.save_document():
            return
        self._return_to_assembly = ""
        self.open_assembly(path)

    def auto_explode(self, axis: str | None = None) -> None:
        from forgecad.assembly.model import auto_explode
        asm = self._assembly
        if not asm:
            self._say("Open an assembly first.")
            return
        if axis is None:
            axis, ok = QInputDialog.getItem(self, "Auto explode", "Spread the parts along:", ["Z", "X", "Y"], 0, False)
            if not ok:
                return
        before = (list(asm.explode), asm.exploded)
        steps = self._run(lambda: auto_explode(asm, self.kernel, self._asm_result["placed"], axis))
        if steps is None:
            return
        if not steps:
            self._say(f"Nothing to spread along {axis}: the parts do not stack that way.")
            return
        if not self._save_and_show(asm, f"Exploded along {axis}: {len(steps)} step(s)."):
            asm.explode, asm.exploded = before

    def toggle_exploded(self) -> None:
        asm = self._assembly
        if not asm or not asm.explode:
            self._say("No explode steps yet: use Auto Explode or Explode Selected Parts.")
            return
        asm.exploded = not asm.exploded
        if not self._save_and_show(asm, "Exploded view." if asm.exploded else "Assembled view."):
            asm.exploded = not asm.exploded

    def clear_explode(self) -> None:
        asm = self._assembly
        if not asm:
            return
        before = (list(asm.explode), asm.exploded)
        asm.explode, asm.exploded = [], False
        if not self._save_and_show(asm, "Explode steps cleared."):
            asm.explode, asm.exploded = before

    def motion_study(self, choice: int | None = None, start: float | None = None, end: float | None = None,
                     steps: int | None = None, animate: bool = True) -> dict | None:
        """Drive one mate's offset or angle through a range, report where parts collide, then
        play the motion in the view."""
        from forgecad.assembly.motion import drivable_mates, sweep
        asm = self._assembly
        if not asm:
            self._say("Open an assembly first.")
            return None
        idx = drivable_mates(asm)
        if not idx:
            self._say("No mate with an offset or angle to drive: add an align, mate, axial or angle mate first.")
            return None
        if choice is None:
            labels = [f"{asm.mates[i].kind}: {asm.mates[i].a} to {asm.mates[i].b} (now {asm.mates[i].offset:g})"
                      for i in idx]
            text, ok = QInputDialog.getItem(self, "Motion study", "Mate to drive:", labels, 0, False)
            if not ok:
                return None
            choice = idx[labels.index(text)]
        m = asm.mates[choice]
        unit = "degrees" if m.kind in ("angle", "turn") else "mm"
        if start is None:
            start = self._value("Motion study", f"From ({unit}):", m.offset, -1e6)
            if start is None:
                return None
        if end is None:
            end = self._value("Motion study", f"To ({unit}):", m.offset + (90.0 if m.kind in ("angle", "turn") else 50.0), -1e6)
            if end is None:
                return None
        if steps is None:
            steps, ok = QInputDialog.getInt(self, "Motion study", "Steps:", 20, 1, 500)
            if not ok:
                return None
        out = self._run(lambda: sweep(asm, self.kernel, choice, start, end, steps, self._asm_parts))
        if out is None:
            return None
        self._say(out["summary"])
        if animate:
            self._motion = {"asm": asm, "mate": choice, "values": out["values"], "i": 0, "saved": m.offset}
            from PySide6.QtCore import QTimer
            self._motion_timer = QTimer(self)
            self._motion_timer.setInterval(120)
            self._motion_timer.timeout.connect(self._motion_step)
            self._motion_timer.start()
        return out

    def _motion_step(self) -> bool:
        """Show the next step of a played motion; False when it has finished (and the mate is
        back where it was)."""
        mo = getattr(self, "_motion", None)
        if not mo:
            return False
        asm, m = mo["asm"], mo["asm"].mates[mo["mate"]]
        if mo["i"] >= len(mo["values"]) or self._assembly is not asm:
            m.offset = mo["saved"]
            self._motion = None
            if getattr(self, "_motion_timer", None):
                self._motion_timer.stop()
            if self._assembly is asm:
                self._show_assembly(asm, self._asm_parts)
            return False
        m.offset = mo["values"][mo["i"]]
        mo["i"] += 1
        self._show_assembly(asm, self._asm_parts)
        self.statusBar().showMessage(f"Motion: {m.offset:g}")
        return True

    def check_interference(self) -> None:
        if not self._assembly:
            self._say("Open or start an assembly first (Assembly menu).")
            return
        from forgecad.assembly.model import interference
        clashes = self._run(lambda: interference(self.kernel, self._asm_result["placed"], tol=1e-3))
        if clashes is None:
            return
        text = ("No interference: no two parts share any volume." if not clashes else
                "Interference: " + "; ".join(f"{a} and {b} overlap by {v:.3f} mm³" for a, b, v in clashes) + ".")
        self._say(text)
        QMessageBox.information(self, APP_NAME, text)

    def export_assembly_step(self, path: str | None = None) -> None:
        if not self._assembly:
            self._say("Open or start an assembly first (Assembly menu).")
            return
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Export assembly STEP",
                                                  os.path.splitext(self._assembly.path)[0] + ".step",
                                                  "STEP (*.step *.stp)")
            if not path:
                return
        from forgecad.assembly.model import export_step
        report = self._run(lambda: export_step(self._assembly, self.kernel, path))
        if report is not None:
            self._say(report.summary())

    def _save_and_show(self, asm, message: str) -> bool:
        """Solve and show the changed assembly, then save it. False (nothing saved) when
        it cannot be solved or written."""
        from forgecad.assembly.model import save_assembly
        before = [list(map(list, c.placement)) for c in asm.components]
        if not self._show_assembly(asm, self._asm_parts):
            for c, p in zip(asm.components, before):
                c.placement = p
            return False
        if self._run(lambda: save_assembly(asm, asm.path) or True) is None:
            return False
        self._say(message)
        return True

    def _show_assembly(self, asm, parts=None) -> bool:
        from forgecad.assembly.model import interference, load_parts, solve
        from forgecad.document.session import Session
        from forgecad.features.base import create_feature
        from forgecad.features.engine import recompute

        def build():
            have = dict(parts or {})
            missing = [c for c in asm.components if c.name not in have]
            if missing:
                from forgecad.assembly.model import Assembly
                have.update(load_parts(Assembly(missing, [], asm.path), self.kernel))
            result = solve(asm, self.kernel, have)
            session = Session(self.kernel)
            bodies = {}
            for name, shape in result["placed"].items():
                if asm.component(name).hidden:
                    continue                          # still solved and checked, just not shown
                if asm.exploded:
                    dx, dy, dz = asm.explode_offset(name)
                    if dx or dy or dz:
                        shape = self.kernel.transform(shape, "translate", {"dx": dx, "dy": dy, "dz": dz})
                fid = session.document.new_feature_id()
                session.document.add_feature(create_feature(
                    "imported_body", fid, name, {"source": name, "brep": self.kernel.serialize(shape)}))
                bodies[fid] = name
            recompute(session.document, self.kernel)
            session.document.name = os.path.splitext(os.path.basename(asm.path))[0] or "assembly"
            session.document.dirty = False
            return session, result, have, bodies, interference(self.kernel, result["placed"], tol=1e-3)
        built = self._run(build)
        if not built:
            return False
        session, result, have, bodies, clashes = built
        self._set_session(session)
        self._assembly, self._asm_parts, self._asm_result, self._asm_bodies = asm, have, result, bodies
        self.assembly_panel.show_assembly(asm, result["report"])
        self._assembly_dock.show()
        self._assembly_dock.raise_()
        if asm.exploded:
            self._say("Showing the exploded view (mates and interference use the assembled positions).")
        for line in result["report"]:
            self._say(line)
        for line in result["problems"]:
            self._say("Problem: " + line + " Use Assembly > Remove Last Mate to take it back.")
        self._say("No interference." if not clashes else
                  "Interference: " + "; ".join(f"{a} and {b} overlap by {v:.3f} mm³" for a, b, v in clashes))
        return True

    def export_raster_gcode(self) -> None:
        from forgecad.ui.dialogs import RasterDialog
        if not self.session.document.valid_bodies():
            self._say("Build a body first: 3D finishing machines the solid bodies.")
            return
        dialog = RasterDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        tool, settings = self._run(dialog.values) or (None, None)
        if tool is None:
            return
        base = os.path.splitext(self.session.document.path or self.session.document.name)[0]
        path, _ = QFileDialog.getSaveFileName(self, "Save 3D finishing G-code", base + "_finish.nc",
                                              "G-code (*.nc *.ngc *.tap *.gcode)")
        if not path:
            return
        if os.path.splitext(path)[1].lower() not in (".nc", ".ngc", ".tap", ".gcode"):
            path += ".nc"
        report = self._run(lambda: self.session.export_raster_gcode(path, tool, settings))
        if report:
            self._say(report["summary"])
            QMessageBox.information(self, APP_NAME, report["summary"])

    def export_rough_gcode(self) -> None:
        from forgecad.cam.roughing import RoughSettings
        from forgecad.cam.surface import Tool
        if not self.session.document.valid_bodies():
            self._say("Build a body first: 3D roughing machines the solid bodies.")
            return
        d = self._value("3D roughing", "Flat end mill diameter (mm):", 6.0, 0.1)
        if d is None:
            return
        values = []
        for label, default in (("Step-down (mm):", 0.25 * d), ("Stepover (mm):", 0.5 * d),
                               ("Allowance left for finishing (mm):", 0.3)):
            v = self._value("3D roughing", label, default, 0.0)
            if v is None:
                return
            values.append(v)
        ways = {"Ramp along each cut": "ramp", "Helix where there is room, else ramp": "helix",
                "Straight plunge (centre-cutting mill only)": "plunge"}
        way, ok = QInputDialog.getItem(self, "3D roughing", "Into the stock by:", list(ways), 0, False)
        if not ok:
            return
        before = self._value("3D roughing", "Rest machining: diameter of the larger cutter that roughed first "
                                            "(mm; 0 if this is the first pass):", 0.0, 0.0)
        if before is None:
            return
        after = None
        if before > 0:
            its_step = self._value("3D roughing", "That cutter's step-down (mm):", 0.25 * before, 0.0)
            if its_step is None:
                return
            after = (Tool("flat", before), RoughSettings(stepdown=its_step, stepover=0.5 * before,
                                                         allowance=values[2]))
        base = os.path.splitext(self.session.document.path or self.session.document.name)[0]
        path, _ = QFileDialog.getSaveFileName(self, "Save 3D roughing G-code",
                                              base + ("_rest.nc" if after else "_rough.nc"),
                                              "G-code (*.nc *.ngc *.tap *.gcode)")
        if not path:
            return
        settings = RoughSettings(stepdown=values[0], stepover=values[1], allowance=values[2], entry=ways[way])
        report = self._run(lambda: self.session.export_rough_gcode(path, Tool("flat", d), settings, after=after))
        if report:
            self._say(report["summary"])

    def export_face_dxf(self) -> None:
        faces = [sub for _fid, sub in self._picked if self._is_face(sub)]
        if len(faces) != 1:
            self._say("Select exactly one flat face to export as DXF.")
            return
        path = self._dxf_save_path("Export face as DXF", "_face")
        if path:
            self._dxf_done(self._run(lambda: self.session.export_face_dxf(faces[0], path)))

    def _is_face(self, sub) -> bool:
        try:
            return self.kernel.selector_for(sub)[0] == "face"
        except ForgeCadError:
            return False

    def batch_export(self) -> None:
        from forgecad.exchange.batch import batch_export, find_documents, summarize
        source = QFileDialog.getExistingDirectory(self, "Folder with documents to export")
        if not source:
            return
        sources = find_documents(source, recursive=False)
        if not sources:
            QMessageBox.information(self, APP_NAME, f"No {FILE_EXTENSION} documents in {source}.")
            return
        out = QFileDialog.getExistingDirectory(self, "Folder to write the exported files to", source)
        if not out:
            return
        fmt, ok = QInputDialog.getItem(self, "Batch export", f"Export {len(sources)} document(s) as:",
                                       ["STEP", "IGES", "STL"], 0, False)
        if not ok:
            return
        overwrite = QMessageBox.question(
            self, APP_NAME, "Overwrite files that already exist in the output folder?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
        dialog = QProgressDialog("Exporting...", "Cancel", 0, len(sources), self)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)

        def progress(done: int, total: int, name: str) -> bool:
            dialog.setValue(done)
            dialog.setLabelText(f"Exporting {name}..." if name else "Done")
            QApplication.processEvents()
            return not dialog.wasCanceled()

        results = self._run(lambda: batch_export(sources, out, self.kernel, fmt.lower(),
                                                 overwrite=overwrite, progress=progress))
        dialog.close()
        if results is None:
            return
        text = summarize(results)
        self._say(text)
        good = sum(1 for r in results if r.ok)
        box = QMessageBox.information if good == len(results) else QMessageBox.warning
        box(self, APP_NAME, text.splitlines()[0] + "\n\nDetails are in the Messages panel.")

    def import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import", "", _IMPORT_FILTER)
        if not path:
            return
        result = self._run(lambda: self.session.execute(ImportFile(path)))
        if not result:
            return
        feature = self.session.document.find(result["feature_id"])
        for line in result["report"].splitlines():
            self._say(line)
        sig = feature.signature
        if sig is not None:
            b = sig.bbox
            self._say(f"Imported {os.path.basename(path)}: {sig.solids} solid(s), "
                      f"{sig.faces} face(s), volume {sig.volume:.3f} mm^3, size "
                      f"{b[3] - b[0]:.3f} x {b[4] - b[1]:.3f} x {b[5] - b[2]:.3f} mm.")
        self.tree.populate(self.session.document, feature.id)
        self.props.show_feature(feature)
        self.viewport.fit()

    def import_step(self) -> None:
        self.import_file()

    # ---- McMaster-Carr ----------------------------------------------------------------------
    mcmaster_settings_file = None          # tests point this elsewhere
    mcmaster_client_factory = None

    def mcmaster_settings(self) -> None:
        from forgecad.exchange import mcmaster as mc
        from forgecad.ui.dialogs import McMasterDialog
        dlg = McMasterDialog(mc.load_settings(self.mcmaster_settings_file), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        values = dlg.values()
        try:
            mc.save_settings(values, self.mcmaster_settings_file)
        except OSError as exc:
            self._say(f"Could not save the McMaster-Carr settings: {exc}")
            return
        self._mcmaster_session = dict(values)         # passwords kept for this session even if not saved
        self._say("McMaster-Carr settings saved." + ("" if values["remember"] else
                                                     " Passwords are kept only until ForgeCAD closes."))

    def mcmaster_part(self, part: str | None = None) -> str | None:
        """Download a McMaster-Carr part's STEP model by part number and import it."""
        from forgecad.app_info import user_data_dir
        from forgecad.exchange import mcmaster as mc
        if part is None:
            part, ok = QInputDialog.getText(self, "McMaster-Carr part", "Part number (e.g. 91251A540):")
            if not ok or not part.strip():
                return None
        values = {**mc.load_settings(self.mcmaster_settings_file), **getattr(self, "_mcmaster_session", {})}
        if not values.get("username") or not values.get("password"):
            self._say("Set up McMaster-Carr first (Tools > McMaster-Carr Settings): it needs the API "
                      "certificate McMaster-Carr issues to approved customers. Or download the STEP file "
                      "from mcmaster.com and use File > Import.")
            return None

        def fetch():
            factory = self.mcmaster_client_factory or (lambda v: mc.McMasterClient(
                v["username"], v["password"], v["cert_path"], v["cert_password"]))
            client = factory(values)
            return client.download_step(part, str(user_data_dir() / "mcmaster"))
        got = self._run(fetch)
        if got is None:
            return None
        path, info = got
        result = self._run(lambda: self.session.execute(ImportFile(path)))
        if not result:
            return None
        feature = self.session.document.find(result["feature_id"])
        feature.name = self.session.document.unique_name(f"McMaster {info.get('PartNumber', part)} ")
        self._after_create(result)
        self._say(f"Imported {mc.describe(info)}.")
        for spec in info.get("Specifications", [])[:12]:
            self._say(f"  {spec.get('Attribute')}: {', '.join(map(str, spec.get('Values', [])))}")
        return feature.id

    def import_separate(self) -> None:
        """Import a STEP file with one body per solid, names and colours as in the file."""
        path, _ = QFileDialog.getOpenFileName(self, "Import as separate bodies", "", _IMPORT_FILTER)
        if not path:
            return
        result = self._run(lambda: self.session.execute(ImportFile(path, split=True)))
        if result:
            for line in result["report"].splitlines():
                self._say(line)
            self.viewport.fit()

    # --- drafting -------------------------------------------------------------------
    @property
    def draft(self):
        return self.drawing_editor.session

    def _ask_fcf(self, current=None):
        from forgecad.ui.drafting_dialogs import FcfDialog
        session = self.drawing_editor.session
        dlg = FcfDialog(self, session.drawing.style.units if session else "inch", current)
        return dlg.values() if dlg.exec() else None

    def _ask_thread(self):
        from forgecad.ui.drafting_dialogs import ask_thread
        return ask_thread(self)

    def _on_ribbon_page(self, index: int) -> None:
        """The Drawing tab shows the open drawing; the other tabs show the model."""
        on_drawing = self.ribbon.widget(index) is self.ribbon.pages.get("Drawing")
        if on_drawing and self.draft is not None:
            self.stack.setCurrentWidget(self.drawing_editor)
        elif not on_drawing and self.stack.currentWidget() is self.drawing_editor:
            self.stack.setCurrentWidget(self.canvas if self._active_sketch else self.viewport)

    def _ask_drawing_text(self, title: str, current: str = ""):
        text, ok = QInputDialog.getMultiLineText(self, title, "Text:", current)
        return text if ok else None

    def _show_drawing(self, session) -> None:
        self.drawing_editor.set_session(session)
        self.stack.setCurrentWidget(self.drawing_editor)
        self._constraints_dock.hide()
        self.ribbon.show_page("Drawing")
        self._sync_drawing_actions()
        self._drawing_changed()

    def _sync_drawing_actions(self) -> None:
        on = self.draft is not None
        for act in self._drawing_actions:
            act.setEnabled(on)

    def _drawing_changed(self) -> None:
        d = self.draft
        if d is None:
            return
        name = os.path.basename(d.drawing.path) if d.drawing.path else "new drawing"
        self.setWindowTitle(f"{APP_NAME} - {name}{' *' if d.dirty else ''}")
        if d.detached:
            self.statusBar().showMessage(f"{d.detached} annotation(s) no longer find what they measured "
                                         "(shown red): move or delete them.", 30000)

    def _confirm_drawing_discard(self) -> bool:
        d = self.draft
        if d is None or not d.dirty:
            return True
        answer = QMessageBox.question(self, APP_NAME, "Save changes to the drawing?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                      | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_drawing()
        return answer == QMessageBox.StandardButton.Discard

    def new_drawing(self, part: str | None = None, values: dict | None = None) -> None:
        """A drawing of a part file (the open document when it is saved), its views made at once."""
        from forgecad.drafting.session import drawing_for_part
        if not self._confirm_drawing_discard():
            return
        shapes, material = None, ""
        doc = self.session.document
        if part is None and self._assembly is not None and self._assembly.path:
            part = self._assembly.path                # the open assembly
        if part is None:
            if doc.path and doc.valid_bodies():
                if doc.dirty and not self.save_document():
                    return
                part, shapes = doc.path, [b.result for b in doc.valid_bodies()]
                from forgecad.core.materials import DEFAULT_MATERIAL
                material = doc.properties.get("material", DEFAULT_MATERIAL)
            else:
                part, _ = QFileDialog.getOpenFileName(self, "Part or assembly to draw", "",
                                                      "Parts and assemblies (*.fcad *.fcasm *.step *.stp *.iges *.igs *.stl)")
                if not part:
                    return
        if values is None:
            from forgecad.ui.drafting_dialogs import NewDrawingDialog
            dialog = NewDrawingDialog("inch" if doc.units != "mm" or not doc.path else "mm", self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            values = dialog.values()
        path = os.path.splitext(part)[0] + ".fcdrw"
        self.statusBar().showMessage("Projecting the views...", 0)
        session = self._run(lambda: drawing_for_part(self.kernel, part, path, values.get("units", "inch"),
                                                     values["orients"], values.get("layout", "separate"),
                                                     values.get("size", "D"), shapes, material))
        if session is None:
            return
        session.dirty = True
        self._show_drawing(session)
        self._say(f"Drawing of {os.path.basename(part)}: {len(session.drawing.sheets)} sheet(s). "
                  "Use Smart Dimension and the callouts on the Drawing tab, then Export PDF.")

    def open_drawing(self, path: str | None = None) -> None:
        from forgecad.drafting.model import load_drawing
        from forgecad.drafting.session import DraftSession
        if not self._confirm_drawing_discard():
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open drawing", "", "ForgeCAD drawings (*.fcdrw)")
            if not path:
                return
        session = self._run(lambda: DraftSession(self.kernel, load_drawing(path)))
        if session is not None:
            self._show_drawing(session)
            self._say(f"Opened {os.path.basename(path)}" + (f"; {session.detached} annotation(s) detached."
                                                           if session.detached else "."))

    def save_drawing(self, ask: bool = False) -> bool:
        from forgecad.drafting.model import save_drawing
        d = self.draft
        if d is None:
            return False
        path = d.drawing.path
        if ask or not path:
            path, _ = QFileDialog.getSaveFileName(self, "Save drawing", path or "drawing.fcdrw",
                                                  "ForgeCAD drawings (*.fcdrw)")
            if not path:
                return False
            if not path.lower().endswith(".fcdrw"):
                path += ".fcdrw"
        if self._run(lambda: save_drawing(d.drawing, path) or True) is None:
            return False
        d.dirty = False
        self._drawing_changed()
        self._say(f"Saved {path}")
        return True

    def close_drawing(self) -> None:
        if not self._confirm_drawing_discard():
            return
        self.drawing_editor.set_session(None)
        self.stack.setCurrentWidget(self.viewport)
        self.ribbon.show_page("Home")
        self.setWindowTitle(APP_NAME)
        self._sync_drawing_actions()

    def _sheet(self):
        return self.drawing_editor.canvas.sheet

    def _draft_change(self, what, message: str = "") -> None:
        if self._run(lambda: what() or True) is not None:
            self.drawing_editor.sync_tabs()
            self._drawing_changed()
            if message:
                self._say(message)

    def drawing_generate(self) -> None:
        from forgecad.ui.drafting_dialogs import NewDrawingDialog
        dialog = NewDrawingDialog(self.draft.drawing.style.units, self)
        dialog.units.setEnabled(False)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            v = dialog.values()
            self._draft_change(lambda: self.draft.generate(v["orients"], v["layout"], v["size"]), "Views added.")

    def drawing_add_view(self) -> None:
        from forgecad.ui.drafting_dialogs import AddViewDialog
        dialog = AddViewDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            v = dialog.values()
            self._draft_change(lambda: self.draft.add_view(self._sheet(), v["orient"], v["scale"]))

    def _selected_view(self):
        canvas = self.drawing_editor.canvas
        if canvas.selected_view:
            return canvas.selected_view
        sheet = self._sheet()
        if sheet is not None and len(sheet.views) == 1:
            return sheet.views[0].id
        self._say("Select a view first (Select tool, click the view).")
        return None

    def drawing_view_scale(self) -> None:
        from forgecad.ui.drafting_dialogs import ask_scale
        vid = self._selected_view()
        if vid:
            _s, view = self.draft.drawing.find_view(vid)
            s = ask_scale(self, view.scale)
            if s:
                self._draft_change(lambda: self.draft.set_view(vid, scale=s))

    def drawing_toggle_hidden(self) -> None:
        vid = self._selected_view()
        if vid:
            _s, view = self.draft.drawing.find_view(vid)
            self._draft_change(lambda: self.draft.set_view(vid, hidden=not view.hidden))

    def drawing_remove_breakouts(self) -> None:
        vid = self._selected_view()
        if vid:
            self._draft_change(lambda: self.draft.remove_breakouts(vid), "Broken-out sections removed.")

    def drawing_add_sheet(self) -> None:
        if self.draft is None:
            return
        self._draft_change(lambda: self.draft.change(lambda: self.draft.drawing.add_sheet()))
        self.drawing_editor.show_sheet(len(self.draft.drawing.sheets) - 1)

    def drawing_sheet_size(self) -> None:
        from forgecad.drafting.model import SHEETS
        sheet = self._sheet()
        items = list(SHEETS)
        size, ok = QInputDialog.getItem(self, "Sheet size", "Size:", items, items.index(sheet.size), False)
        if ok:
            self._draft_change(lambda: self.draft.set_sheet_size(sheet, size))

    def drawing_delete_sheet(self) -> None:
        sheet = self._sheet()
        if sheet is not None:
            self._draft_change(lambda: self.draft.delete_sheet(sheet), f"Deleted {sheet.name}.")

    def drawing_callout_holes(self) -> None:
        sheet = self._sheet()
        if sheet is None:
            return
        added = self._run(lambda: self.draft.callout_holes(sheet))
        if added is not None:
            self.drawing_editor.canvas.update()
            self._drawing_changed()
            self._say(f"Added {len(added)} hole callout(s)." if added else "No holes seen end on in these views.")

    def drawing_parts_list(self) -> None:
        sheet = self._sheet()
        if sheet is not None:
            self._draft_change(lambda: self.draft.add_parts_list(sheet), "Parts list added above the title block.")

    def drawing_balloon_parts(self) -> None:
        vid = self._selected_view()
        if vid:
            added = self._run(lambda: self.draft.balloon_parts(vid))
            if added is not None:
                self.drawing_editor.canvas.update()
                self._drawing_changed()
                self._say(f"Added {len(added)} balloon(s), numbered as in the parts list.")

    def drawing_undo(self) -> None:
        if self.draft is not None and self.draft.undo():
            self.drawing_editor.sync_tabs()
            self._drawing_changed()

    def drawing_redo(self) -> None:
        if self.draft is not None and self.draft.redo():
            self.drawing_editor.sync_tabs()
            self._drawing_changed()

    def drawing_refresh(self) -> None:
        detached = self._run(lambda: self.draft.refresh(reload=True))
        if detached is not None:
            self.drawing_editor.canvas.update()
            self._say("Views updated from the part." + (f" {detached} annotation(s) detached (red)." if detached else ""))

    def drawing_title_block(self) -> None:
        from forgecad.ui.drafting_dialogs import TitleBlockDialog
        dialog = TitleBlockDialog(self.draft.drawing.title, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.values()
            self._draft_change(lambda: self.draft.set_title(**values))

    def drawing_style(self) -> None:
        from forgecad.ui.drafting_dialogs import StyleDialog
        dialog = StyleDialog(self.draft.drawing.style, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.values()
            self._draft_change(lambda: self.draft.set_style(**values))

    def drawing_export_pdf(self, path: str | None = None) -> None:
        from forgecad.drafting.export import export_pdf
        if path is None:
            base = os.path.splitext(self.draft.drawing.path or "drawing")[0]
            path, _ = QFileDialog.getSaveFileName(self, "Export PDF", base + ".pdf", "PDF (*.pdf)")
            if not path:
                return
        report = self._run(lambda: export_pdf(self.draft, path))
        if report:
            self._say(report["summary"])

    def drawing_export_dxf(self, path: str | None = None) -> None:
        from forgecad.drafting.export import export_dxf
        if path is None:
            base = os.path.splitext(self.draft.drawing.path or "drawing")[0]
            path, _ = QFileDialog.getSaveFileName(self, "Export DXF", base + ".dxf", "DXF (*.dxf)")
            if not path:
                return
        report = self._run(lambda: export_dxf(self.draft, path))
        if report:
            self._say(report["summary"])

    def closeEvent(self, event) -> None:
        if self._confirm_discard():
            self._autosave_timer.stop()
            if self._slot is not None:
                self._slot.close()
                self._slot = None
            event.accept()
        else:
            event.ignore()
