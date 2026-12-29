# Roadmap

Each milestone ends with a usable application, passing tests, and updated
README / CHANGELOG. Effort labels are relative: **S** days, **M** one to
three weeks, **L** a month or more of focused work, **XL** several months and
never fully finished.

## M1 - Foundation (0.1.0)
Launch, viewport, document, sketch with rectangle and circle, extrude, native
save/open, verified STEP export, STEP import. Exit criterion still open:
the OCCT and GUI tests must pass on a real Windows machine.

## M2 - A workable modeler shell
Done in 0.2.0 (kernel-independent parts tested; OCCT/UI parts await Windows):
- [x] Line, arc and polygon sketch tools; move/edit existing sketch geometry
- [x] Autosave and crash recovery files
- [x] STL export, batch export, IGES import/export
- [x] STEP/IGES import diagnosis and repair (brought forward from M6)
- [x] Incremental recompute

Remaining:
- Run and fix everything on Windows and Linux Mint; add CI on both (S) - **next**
- Viewport selection of faces, edges, vertices with hover highlight (M)
- Show and edit the sketch in place in the 3D view (M)
- Multiple documents (tabs), model properties and units dialog, inch entry (M)
- Feature rename and reorder; rollback bar (S)
- Three-point and tangent arcs, trim/extend (S)

## M3 - Sketch constraints (core done in 0.3.0)
Done: solver, DOF analysis, conflict/redundancy rejection, constraint UI.
Remaining: symmetric and midpoint constraints, dimension placement/dragging
on the sketch, auto-constraints while drawing beyond H/V (Solid Edge
IntelliSketch-style), planegcs as an alternative solver if needed.

### Original plan
- Solver: horizontal, vertical, coincident, parallel, perpendicular, tangent,
  equal length/radius, distance, radius, angle (L)
- Degrees-of-freedom analysis from the Jacobian rank; under-, fully- and
  over-constrained status per sketch and per entity (M)
- Dragging under constraints, dimension editing, conflict reporting (M)
- Decision needed first: write the solver (Newton / Levenberg-Marquardt on
  NumPy) or bind FreeCAD's planegcs (LGPL, C++). SolveSpace's solver is GPL
  and would force the whole application to be GPL, so it is excluded.

## Status after 0.4.0
Done since 0.3.0: viewport picking -> selection actions, sketch on face
(X/Y/Z-facing), push/pull, remove faces, shell, draft, loft, sweep,
extrude two-sided/through-all, slot, corner fillet, midpoint/symmetric,
measure, materials, STL and native import, named STEP, AI command catalogue.
Next, in order:
1. Verify the viewport and picking on Windows; fix whatever the screen shows.
2. Live drag handles for push/pull and fillets (type a value mid-drag).
3. Move/rotate faces with neighbours following; live rules (coplanar,
   concentric, symmetric) building on face rules.
4. Sketch in place in 3D; sketch on sloped faces; projected edges.
5. Units UI (inch), multiple documents, STEP colours.
6. AI assistant module using forgecad.ai.catalog (optional, can be disabled).

## M4/M5 status after 0.3.0
Done: pocket/cut, Booleans, revolve, revolved cut, hole (metric), fillet and
chamfer by edge rule, linear/circular pattern, mirror, offset sketch planes.
Next: viewport picking -> sketch on face, fillet picked edges; then stable
face/edge references (topological naming).

## M4 - Solid features I
- Sketch on a planar model face (M)
- Stable references to faces and edges across recomputes - the "topological
  naming" layer every later feature depends on (L, see Risks)
- Pocket, Boolean union / subtraction / intersection between bodies (M)
- Revolve and revolved cut (S)
- Hole feature with standard sizes, counterbore, countersink (M)

## M5 - Solid features II
- Fillet and chamfer on selected edges, with failure diagnosis (M)
- Linear pattern, circular pattern, mirror (M)
- Section view with a clip plane (S)

