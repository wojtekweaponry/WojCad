# ForgeCAD architecture

## Layers

```
 ui/            Qt widgets. Reads the document, sends commands.
   |                         (viewport.py alone also reads kernel shapes to draw them)
 document/session.py   Session = document + kernel + command bus. The application API.
   |
 commands/      Command objects, CommandBus: validate -> apply -> recompute -> log -> undo
   |
 features/      Feature types + registry, recompute engine
 sketch/        2D model, closed-region extraction
 document/      Document (ordered feature history), .fcad persistence
 exchange/      Verified STEP export
   |
 kernel/interface.py   abstract GeometryKernel  +  kernel/types.py (plain value types)
   |
 kernel/occt_kernel.py   the only modeling code that imports OCP
```

Dependencies point downward only. The ten modules requested in the brief map
as: kernel interface (`kernel/`), document and persistence (`document/`),
feature engine (`features/`), sketch system (`sketch/`), constraint system
(reserved inside `sketch/`, M3), viewport (`ui/viewport.py`), selection and
interaction (`ui/sketch_canvas.py` today, viewport selection in M2), import /
export (`exchange/`), user interface (`ui/`), testing and diagnostics
(`tests/`, `scripts/`, logging).

## Decisions

**OCP rather than pythonocc-core.** Both wrap OCCT 7.9. OCP installs with
plain `pip` on Windows and Linux; pythonocc-core is distributed through conda.
OCP is Apache-2.0, pythonocc LGPL-3.0. Only `occt_kernel.py` and `viewport.py`
would change if this were reversed.

**PySide6 rather than PyQt.** Same Qt, but PySide6 is LGPL; PyQt is GPL or
paid, which conflicts with owning the product outright.

**The kernel is behind an interface.** Shapes travel through the upper layers
as opaque `Shape` handles. This keeps the GUI and the document format free of
OCCT types, and lets the upper layers be tested with an analytic stand-in
(`tests/fakes.py`) on machines without OCCT.

**The kernel refuses to return geometry it cannot vouch for.** `extrude`
compares the built face's area and the solid's volume with the values computed
analytically from the sketch, and runs `BRepCheck_Analyzer`. A mismatch raises;
it never returns a wrong solid.

**Internal units are always millimetres.** The document's unit affects
exchange (and, from M2, display and entry). There is no unit conversion inside
the modeling path, so there is no place for a unit bug to hide there.

**Sketch profiles are resolved in pure Python.** Loop finding, intersection
tests and hole nesting happen before the kernel is involved, so errors are
reported in sketch terms ("line l4 ends at (40, 0) without connecting") rather
than as a kernel failure.

**Every change is a command.** Commands are plain data with a registered
name. The bus validates, applies, recomputes, logs and records undo. On any
failure during apply the document is restored. This is also the AI and
scripting interface: `Session.execute_dict({"command": "create_extrude",
"sketch_id": "f1", "distance": 40})`. Unknown commands and unknown arguments
are rejected.

**Undo is snapshot-based.** The parametric document is small structured data,
so undo stores the document state before each command instead of requiring a
hand-written inverse per command. Cost: a full recompute per undo, addressed
by incremental recompute in M2.

**Failures are states, not exceptions.** A feature that cannot be computed is
marked Failed with a message, keeps its last good shape flagged as stale, and
blocks its dependents. Stale shapes are displayed but never exported.

**The native format stores intent plus evidence.** `.fcad` holds the history
(what the user asked for) and a signature of each result (volume, area,
bounding box, topology counts). Opening rebuilds from the history and compares
with the signatures, which catches geometry drift after a kernel upgrade.
Imported bodies have no history, so their BREP is embedded.

**Export is verified by reimport.** STEP and IGES files are read back with
the kernel and compared with the model (volume, area, bounding box, solids,
declared unit). STL files are read back by an independent pure-Python reader
and checked for watertightness, orientation, and volume/size within the mesh
tolerance.

