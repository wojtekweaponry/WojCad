# Direct-modeling behaviour reference

> Note (2026-12-27): ForgeCAD is now AGPL-3.0-or-later, so Pliable's code
> (AGPL-3.0) may be used directly under the rules in docs/THIRD_PARTY.md. The
> clean-room restriction below applied while ForgeCAD was closed-source and
> no longer does; this document stays as a behaviour reference.

Behaviour-only description of an existing open-source direct modeler, produced
for ForgeCAD as a clean-room design input (2026-11-29). It contains no code or
implementation details from that project and must stay that way: ForgeCAD's
implementation is written independently from this description. Do not add
code, identifiers or text copied from the source project.

---

Selection

What the user does: Click a face, edge, vertex, body or global axis. Shift or Ctrl adds or removes items in the 3D view. Drag a left-to-right rectangle to select everything it encloses; drag right to left to select everything it touches. A selection filter can limit box selection to all items, faces, edges or vertices. Double-click an edge to select the tangent-connected chain. Selecting a body in the view selects its row in the body list. Repeated clicks or Alt-click cycle through overlapping faces.
Inputs and defaults: Default box mode selects faces, edges and vertices together. Default pick ranges are 5 pixels for edges and 8 pixels for points.
Result: The picked item remains highlighted. An edge is highlighted along its full visible length; vertices and faces receive matching hover and selected colors. The context controls offer only tools suitable for the selection. Selecting a body makes body tools available.
Edge cases: Hidden or locked bodies can still provide visible reference geometry. A sketch region that lies over a model face takes priority for the click. Construction geometry is secondary to regular sketch geometry.
When it fails: A selection that does not match a chosen tool is not applied. The status area explains which kind of selection the tool needs.
Notes: Hover feedback is immediate and constant across the view. Alt, repeated clicks and see-through make obscured geometry reachable.
Related-face rules

What the user does: Select a face, then enable or disable relationship chips shown near the selection. Available rules include matching coplanar faces, faces with the same radius or diameter, coaxial faces, and similar-face choices. All and None reset the set; parallel and symmetric presets are offered where relevant.
Inputs and defaults: Coplanar, equal radius and coaxial-style matching are off by default. Resizing a hole can also target holes with the same size.
Result: Matching faces become highlighted or otherwise visibly grouped. A push/pull or hole operation can apply to the whole related set.
Edge cases: Flat, cylindrical and conical faces may match only under the rule appropriate to their shape. The exact face set can remain separate when only a single face is selected.
When it fails: If a related face cannot accept the requested change, that face is skipped and the status area reports the remaining result.
Notes: Chips are intentionally lightweight: they let the user broaden an edit without first reopening a separate selection dialog.
Push/pull a face

What the user does: Press and drag a face along or against its normal. The normal arrow adds material; the opposite arrow subtracts. Release to commit. While dragging, press number keys or start typing to enter an exact distance, then press Enter to accept or Escape to cancel. Pressing Tab moves to the next field. A panel can also open a Push/Pull form with Add, Subtract or New body modes and an extent choice.
Inputs and defaults: Distance is in millimeters. Display precision is 1 to 8 decimal places, default 3. Push/Pull defaults to the face normal and Auto mode. Extents include a typed distance, through all, up to a selected face or up to the last surface encountered. Holding Shift makes a drag symmetric.
Result: Planar faces move while neighboring faces follow. Curved faces stretch or close around the requested position. A sketch region or body face can be pulled to a selected flat or curved target, at which point it ends flush. In Auto mode, dragging toward the normal joins material and dragging away cuts material.
Edge cases: Holes and nearby fillets remain visible during preview. If a face has holes or is bounded by rounded edges, the preview may differ from the default shape until the edit is committed. Multiple selected faces, parallel faces and sketch regions can be moved together. Curved target faces are supported only when the target lies ahead of the profile.
When it fails: The preview turns red and keeps the last successful shape. Release commits that successful size rather than an invalid attempt. A failed value or direction is reported in the status area.
Notes: The red subtract arrow is grabable and Flip switches the add and subtract roles. Navigation remains available during a drag.
Move / rotate faces or features

What the user does: Select faces or choose Move/Rotate/Scale. Drag a move arrow to translate, an arc to rotate or a scale control to resize. Pick a base point or destination point to change the pivot or anchor. A form offers Original or Copy.
Inputs and defaults: A body defaults to its center as the pivot. Move and rotate inputs are distances and angles; the distance unit is millimeters. The original is used unless Copy is chosen.
Result: The selected body or face moves or turns around the chosen pivot. Scale controls resize the selected body. Double and neutral scale controls allow matched or uniform resizing.
Edge cases: Rotating or moving an edge uses arrows square to the edge and an arc at the edge midpoint. Base-point picking hides in-view gizmos temporarily so they do not obstruct the pick. Locked or hidden bodies are left unchanged.
When it fails: An invalid destination or scale leaves the model unchanged. The status area explains whether a point or valid target is still needed.
Notes: Pressing Alt while the gizmo is visible switches to applying a copy. The gizmo stays on the chosen pivot throughout the edit.
Fillet and chamfer by dragging an edge

