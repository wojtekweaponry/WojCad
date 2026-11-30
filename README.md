# ForgeCAD

A locally running, parametric 3D mechanical CAD application built on Open CASCADE
Technology (OCCT), Python and Qt. No cloud, no subscription; your files stay on
your machine.

**Status: version 0.3.0.** Sketching with constraints, extrude/cut, revolve, Booleans, fillets, chamfers, patterns, holes, verified STEP/IGES/STL exchange. See `CHANGELOG.md` for what
exists, `ROADMAP.md` for what comes next, and `docs/ARCHITECTURE.md` for how it
is put together.

> **Verification status.** Every commit is tested on GitHub's Windows and
> Linux machines with the real OCCT kernel and Qt: 224 tests, nothing skipped,
> plus an end-to-end check. Only the interactive 3D viewport (drawing on a real
> screen, mouse navigation) is not covered by CI; check it by hand.

## Requirements

- Windows 10/11 64-bit, or Linux x86-64 (Linux Mint 21+; X11 session, or XWayland)
- Python 3.10 - 3.13, 64-bit (3.12 recommended)
- A graphics driver with OpenGL 3.3 or newer

| Component | Package | Licence |
|---|---|---|
| Geometry kernel | OCCT 7.9 via `cadquery-ocp` (OCP bindings) | OCCT: LGPL-2.1 with Open CASCADE exception; OCP: Apache-2.0 |
| User interface | `PySide6` (Qt 6) | LGPL-3.0 |
| Tests | `pytest` | MIT |

All three permit commercial use and redistribution without fees. The LGPL
components must stay replaceable by the user (ship them as separate
libraries, include their licence texts, do not statically link). Confirm the
licence metadata of the exact versions you ship before distributing.

## Install

Windows (PowerShell):

```powershell
cd forgecad
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Linux:

```bash
cd forgecad
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

The first install downloads roughly 600 MB (OCCT, VTK, Qt).

## Getting updates

The code lives in a private GitHub repository. With Git for Windows installed:

```powershell
git clone https://github.com/wojtekweaponry/forgecad.git
cd forgecad
# later, to update:
git pull
pip install -r requirements.txt
```

## Run

```bash
python -m forgecad                 # start with an empty document
python -m forgecad part.fcad       # open a document
```

## Verifying

```bash
python -m pytest -q                        # 1. all automated tests
python scripts/verify_milestone1.py out    # 2. headless end-to-end run on real OCCT
python -m forgecad                         # 3. the application itself
```

1. Expect every test to pass and none to be skipped. A skip means a library
   is missing.
2. Prints PASS/FAIL for milestone steps 3-11 and leaves `milestone1.fcad` and
   `milestone1.step` in `out/`. Open the STEP file in another CAD program as
   an independent check: a 40 x 30 x 10 mm plate with a 10 mm through hole,
   volume 11214.602 mm^3.
3. By hand, in the application:
   - **Sketch > New Sketch** (S), choose the XY plane.
   - Rectangle tool (R): click two corners. Circle tool (C): click centre, then
     a point on the circle, inside the rectangle. Or use *Rectangle/Circle by
     Size* for exact values.
   - Try a slot: Line (L) and Arc (A, centre - start - end, counter-clockwise)
     snapping to each other's end points; and Polygon. Drag a corner in Select
     mode; double-click a point or circle to type values.
   - **Finish Sketch** (Ctrl+Enter), then **Model > Extrude** (E), enter 10.
   - The plate with a hole appears. Orbit with left-drag, pan with middle- or
     right-drag, zoom with the wheel; 1 / 3 / 7 / 0 give front / right / top /
     isometric; F fits; P toggles perspective.
   - Select the extrude in the model tree, change the distance in Properties,
     Apply: the solid rebuilds. Ctrl+Z / Ctrl+Y undo and redo.
   - Double-click the sketch to edit it. Delete one rectangle line: the extrude
     is marked *Failed* with the reason, and the last valid solid stays visible.
   - **File > Save**, **File > New**, **File > Open** the saved file.
   - **File > Export STEP**: the result dialog reports the reimport comparison.
   - **File > Export IGES / Export STL / Batch Export**: each reports its
     read-back verification.
   - **File > New**, **File > Import STEP / IGES**: the Messages panel and the
     Properties panel show the import diagnosis and any repair.
   - Make an unsaved change, wait a minute, end the process from Task Manager,
     start again: the recovery prompt appears.