**Imports are diagnosed, then repaired only if needed.** Clean solids are
imported untouched. Anything else gets a repair pass (ShapeFix, sewing within
a tolerance, closed shells made into solids) whose result is kept only if it
is valid and no worse. The report is stored with the imported body.

**Incremental recompute.** Each feature is fingerprinted from its type,
parameters and its dependencies' fingerprints; results are cached per session
(LRU, 256 entries). An edit recomputes the edited feature and its dependents;
undo/redo mostly hits the cache. Names and ids are excluded because they do
not change geometry; failures are never cached.

**Autosave and recovery.** Each window holds a locked slot in the user data
folder (`recovery/`), written every 60 s while there are unsaved changes and
cleared after saving or a normal close. A slot whose lock can be taken at
start-up belongs to a dead process and is offered for recovery. The lock is
injected: QLockFile in the app, a stand-in in tests.

**Sketch topology.** Lines and arcs share end points by id; new geometry
drawn onto an existing end point reuses it, so dragging a corner moves every
piece attached to it. Arcs are centre/start/end, counter-clockwise; moves keep
the end on the circle. Profiles become `PolyLoop` (lines only), `PathLoop`
(lines and arcs, exact area including circular segments) or `CircleLoop`.

**Picks become rules.** A face or edge clicked in the viewport is turned by
the kernel into a geometric rule (plane normal + coordinate + bounding box, or
cylinder radius + box) that selects exactly that item; dropping the box gives
the "related faces" widening. Features store rules, not topology indices, so
they replay after upstream edits without a topological-naming system. If a
rule no longer matches, the feature fails visibly instead of picking the
wrong face.

**AI and scripting.** `forgecad.ai.catalog` exports every registered command
as a JSON-Schema tool definition; `tools/run_commands.py` executes JSON
command lists. Both use `Session.execute_dict`, so scripted and AI edits get
the same validation, logging and undo as the GUI. The `forgecad.ai` package
can be deleted without affecting anything else.

The Claude assistant (`ai/assistant.py`, `ai/client.py`, `ui/claude_panel.py`)
gives Claude three tools: describe the document, run one command, undo its
last command. Claude sees the command catalogue in its instructions and never
touches geometry; every change it asks for runs through `Session.execute_dict`
on the main thread (the network call runs in a QThread), so it is validated,
recorded in the tree and undoable. The client uses the standard library only
(no SDK dependency); the API key lives in `claude.json` in the user data folder
(mode 600) or `ANTHROPIC_API_KEY`. Tests replace the client with a script.

## Adding a feature type

1. Subclass `Feature` in `features/`, set `type_name`, implement
   `dependencies`, `set_params` (validating), `params_to_dict`, `compute`,
   and `param_specs` for the property editor. Decorate with `@register_feature`.
2. Add any kernel operation it needs to `GeometryKernel` and `OcctKernel`,
   with cross-checks, plus the stand-in in `tests/fakes.py`.
3. Add a `Command` that creates it.
4. Add tests at both levels. Add a menu action.

The engine, file format, undo, model tree and property editor need no changes.

## Native file format (schema 1)

```json
{
  "format": "forgecad-document", "schema_version": 1, "app_version": "0.2.0",
  "document": {
    "name": "plate", "units": "mm", "properties": {"author": "", "description": ""},
    "next_feature_id": 3,
    "features": [
      {"id": "f1", "type": "sketch", "name": "Sketch1", "suppressed": false,
       "params": {"plane": "XY", "sketch": {"points": [["p1", 0, 0]], "lines": [["l5", "p1", "p2"]], "arcs": [],
                  "circles": [["c9", "p10", 5.0]], "constraints": [], "next_id": 11}}},
      {"id": "f2", "type": "extrude", "name": "Extrude1", "suppressed": false,
       "params": {"sketch": "f1", "distance": 10.0, "reversed": false, "symmetric": false}}
    ]
  },
  "verification": {"f2": {"volume": 11214.6, "area": 3957.08, "bbox": [0,0,0,40,30,10],
                          "solids": 1, "faces": 7, "edges": 15, "vertices": 10}}
}
```
