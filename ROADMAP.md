# Roadmap

Each milestone ends with a usable application, passing tests, and updated
README / CHANGELOG. Effort labels are relative: **S** days, **M** one to
three weeks, **L** a month or more of focused work, **XL** several months and
never fully finished.

## M1 - Foundation (this release)
Launch, viewport, document, sketch with rectangle and circle, extrude, native
save/open, verified STEP export, STEP import. Exit criterion still open:
the OCCT and GUI tests must pass on a real Windows machine.

## M2 - A workable modeler shell
- Run and fix M1 on Windows and Linux Mint; add CI on both (S)
- Viewport selection of faces, edges, vertices with hover highlight (M)
- Line, arc and polygon sketch tools; move/edit existing sketch geometry (M)
- Show and edit the sketch in place in the 3D view (M)
- Multiple documents (tabs), model properties and units dialog, inch entry (M)
- Autosave and crash recovery files (S)
- Feature rename and reorder; rollback bar (S)
- STL export, batch STEP export, IGES import/export (S each; OCCT provides them)
- Incremental recompute: only features downstream of a change (S)

## M3 - Sketch constraints
- Solver: horizontal, vertical, coincident, parallel, perpendicular, tangent,
  equal length/radius, distance, radius, angle (L)
- Degrees-of-freedom analysis from the Jacobian rank; under-, fully- and
  over-constrained status per sketch and per entity (M)
- Dragging under constraints, dimension editing, conflict reporting (M)
- Decision needed first: write the solver (Newton / Levenberg-Marquardt on
  NumPy) or bind FreeCAD's planegcs (LGPL, C++). SolveSpace's solver is GPL
  and would force the whole application to be GPL, so it is excluded.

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

## M6 - Interchange and production use
- STEP with names, colours and units through XDE (AP242) (M)
- Legacy Solid Edge parts (M): `.par` is a proprietary format that OCCT
  cannot read. The route is batch conversion to STEP by Solid Edge itself
  (while a licence is still available) or a third-party translator, then
  batch STEP import here. Feature history does not survive; geometry does.
- Import healing and diagnostics (ShapeFix, tolerance reports) (M)
- Installer for Windows, AppImage for Linux, licence bundle (M)

## M7 - Automation
- AI assistant module (separate, can be disabled) that emits commands through
  `Session.execute_dict`; it never touches geometry directly (M)
- Scripting console on the same API (S)

## Later, as separate modules
Assemblies, 2D drawings, sheet metal, surfacing, CAM.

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
7. **Licensing.** OCCT and PySide6 are LGPL: usable commercially, with
   obligations when distributing. Keep GPL code (PyQt, SolveSpace, FreeCAD
   source) out.
8. **Scope.** Parity with a commercial CAD system is not a realistic goal.
   A dependable prismatic-part modeler with STEP exchange is.