What the user does: Press and drag an edge. Drag outward to round it and inward to bevel it. Select several edges or double-click an edge to add a tangent chain. A form offers constant, variable, per-edge, two-distance, distance-and-angle and face-edge modes.
Inputs and defaults: Size is in millimeters, defaulting to a modest positive distance. Chamfer can use one distance or two distances. Face-edge and variable modes expose per-edge or anchor controls.
Result: An edge preview becomes a rounded face or a flat bevel. Multiple selected edges receive the chosen mode consistently. Variable edges can have individual distances.
Edge cases: Tangent double-click chains stop at the first break in tangency. Very small sizes remain sharp. A large edge radius can collide with nearby geometry or consume the whole adjacent feature.
When it fails: A failed preview keeps the last good size and turns red. Release applies the last good size. If no legal result can be produced, Pliable reports the conflict and leaves the model unchanged.
Notes: The tool has a dedicated form and live drag handles. Two-distance mode makes both distances visible and editable separately.
Delete / remove faces or features

What the user does: Select a face, edge or feature and press Delete or choose the Remove action from the relevant editor. Hole walls and their center dots, boss sides and cut walls can identify the parent feature.
Inputs and defaults: No numeric input is required for a basic removal. Hole removal removes the complete hole, including counterbore or countersink steps. Boss removal removes the full raised feature. Cut removal can restore a wall or floor.
Result: The selected hole, boss or feature gap is filled or smoothly reopened where the surrounding surfaces permit.
Edge cases: Touching features or a feature that would leave an open surface may not be removable as a single edit. A wall selected from a split hole represents the whole hole.
When it fails: Pliable keeps the previous model, reports that the face could not be removed, and suggests a different selection or smaller feature.
Notes: Remove is particularly useful on imported models where the original feature history is unavailable.
Hole tools

What the user does: Select a flat or curved face or place a hole by point or face. Use the Hole Editor to choose a plain hole, counterbore, countersink or threaded hole. A hole wall, shoulder, center dot or threaded detail can later reopen it for editing.
Inputs and defaults: Bore diameter and depth are in millimeters. Through is a depth option, as are blind depths and wall-following depths. Counterbores and countersinks have separate major diameters and depths. Thread holes offer standard thread sizes. Metric clearance and tap-drill sizes include M2 through M20; counterbore sizes for cap screws are offered by preset.
Result: A preview cuts the selected hole shape into the face and adjoining bodies. Counterbores and countersinks retain their separate steps. Threaded holes add the full thread treatment to the bore.
Edge cases: Selecting a wall split across several face pieces edits one hole. Related-size holes can be resized together. A hole at a blind bottom stops when the requested bottom is reached. A through hole treats both openings consistently.
When it fails: Invalid diameter, depth or overlap shows a red or orange status and leaves the model at the last good preview. A thread that does not fit or is not supported on the selected wall is not committed.
Notes: Preset lists fill several fields at once, reducing form entry. The editor exposes shoulder and depth grips directly on the model.
Offset / shell / thicken

What the user does: Choose an offset or shell tool, select faces or a closed body and enter a thickness or distance. Press and drag a visible offset grip where offered.
Inputs and defaults: Distance and thickness are in millimeters. A positive or negative direction can be selected by direction controls. Default values and exact ranges are not explicitly standardized in the current interface.
Result: The selected faces move parallel to their original locations, or a body becomes thinner or thicker where the tool supports it.
Edge cases: Overlapping offset bands merge visually into one inset outline. Curved faces follow their surface.
When it fails: Conflicting offsets or an invalid shell leave the model unchanged and show the reason in the status area.
Notes: Tools with a form update the model live, so the user can judge the result before applying.
(omitted: implementation-specific)
Patterns and mirror

What the user does: Select a face, edge, hole, boss or kept sketch, then choose linear, circular, concentric or path array, or mirror. Drag a corner grip or angle grip where provided. Enter counts, spacing or angle in the form.
Inputs and defaults: Counts are whole numbers. Linear spacing is in millimeters. Circular spacing is in degrees. Mirror uses a plane or sketch axis as the mirror line.
Result: Copies appear around the selected direction or axis. Matching adjacent faces are kept as one continuous surface where the copies meet.
Edge cases: Hidden and locked bodies are excluded from automatic merges. Arrays can copy holes and bosses by selecting their round walls. A path can use a kept sketch or selected edge.
When it fails: Copies that overlap or conflict with locked geometry are rejected or skipped. Pliable reports skipped hidden bodies and leaves the original model intact.
Notes: There is no separate hole or boss pattern. The general array tools handle those features.
Sketching