## M5b - Direct editing (synchronous-style)
Edit any solid, native or imported, by working on its faces. Each edit is
recorded as a feature in the history, so it stays undoable and mixes with
sketch-based features (like Solid Edge's synchronous + ordered modes).
1. Push/pull and offset of planar faces; change a hole's diameter (M)
2. Delete faces / remove features such as holes, fillets, bosses,
   using OCCT's `BRepAlgoAPI_Defeaturing` (S)
3. Move or rotate a face with neighbouring faces following (L; OCCT has no
   ready-made operator, needs surface replacement and re-intersection)
4. Live rules - keep concentric, coplanar, symmetric, tangent - and 3D
   driving dimensions on faces (XL; needs relationship recognition and a 3D
   constraint solver; there is no open-source equivalent of Siemens' one)
Depends on viewport selection (M2) and stable face references (M4).

Status after 0.9.0: items 1-3 are done (push/pull up to faces, curved
push/pull, stretch with neighbours following, edit holes, pockets and slots,
resize fillets and chamfers, remove features), mostly ported from Pliable.
Item 4 is well under way: live rules for coplanar faces, equal holes,
concentric faces and symmetric faces; driving dimensions for face
distances, radii and angles that stay editable in the tree; and edits that
find their face again when an earlier change moves it. Next: a tangent
rule, several locked dimensions solved together (needs a small 3D solver),
and angles about slanted hinge lines.

Since 0.9.0: reference planes (offset, angle through an edge, tangent to a
cylinder, midway, three points) that sketches and cuts follow; kept
relationships between faces (keep coplanar, coaxial, offset) stored in the
tree and re-applied on every recompute.
Mesh imports (STL) get holes, counterbores, countersinks, bosses and rounds
rebuilt as real geometry, as are domes, spherical pockets, ball-nosed holes
and ring grooves; rounds along circular edges are next there (one revolved
profile for a boss or hole with its rounds).

## M6 - Interchange and production use
- STEP with names, colours and units through XDE (AP242) (M)
- Legacy Solid Edge parts (M): `.par` is a proprietary format that OCCT
  cannot read. Routes, best first: (1) batch-export STEP from Solid Edge
  while a licence is still available; (2) cadmpeg (Apache-2.0, open source)
  reads Solid Edge files and converts to STEP - early support, test it on
  real parts, call it as a separate tool, then import + heal here;
  (3) a commercial translator. Feature history does not survive; geometry does.
- Installer for Windows, AppImage for Linux, licence bundle (M)

## M7 - Automation
- AI assistant module (separate, can be disabled) that emits commands through
  `Session.execute_dict`; it never touches geometry directly (M)
- Scripting console on the same API (S)

## Worth taking from FreeCAD (LGPL-2.1+)
Study first, adapt where it saves real time; record anything copied in
docs/THIRD_PARTY.md.
- planegcs, the sketch solver: replace or back up ForgeCAD's own solver if it
  struggles with large or awkward sketches (C++, needs a Python binding;
  available from PyPI as `planegcs`, LGPL-2.1).
- Topological naming (FreeCAD 1.0): how faces/edges keep stable names
  through edits - the design input for M4's stable references.
- Hole standards and thread tables (PartDesign Hole): metric/inch drill,
  tap, clearance, counterbore and countersink sizes for the Hole feature.
- TechDraw: reference for GD&T and more drawing annotation types.

## Later, as separate modules
Assemblies, 2D drawings, sheet metal, surfacing, CAM.

Status after 0.11.0:
- Drawings: a drafting workspace (.fcdrw files) with all views at once,
  snapped dimensions, hole callouts read from the 3D part (bolt circles
  named), notes, balloons, section, offset-section, broken-out section, detail
  and auxiliary views, angle and ordinate dimensions, GD&T frames, datums,
  surface finish, centre lines, parts lists for assemblies, PDF and DXF. Next:
  revolved sections, auxiliary views turned to their edge, a sheet template
  editor.
- Assemblies: parts placed by mate, align, axial, insert, connect, parallel,
  angle, tangent, center, lock and ground; interference; STEP export;
  drawings with parts lists; an assembly panel (show/hide, isolate, Edit Part
  and back); exploded views; motion studies driving one mate with collision
  ranges; a signed turn mate and gear, rack, screw and cam couplings that
  follow the driven mate; mate limits (stops) that solving and motion
  studies report. Next: path couplings, editing a part in place
  without leaving the assembly, explode lines in drawings.
- Modeling: fill patterns, patterns cut from a body and editable; hole
  patterns found in any solid and respaced as one; drag handles on flat
  faces, holes and fillets, with typed values. Next: a tangent live rule,
  several locked dimensions solved together.
- Program: your own keyboard shortcuts; Claude built in (edits and simple
  parts through commands). Next: check both on a real screen and the real API.
- Interchange: export sets (several formats at once, verified, backed up);
  spline-only IGES/STEP rebuilt as true geometry on import; STEP parts
  imported as separate named, coloured bodies. Next: the remaining spline
  faces (blends, some hole walls) and rounds on circular edges in STL.
- CAM: kerf compensation (0.7.0), sheet-metal flat patterns (0.6.0), 3-axis
  raster finishing (0.7.0); 3D roughing in step-downs with ramp or helix
  entry and rest machining after a larger cutter. Next: waterline (contour)
  passes, router mode with tool-radius offset for 2D profiles.

## Quick versus substantial
| Quick (OCCT does the work) | Substantial (design work, not API calls) |
|---|---|
| Revolve, pocket, Booleans on simple bodies | Constraint solver and DOF diagnosis |
| STL / IGES / batch export | Stable face and edge references across edits |
| Standard views, section plane, perspective | Fillets that survive upstream changes |
| Patterns and mirror of whole bodies | In-place 3D sketching with good snapping |
| Autosave, multi-document | Assemblies, drawings |

## Risks, in order of seriousness
1. **Topological naming.** A fillet stores "this edge"; after an upstream
   edit OCCT returns different edge objects. Every history-based CAD system
   must solve this and FreeCAD needed years to. Plan: record how each face
   and edge was generated (OCCT's `Generated` / `Modified` history from every
   builder) from M4 onward, and accept that some edits will break references
   and must be reported, not hidden.
2. **Constraint solver.** Getting a solver that converges is weeks; getting
   one that behaves predictably while dragging and explains conflicts is months.
3. **OCCT robustness.** Fillets and Booleans fail on tangent, sliver and
   near-coincident geometry. Mitigation is already in place: every result is
   validated and cross-checked, and failures keep the last valid model.
4. **Viewer embedding.** OCCT rendering into a PySide6 native window is
   unproven in this code base until M1 is run on Windows; Wayland needs XWayland.
   Fallback if it proves unstable: tessellate and render through Qt's own OpenGL.
5. **Python speed.** Fine for parts with tens of features. Long histories
   need incremental recompute (M2) and possibly C++ for hot paths.
6. **Binding and kernel drift.** OCP tracks OCCT releases and renames occur.
   Pin versions; the save-time signatures detect geometry changes on upgrade.
7. **Licensing.** ForgeCAD is AGPL-3.0-or-later (see docs/THIRD_PARTY.md).
   LGPL, GPL-3 and AGPL-3 projects (FreeCAD, SolveSpace, Pliable, KodaCAD)
   can be drawn on with attribution; GPL-2.0-only code cannot.
8. **Scope.** Parity with a commercial CAD system is not a realistic goal.
   A dependable prismatic-part modeler with STEP exchange is.
