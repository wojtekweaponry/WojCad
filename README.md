# ForgeCAD

A locally running, parametric 3D mechanical CAD application built on Open CASCADE
Technology (OCCT), Python and Qt. No cloud, no subscription; your files stay on
your machine.

**Status: version 0.4.0.** Constrained sketching; extrude/cut, revolve, loft, sweep, Booleans, fillets, chamfers, patterns, holes; direct editing (push/pull, remove faces, shell, draft) on picked faces; verified STEP/IGES/STL exchange; native CAD import via cadmpeg. See `CHANGELOG.md` for what
exists, `ROADMAP.md` for what comes next, and `docs/ARCHITECTURE.md` for how it
is put together.

> **Verification status.** Every commit is tested on GitHub's Windows and
> Linux machines with the real OCCT kernel and Qt: 264 tests, nothing skipped,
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

Linux (one step, as on Windows: venv, requirements, tests, end-to-end check,
menu and desktop entries, `.fcad` association):

```bash
cd forgecad
bash scripts/setup_linux.sh
```

Or by hand:

```bash
cd forgecad
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

The first install downloads roughly 600 MB (OCCT, VTK, Qt).

## Getting updates

The code is on GitHub. With Git for Windows installed:

```powershell
git clone https://github.com/wojtekweaponry/WojCad.git forgecad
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

### The Claude assistant (optional)