What the user does: Start a sketch on a selected face, datum plane or standard plane, or square it to the camera. Draw lines, rectangles, circles, arcs, ellipses, regular polygons, slots and other available curves. Select points, curves or dimensions to add constraints. Finish to keep the sketch, or discard it.
Inputs and defaults: Numeric values are in millimeters unless the interface uses a dimensionless angle. The circle size is diameter by default; arcs use radius by default. Standard planes are XY, XZ and YZ. Automatic constraints and snapping are on by default but can be changed in sketch settings. Rectangle, slot and polygon tools accept width and height or radius as typed values while drawing.
Result: The sketch view turns square to the plane and shows an orthographic grid. Closed areas become profile faces only after the sketch is kept. Under-constrained geometry is visually distinct; fully constrained geometry uses the fully-constrained color. Dimensions and constraints remain visible and editable.
Edge cases: A dimension that conflicts with an existing constraint becomes a reference dimension or is rejected. Construction geometry stays behind regular curves and can be projected from model edges. Constraints can be applied to several similar items at once. Horizontal and vertical work on lines or points.
When it fails: Impossible edits are shown in red and are not applied. Redundant constraints receive an explicit warning or become reference dimensions. The sketch card can highlight every curve or point that still has degrees of freedom.
Notes: Closed regions can be extruded, revolved, swept or lofted. Extrude supports join, cut or separate-body behavior and one, two or through directions. The sketch stays reversible through sketch undo steps.
Bodies

What the user does: Select bodies from the persistent body list or directly in the view. Rename, duplicate or delete bodies. Hide or isolate them with the eye controls. Lock a body to protect it. Assign a material from the body menu. Select a body to combine with another using union, cut or intersect.
Inputs and defaults: Primitives and sketch extrusions are separate bodies unless their result intersects and join rules merge them. Union of touching solids joins normally; union of disjoint solids creates one compound row. Material defaults to the app's default material, with PLA as the default material setting.
Result: Each body remains visible as a separate item in the body list. A duplicate appears exactly over the original as a separate body. Mass and volume use the assigned or default material. Locked bodies remain visible and selectable as references but cannot be changed.
Edge cases: Hidden bodies are skipped by automatic merges and cuts. Union, cut and intersect keep tool bodies only if the keep-tools option is enabled; it is off by default. Disjoint solids stay selectable as one compound.
When it fails: The requested combination is not applied if the bodies do not allow a valid result. Pliable names hidden or locked bodies that were skipped. Open surface bodies can be shown but cannot receive solid-creating operations.
Notes: This is a static assembly workspace only. No motion, stress or drawing behavior is included.
Measurement and model info

What the user does: Select faces, edges, vertices or bodies, or press M in measure mode. Double-click a measurable edge or face to begin or finish the measurement. Open the Selection Information section to show or hide details.
Inputs and defaults: Display precision is 1 to 8 decimal places, default 3. Measurements use millimeters, square millimeters and cubic millimeters as appropriate. Mass is shown in grams when a material density is available.
Result: Pliable reports the selected item names, face or edge dimensions, body volume and body mass. Surface bodies report area only. The size of the model and validity counts are available from model information.
Edge cases: Open surfaces show area but no volume or mass. Dimensions can be shown in comma decimal notation when the setting is enabled.
When it fails: Missing density falls back to the default material density. Unsupported or invalid geometry is reported as such in model information.
Notes: Measurements stay readable in both light and dark geometry through contrasting outlines.
Import / export

What the user does: Open or import a file, combine it with the current model or export the model. Export STEP for interchange or export mesh formats for printing. Save the project separately when project saving is available.
Inputs and defaults: STEP, compressed STEP, IGES, boundary-representation files and several 3D formats are recognized from the file name. STEP is the primary solid interchange format. Mesh export has format-specific options for unit, scale and quality.
Result: Imported solids become visible bodies. STEP export produces a separate solid model. A mesh export produces a printable faceted model. Opening a different model replaces or combines according to the chosen command.
Edge cases: Open surfaces in a STEP file remain surface bodies when they cannot be closed. Unsupported mesh or curve elements in mixed files are reported rather than silently made solid. Large or complex files can take longer to open and edit.
When it fails: Pliable warns which imported objects could not become solids and continues with the rest. A failed export leaves the model in place and reports which file or format could not be written.
Notes: Exporting is not the same as saving a project.
Undo / "edit last"