If the viewport stays blank or the application reports that the 3D viewport
could not start, the rest of the application still works; send the log file
(`%APPDATA%\ForgeCAD\forgecad.log` on Windows, `~/.local/state/ForgeCAD/` on
Linux). This is the least-proven part of the release - see Known limitations.

## What it does

- 3D viewport: orbit, pan, zoom, orthographic/perspective, standard views,
  fit, grid, axis triad.
- Sketches on XY/XZ/YZ or planes offset from them: lines, rectangles,
  circles, arcs, polygons, construction geometry; snapping; dragging.
- Constraints and dimensions with a solver and honest status (free, fully
  constrained, conflicting); redundant or conflicting constraints refused.
- Extrude as new body, add, or cut (pocket); revolve and revolved cut;
  Boolean union/subtract/intersect; fillet and chamfer (edges chosen by rule
  for now); linear/circular pattern and mirror; standard metric holes
  (clearance, tapped, counterbore, countersink).
- Model tree with history, dependencies, bodies and failed/blocked/suppressed
  states; property editor; every edit a validated, logged, undoable command;
  only changed features recomputed.
- Native `.fcad` with full history, atomic save, rebuild-and-compare on open,
  autosave and crash recovery.
- STEP, IGES and STL export, each read back and verified; batch export;
  STEP/IGES import with diagnosis and repair.

## Known limitations (0.3.0)

- Interactive 3D viewport not yet verified on a real screen.
- No face/edge/vertex picking in the 3D view: fillets use edge rules, sketches
  go on standard or offset planes rather than on a clicked face.
- References between features are by body, not by individual face or edge,
  so there is no topological-naming problem yet - and no face-based features.
- Sketch editing happens in a separate 2D view, not in place in 3D.
- One document per window; millimetres in the UI (inch honoured in export).
- Hole sizes metric only; check table values against your fastener supplier.
- STEP export carries geometry only (no names or colours yet).
- Linux needs X11 or XWayland for the viewport.

## Project layout

```
forgecad/
  app_info.py          product name, file extension, format version
  core/                errors, units
  kernel/              interface.py (abstract kernel), types.py, occt_kernel.py
  sketch/              sketch.py (model), profiles.py (closed-region detection)
  features/            base.py (Feature + registry), builtin.py, engine.py (recompute)
  document/            document.py, persistence.py (.fcad), session.py (application API),
                       recovery.py (autosave / crash recovery)
  commands/            base.py (Command, CommandBus, undo), modeling.py
  exchange/            step.py, iges.py, stl.py (verified exports), importer.py (diagnosis
                       and repair), batch.py
  tools/               batch_export.py (command line)
  ui/                  main_window.py, viewport.py, sketch_canvas.py, panels.py, dialogs.py,
                       qt_lock.py
tests/                 pytest suite (fakes.py = analytic stand-in kernel)
scripts/               verify_milestone1.py
docs/ARCHITECTURE.md
```

## Development practice

- One feature or fix per commit; tests in the same commit.
- A feature is listed in `CHANGELOG.md` only once it is implemented and tested.
- New modeling operations: subclass `Feature`, decorate with
  `@register_feature`, add a `Command`, add kernel tests. Nothing else changes.
- The GUI never imports OCP outside `ui/viewport.py` and never mutates a
  document except through `Session.execute`.

ForgeCAD is closed-source (see LICENSE). Dependency licences and the rules for adding new ones are in docs/THIRD_PARTY.md.

Batch export from the command line:

```
python -m forgecad.tools.batch_export C:\Parts C:\Parts\step --format step [--unit inch] [--recursive] [--overwrite]
```
