# Changelog

Entries list only what is implemented. Each release separates what passed
automated tests from what is written but has not yet been executed (code that
needs OCCT or Qt, which were not available when it was written).

## 0.2.0 - 2026-11-29

### Added, with automated tests that pass (kernel-independent)
- **STL export** at three mesh accuracies, verified by an independent STL
  reader: watertight, consistently oriented, volume and size within the mesh
  tolerance of the model.
- **IGES export and import** (mm or inch); the unit is read back from the
  IGES global section. A reimport without solids is reported as a note.
- **Batch export** of a folder of documents to STEP, IGES or STL, from the
  File menu or `python -m forgecad.tools.batch_export`. Documents that fail
  to rebuild, rebuild differently, or would overwrite a file are skipped
  with a reason; one bad file never stops the batch.
- **Import diagnosis and repair** for STEP/IGES: validity, solids, loose
  shells and faces, tolerances. Files that are not clean solids get a repair
  pass that is kept only if valid and no worse. Policy auto/always/never and
  a sewing tolerance on the `import_file` command. Report stored with the body.
- **Sketch tools**: arcs, chained lines, regular polygons, shared end points,
  snapping to existing points, dragging points (arcs stay round), typing
  point coordinates and circle diameters. Profiles with arcs, including
  slots and D shapes, with exact areas.
- **Autosave and crash recovery**: locked per-window recovery slot, written
  every 60 s while there are unsaved changes; work left by a crashed session
  is offered at start-up.
- **Incremental recompute**: fingerprinted features and a result cache; edits
  rebuild only what changed, undo/redo usually rebuild nothing.
- Commands: `sketch_add_line`, `sketch_add_arc`, `sketch_add_polygon`,
  `sketch_move_point`, `sketch_set_circle_radius`, `import_file`
  (`import_step` kept for compatibility).

### Added, tests written but not yet executed (need OCCT / Qt installed)
- OCCT: STL meshing/writing, IGES read/write, arc edges in profiles and
  sketch wireframes, shape diagnosis, repair (ShapeFix, sewing, shells to
  solids). Tests in `tests/test_occt_kernel.py`.
- UI: export/import/batch menu entries, STL quality choice, progress dialog,
  Line/Arc/Polygon tools, point dragging and edit dialogs, recovery prompt,
  QLockFile-based recovery lock. Tests in `tests/test_gui_smoke.py`.

## 0.1.0 - 2026-11-29 - Milestone 1: foundation

### Added, with automated tests that pass (kernel-independent)
- Sketch model: points, lines, circles; rectangle and circle construction;
  input validation; removal with orphan-point cleanup; serialisation.
- Closed-profile extraction: point welding, loop chaining, even-odd nesting
  (holes and islands); rejection of empty, open, branching, self-crossing,
  touching, overlapping and duplicate geometry with located messages.
- Feature system: `Feature` base class, registry, `Sketch`, `Extrude`
  (distance / reverse / symmetric) and `Imported body` features.
- Recompute engine: ordered walk, per-feature failure capture, blocking of
  dependents, preservation of the last valid shape, suppression.
- Command API: validated commands, plain-data entry point (`execute_dict`),
  command log, snapshot undo/redo, rollback on failure.
- Native `.fcad` format: atomic save, versioned schema, rebuild-and-compare
  verification on open, rejection of malformed or newer files.
- STEP export verification logic: reopen, validity, solid count, volume,
  area, bounding box and declared-unit comparison.

### Added, tests written but not yet executed (need OCCT / Qt installed)
- OCCT kernel adapter: planar faces with holes, prism extrusion with
  analytic area and volume cross-checks, BRepCheck validation, measurement,
  BREP serialisation, STEP AP214 read/write in mm or inch.
- Desktop UI: main window, OCCT 3D viewport with navigation and standard
  views, 2D sketch editor, model tree, property editor, messages panel,
  menus and shortcuts.
- `scripts/verify_milestone1.py`: headless end-to-end check of milestone
  steps 3-11.