What the user does: Press the undo or redo control or use the standard undo and redo keys. After an operation, choose Edit last or apply Undo once to reopen its form and make a replacement edit.
Inputs and defaults: Undo history retains up to 50 model steps. Sketch edits use their own undo history.
Result: The model returns to the state before the newest operation. Redo restores it. Edit last restores the previous tool and parameters in its form so they can be changed.
Edge cases: An edit that changes a sketch is reversed as one sketch step. A direct pull plus its selection can be one undo step.
When it fails: If the requested edit is invalid, Pliable keeps the current model and reopens the form with the previous valid values.
Notes: Pliable has no feature tree. Edit last and direct re-opening of a tool replace that workflow.
View and navigation

What the user does: Wheel to zoom toward the pointer, right-drag to orbit and middle-drag to pan. Use the view cube or standard-view keys for iso, front, top, right, rear, bottom and left. Align the view to a selected face or toggle perspective and orthographic views.
Inputs and defaults: The default navigation is right-orbit and middle-pan. ISO is key 0; front, top, right, rear, bottom and left are 1 through 6. Shift plus the view keys is used for less frequent actions.
Result: The view rotates, pans or zooms while preserving the selected model and tool state. Align-to-face makes the selected face square to the screen. Perspective toggle changes viewing projection.
Edge cases: Navigation is available during a drag and over a sketch dimension or line. Zooming in a sketch keeps only the active sketch geometry in focus.
When it fails: No model change occurs from navigation alone. If zoom or fit cannot include an object, Pliable shows the nearest available view.
Notes: Navigation mappings are discoverable through the cube and the interface rather than required for operation.
Discoverability

What the user does: Choose a tool from the context strip or open the full tools drawer. Press slash or click command search and type the tool name. Open any form to see live preview.
Inputs and defaults: Search matches tool names regardless of the current selection, but mismatched tools appear disabled. The context strip adapts to the selected face, edge, vertex or body.
Result: Matching tools light only when their parameters are open. Selecting a grayed tool shows why the current selection is not enough. Live handles and forms change the model before Apply.
Edge cases: A tool chosen before making a selection can wait for the correct item. Clicking empty view space while a form is open applies the form, while clicking geometry changes the selection first.
When it fails: A mismatched tool does not preview or change the model and shows the required selection in the status line.
Notes: Every operation has a visible label and icon, and the app minimizes the need to memorize shortcuts.
Errors and recovery

What the user does: Read the top status line after an attempted action. Click the message to dismiss it. Open diagnostics or copy diagnostic information when reporting a defect. Continue with Undo after a bad edit.
Inputs and defaults: Errors remain until dismissed or replaced. Warnings remain visible separately. A crash backup is saved shortly after the latest change, with short idle and refresh intervals to avoid losing recent work. Undo history is capped at 50 steps.
Result: A preview failure leaves the last successful size visible. A committed failure leaves the model in its pre-tool state. On reopening after a crash, Pliable offers to restore the latest backup.
Edge cases: Unsaved work includes an open sketch or model changes since the last project save. Leaving with undo history or an open sketch asks before discarding. Exporting does not count as saving a project.
When it fails: Pliable identifies the failed tool and, where possible, describes the conflicting face or unsupported feature. Crash recovery restores the backup rather than silently recreating lost edits.
Notes: Autosave protects against crashes but not against a mistaken but valid edit. Save the project or export STEP for portable work.
Five interactions that make Pliable feel good to use

    Direct presses on faces and edges begin the matching edit immediately, combining selection and drag in one motion.
    Live previews show the tentative shape, while a failed preview retains the last good state and a typed value commits only on Enter.
    Every tool has visible context controls, labels and handles, and the same tool can be reached through selection, the drawer or command search.
    Relationship chips broaden an edit across matching faces with little setup.
    Edit last and undo avoid the need to manage a feature tree while keeping recovery immediate.

Known limitations or rough edges

    The app is alpha software: project files may not open in later releases, and crashes or bad edits can lose work.
    Large STEP files and assemblies are slow or untested; imported files over roughly 10 MB are best treated cautiously.
    Units other than millimeters are not fully supported.
    Open surface bodies remain available for viewing and measurement but cannot receive solid operations.
    The 3D view is faceted rather than a perfect curved rendering, and faceting becomes coarser during drags.
    Undo is limited to 50 model steps, and the interface is dark-theme-only with limited support for small or high-density windows.
    Windows is the most tested platform; macOS and Linux builds have platform-specific security or web-runtime warnings.