Tools > Claude Settings: paste an Anthropic API key (make one at
console.anthropic.com; requests are billed to that account, a few cents each)
and choose a model. Then type in the Claude panel (Tools > Claude Assistant,
Ctrl+Shift+Space): "make the holes 8 mm", "a 60 x 40 x 6 bracket with two M5
holes 40 mm apart". Claude makes ordinary features in the tree that you edit,
undo or delete yourself; Undo Claude's Changes takes back a whole request.
Pick a face first to say "this face". Your request and a description of the
open part (features, sizes, parameters) are sent to Anthropic; files are not.
Untick "Show the Claude panel" in its settings to hide it.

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
   - **Variables** panel: Add `width = 40`. Right-click the extrude in the
     model tree > *Drive by Expression*, choose the distance, type `width/4`:
     the solid becomes 10 mm thick. Change `width` to 80: it rebuilds at 20 mm.
   - **Model > Move / Rotate Body**: move the plate 50 mm in X.
   - **File > Export Drawing** (Ctrl+D): open the DXF in another CAD program
     and print the SVG at 100 %; the 40 mm dimension must measure 40 mm.
   - **File > Export 3MF**: open it in your slicer; the body name and size match.
   - Click the top face, **Selection > Export Selected Face as Cutting
     G-code**: open the `.nc` file in your controller's simulator (or an online
     G-code viewer) and check the toolpath: hole first, then the outline,
     lead-ins in the scrap. Do not cut until the simulator run looks right.
   - In a sketch: **Sketch > Import DXF into Sketch** with a DXF from another
     program, then **Export Sketch as DXF** and open it in that program again.
   - Drag handle: **Selection > Drag Handle on Picked Faces** (Shift+H), click the
     plate's top face. Arrows (blue up, orange and green along the face) and
     purple rings appear on it. Drag the blue arrow up: the status bar counts in
     0.5 mm steps (Shift: 0.01 mm); release and the plate is that much thicker.
     Drag the orange arrow (the face slides), a ring (the face tilts). Orbiting
     still works when you drag off the handle.
   - With an API key set: in the Claude panel ask for "a 50 x 30 x 8 mm block
     with a 10 mm hole through the middle". Expect a sketch, an extrude and a
     hole in the tree; change the hole size yourself; Undo Claude's Changes
     removes what Claude added.
   - **Model > Screw / Bolt / Nut**: make a 1/4-20 x 1 socket head cap screw
     with a modeled thread; check it against a real one with calipers.
   - **Tools > Keyboard Shortcuts**: find Fill Pattern, click the keys box,
     press Ctrl+Shift+F, Set. Close, press Ctrl+Shift+F: the Fill Pattern
     dialog opens. Restart ForgeCAD: the key still works.
   - Make an unsaved change, wait a minute, end the process from Task Manager,
     start again: the recovery prompt appears.
   - Example files: the setup script writes an `examples` folder (or run
     `python -m forgecad.tools.make_examples examples`). With them:
     - **Assembly > Open Assembly**, `gears.fcasm`. **Assembly > Motion Study**,
       choose the first *turn* mate, from 0 to 360 in 24 steps: wheel 1 turns
       once, wheel 2 twice the other way, the car slides along the base
       (62.8 mm, a 20 mm pinion's turn) and the summary says where each went.
       The assembly panel lists the gear and rack couplings.
     - **Drawing > Open Drawing**, `plate.fcdrw`: the front view is cut away
       round the first hole and hatched. With the Broken-out tool, click a
       box round the second hole in the front view, double-click the last
       corner, then click that hole's centre in the top view. **Drawing >
       Remove Broken-out Sections** takes them off the selected view.
     - Open `pocket_rough_8mm.nc` and `pocket_rest_3mm.nc` in a G-code
       simulator: the first ramps into each level and never plunges; the
       second runs only round the pocket's corners, down the slot and over
       the last layer of floor. Do not cut from either until a simulator run
       looks right.
   - Import an STL of a part with a domed or ball-nosed feature (**File >
     Import**): the report lists what was rebuilt (e.g. "dome R6") and what
     was left as facets.

If the viewport stays blank or the application reports that the 3D viewport
could not start, the rest of the application still works; send the log file
(`%APPDATA%\ForgeCAD\forgecad.log` on Windows, `~/.local/state/ForgeCAD/` on
Linux). This is the least-proven part of the release - see Known limitations.

## What it does

- 3D viewport: orbit, pan, zoom, standard views, perspective/orthographic,
  grid; click faces and edges to select them (Shift adds), hover highlight.
- Sketches on XY/XZ/YZ, offset planes, or a picked flat face: lines,
  rectangles, circles, arcs, polygons, slots, corner fillets, construction
  geometry; constraints and dimensions with an honest solver status.
- Features: extrude (new/add/cut, two-sided, through all), revolve, loft,
  sweep, Booleans, fillet, chamfer, linear/circular pattern, mirror, standard
  metric holes.
- Direct editing on any solid, including imports: push/pull flat and curved
  faces, push/pull up to a face (flat or curved target), recognise and
  remove whole holes and bosses from one picked face, remove
  faces (holes, bosses, fillets), shell, draft; "related faces" widening.
- Parametric variables: named values and expressions (`width/2 + 1in`,
  `sqrt(a**2 + b**2)`) that drive feature parameters and sketch dimensions.
- Move / rotate bodies.
- History tree with failed/blocked/suppressed states; every edit a validated,
  logged, undoable command; incremental recompute; autosave and recovery.
- STEP (with body names), IGES and STL export, each verified by read-back;
  batch export; STEP/IGES/STL import with diagnosis and repair; native CAD
  import through cadmpeg.
- 2D for the shop: DXF export of sketches, sections and flat faces; DXF
  import into sketches; drawings with front/top/right/isometric hidden-line
  views and overall dimensions (DXF, plus SVG to print at 1:1).
- 3MF export for 3D printing (named bodies, millimetres).
- Rhino .3dm: exact NURBS import of surfaces and solids; export as named meshes.
- 3D finishing G-code for milling (ball or flat end mill, gouge-checked).
- Sheet metal: flat patterns of bent parts (K-factor, bend lines with
  direction, angle and radius) as DXF for the laser or plasma table.
- Profile-cutting G-code for plasma, laser and waterjet: holes first, lead-ins
  from the scrap side, cut direction for the good side, kerf compensation,
  checked by replaying the program. Always dry-run in your controller.
- Measuring that knows holes, fillets and centre distances; body mass in the
  chosen material.
- Synchronous-style editing: live rules (coplanar faces, equal holes) and
  driving dimensions typed on the solid.
- STL editing: holes, bosses and rounds in a mesh are rebuilt as real
  geometry on import.
- Sketch on any flat face (sloped too), project edges, 3-point and tangent
  arcs, trim, extend, mirror, and constraints inferred while drawing.
- Thin walls from open sketches, ribs, patterns along a path.
- Lengths typed in inches or as sums anywhere (1.5in, 3/8", 10 + 2in).
- Body colours kept in STEP files.
- AI/scripting: command catalogue and JSON script runner.
- Reference planes (offset, at an angle, tangent to a cylinder, midway,
  through 3 points) that sketches and cuts follow; kept relationships
  between faces (keep coplanar, coaxial, offset).
- Assemblies of part files: mate, align, axial, insert, connect, parallel,
  angle, turn (signed, about an axis), tangent, center, lock and ground,
  picked on faces and edges; couplings between mates (gear pair, rack and
  pinion, screw, cam table) that motion studies carry along; interference
  check; STEP export with one named solid per part.
- Drafting: drawings of parts and assemblies, every view at once (one per
  sheet or together), US title block and revision history, inch (.xxx) or
  mm; snapped smart/horizontal/vertical/aligned, radius, diameter and angle
  dimensions; hole callouts with count, THRU/depth, counterbores and thread
  sizes (all holes in one click); notes, leaders, balloons; section, offset-section
  and broken-out section views with hatching, detail views; parts lists and part balloons for assemblies;
  dimensions follow the part on refresh; PDF (one page per sheet) and DXF.
- Export sets: STEP, IGES, STL, 3MF, 3DM and a drawing written together,
  each verified, with dated backups, optionally on every save.
- IGES/STEP made of splines only (as some CAD systems write them) is rebuilt
  as true planes, cylinders and cones on import, so holes and flats behave.
- Ribbon window with ForgeCAD's own icons, model tree over properties,
  view cube.

## Known limitations (0.11.0)

- Interactive viewport, 3D picking and the drag handle not yet verified on a
  real screen; the Claude panel not yet run against the real API.
- Direct editing has push/pull, stretch, hole / pocket / fillet edits,
  live rules (coplanar, equal holes, concentric, symmetric) and driving
  dimensions (face distance, hole / boss radius, angle). Not yet: a tangent
  live rule, several locked dimensions solved together, angle dimensions
  about slanted hinge lines.
- STL facets are rebuilt as true geometry for holes, bosses, straight
  rounds, countersinks, counterbores, domes, spherical pockets, ball-nosed
  holes and ring grooves. A round along the
  circular edge of a boss or hole stays as facets, with that boss or hole
  (the report names them); so do tori that go part of the way round.
- No installer yet: an unsigned Windows executable is blocked by Smart App
  Control, so setup stays the script in scripts/ until a signing
  certificate is chosen.
- Picked faces are remembered as geometric rules, so an upstream change that
  moves a face can make a later edit miss it; the edit then fails visibly
  rather than hitting the wrong face.
- Sketch editing happens in a separate 2D view, not in place in 3D.
- One document per window; millimetres in the UI (inch honoured in export).
- Native CAD import depends on cadmpeg's early support for each format.
- Linux needs X11 or XWayland for the viewport.
- Flat patterns need straight bends and corner relief where flanges meet;
  K-factor is one value per part.
- 2D profile G-code has no router (Z / tool-radius) mode. 3D roughing runs
  straight parallel passes only (no contour-following or adaptive paths);
  rest machining works from the earlier pass's settings, not from a
  measured stock; no G-code here has been run on a machine yet.
- Drawings: no revolved sections; broken-out sections have straight break
  lines (no freehand or spline outline); offset sections show a line
  where the cut steps; auxiliary views are drawn level, not turned to line up
  with the edge they look at.
- Assemblies: couplings tie mate values together (gear, rack, screw, cam
  table); they do not read tooth counts or cam shapes off the parts, and
  there is no path coupling yet; mate limits are reported when passed,
  not enforced by stopping the parts; mates are solved part by part in the order parts were
  placed.
- Spline-only imports: faces that do not validate after conversion stay
  splines (blends, some hole walls), so a hole there reads as a plain
  diameter.
- Parasolid files cannot be written (it needs Siemens' licensed kernel).
- Rhino .3dm export writes meshes (rhino3dm cannot write trimmed NURBS);
  use STEP for exact geometry.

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

## Licence and contributing

ForgeCAD is free software: you can use, study, change and share it under the
GNU Affero General Public License, version 3 or later (LICENSE, NOTICE). It
comes with no warranty; check every part and every toolpath before you make
it. Contributions are welcome - see CONTRIBUTING.md. Dependency licences and
the rules for adding code from other projects are in docs/THIRD_PARTY.md.

Batch export from the command line:

```
python -m forgecad.tools.batch_export C:\Parts C:\Parts\step --format step [--unit inch] [--recursive] [--overwrite]
```

Build a part from a JSON command script (for automation or AI assistants):

```
python -m forgecad.tools.run_commands bracket.json bracket.fcad --step bracket.step
python -m forgecad.tools.run_commands --catalog > commands.json
```
