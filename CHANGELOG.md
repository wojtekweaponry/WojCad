# Changelog

Entries list only what is implemented. "Tested" says how.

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
- Command API: nine validated commands, plain-data entry point
  (`execute_dict`), command log, snapshot undo/redo, rollback on failure.
- Native `.fcad` format: atomic save, versioned schema, rebuild-and-compare
  verification on open, rejection of malformed or newer files.
- STEP export verification logic: reopen, validity, solid count, volume,
  area, bounding box and declared-unit comparison.

### Added, tests written but not yet executed (need OCCT / Qt installed)
- OCCT kernel adapter (`kernel/occt_kernel.py`): planar faces with holes,
  prism extrusion with analytic area and volume cross-checks, BRepCheck
  validation, measurement, BREP serialisation, STEP AP214 read/write in mm
  or inch. Tests: `tests/test_occt_kernel.py`.
- Desktop UI (`ui/`): main window, OCCT 3D viewport with navigation and
  standard views, 2D sketch editor, model tree, property editor, messages
  panel, file/undo/sketch/model/view menus and shortcuts.
  Tests: `tests/test_gui_smoke.py` (wiring only; rendering is checked by hand).
- `scripts/verify_milestone1.py`: headless end-to-end check of milestone
  steps 3-11.
