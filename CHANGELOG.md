# Changelog

Entries list only what is implemented and how it was tested.

Since 0.3.0 every commit runs the full suite on GitHub Actions on Windows and
Linux with the real OCCT kernel and Qt (offscreen), plus the end-to-end
Milestone 1 check. Not covered by CI: the interactive 3D viewport on a real
screen (rendering, mouse navigation), which must be checked by hand.

## Unreleased

### Added
- Assemblies: mate limits (Assembly > Mate Limits): a lowest and highest
  value for a mate's distance or angle, a stop. Solving reports a mate past
  its limit, and a motion study shows how far the driven mate can go before
  any mate, a coupled follower included, reaches one. Shown in the assembly
  panel and saved in the .fcasm. Tested (real kernel): with a stop on the
  rack-driven car a wheel's study is clear from 0 to 225 degrees and names
  the limit at 240; set and cleared from the window.
- Example files: `python -m forgecad.tools.make_examples examples` (the setup
  scripts run it) writes a plate with its drawing (a broken-out section in
  the front view), a geared assembly ready for a motion study, and a
  pocketed part with roughing and rest-roughing G-code. README, "Verifying",
  says what to try with each. Tested: the files are written, load again and
  hold what they should. The two setup-script lines are written, not run
  (no Windows or desktop Linux here).
- 3D roughing enters the stock by a ramp or a helix instead of plunging
  (File > Export 3D Roughing G-code asks which). Ramp: each cut goes down the
  step-down along its own line, to and fro, at 3 degrees (`ramp_angle`).
  Helix: where the tool can go all round at the cut's level, a helix beside
  the cut's start (0.75 x the cutter across), else the ramp. Straight plunges
  remain a choice, and are used and counted where a cut is too short to ramp.
  Runs a stepover apart at one level are now joined by cutting across where
  the tool can go, so there are far fewer entries. The tool comes down fast
  to 1 mm above the stock, then at the plunge feed to the level, then the
  cutting feed; the time estimate counts both.
- Rest roughing: the same export asks for the larger cutter that roughed
  first (and its step-down); the pass then cuts only where that cutter left
  stock this one can take (pocket corners, slots it could not enter, the
  steps it left on floors), worked out from the earlier pass's own levels and
  footprint. The finishing allowance on walls is not counted as stock left.
  Tested (real kernel): for plunge, ramp and helix every move is re-checked
  against the part grown by the allowance, ramps and helices never exceed
  the angle and start at the stock left by the level above, and the stock
  under each entry is at most a step-down; a 3 mm cutter after an 8 mm one in
  a pocket with a 5 mm slot goes down the slot and round the corners and
  takes the last layer of floor, with under half the moves of a full pass.
  Not run on a machine.
- STL import (and Model > Rebuild Holes and Rounds from Mesh): spheres and
  rings are rebuilt as true geometry. A dome or spherical pocket (part of a
  sphere ending on one flat circle), a whole ball, a hole drilled with a
  ball-nosed cutter (cylinder and half sphere, rebuilt as one) and a ring
  groove or bead (a torus all the way round its axis) lose their facets for
  one true face each. Fits are tight (0.001 mm at the default tolerance), so
  a small piece of some other smooth surface is not taken for a sphere.
  Recognised but left as facets, and named in the import report: a round
  along the circular edge of a boss or hole, together with that boss or hole
  (OCCT cannot put the true cylinder in beside the faceted round, nor the
  reverse; before this change such a boss or hole was passed over silently).
  Mesh analysis also no longer scans every bend for every facet, which took
  most of its time on fine meshes.
  Tested (real kernel): a dome, a spherical pocket, a ball-nosed hole and a
  ring groove from coarse STL come back with the face count and the volume of
  the CAD original (to 0.0001 mm³); a boss with a rounded top edge is left
  untouched and reported. Whole balls and ring beads are written, not tested.
- Assemblies: couplings between mates (Assembly > Couple Two Mates; Assembly
  tab > Motion). A gear pair ties one angle to another by tooth counts
  (20:40; add + when both turn the same way) or a ratio; a rack and pinion or
  a screw ties an angle to a distance by pitch diameter or lead; a cam ties
  any two mate values by a table (0:0, 90:5, 180:10, 270:5, 360:0),
  interpolated, repeating each turn when it spans 360 degrees. Followers are
  set from their driver before every solve, chains follow through, and a
  motion study of the driver carries them along and reports where each went.
  Couplings are saved in the .fcasm, listed in the assembly panel, and go
  when a mate they use is removed. They tie the values only: tooth counts and
  cam shapes are typed, not read from the parts.
- Assemblies: Turn mate (Assembly > Turn): a face or edge of one part is a
  face or edge of the other turned by a signed angle about an axis of that
  other part, for any number of turns either way. Unlike Angle (0 to 180
  degrees, no sense) it can be driven right round, which gears, cranks and
  wheels need.
  Tested (real kernel): two wheels geared 40:20 and a car on a rack, solved
  at 30 to 450 and -45 degrees with each part's heading and position checked;
  motion studies over one and two turns with rack and cam followers; saved
  and reopened; made, played and removed from the window. Not yet checked by
  hand on a real screen.
- Drawings: broken-out sections (Drawing tab > Broken-out; Drawing > Remove
  Broken-out Sections). Click the corners of an area on a front, top or side
  view and double-click the last; then click the depth in another view of
  the part (a hole centre there cuts through the hole's middle) or click
  empty paper and type how far in from the nearest surface. Inside the
  outline the part is cut away to that depth in the same view and the cut
  face is hatched; what lies behind shows, and its edges snap for dimensions.
  A view takes several, each at its own depth; details of the view show them;
  PDF and DXF carry the hatching. New kernel operation `breakout_view`: the
  cut is checked (kept + removed volume equals the part) and refused when it
  removes nothing or the depth is in front of or behind the part. If the part
  later changes so a break-out no longer cuts, the view is drawn whole.
  Tested (real kernel): a break-out round an M6 clearance hole in a plate, to
  the hole's centre picked in the top view, hatches (22 - 8 - 6.6) x 10 mm in
  two faces and the hole's walls dimension at 6.60; a second by typed depth;
  DXF read back with four hatch paths; saved and reopened; by clicks in the
  window. Not checked by hand on a real screen yet. The break outline is
  drawn as the straight lines clicked, not as a freehand break line.
- 3D roughing G-code (File > Export 3D Roughing G-code; Export tab): step-down
  levels clear a block of stock (the part's box plus a margin) down to the
  part, leaving an even allowance for the finishing pass, with flat (or ball)
  end mills. Each cut plunges at its level and lifts clear; every cutting
  point is checked against the allowance-grown part, the stock left is
  measured (at most a step-down on sloped walls), and the file is read back.
  Tested (real kernel): a plate with a boss roughed in 3 mm steps leaves the
  0.5 mm allowance untouched and never more than one step of stock.
- McMaster-Carr parts by number (File > McMaster-Carr Part by Number; Tools >
  McMaster-Carr Settings): with the API access McMaster-Carr gives approved
  customers (client certificate plus account), ForgeCAD subscribes to the
  part, downloads its 3-D STEP model (kept in a cache), imports it named
  "McMaster <number>" and lists its description and specifications. PEM or
  .pfx certificates; passwords remembered only if asked (stored readable by
  you only). New dependency: cryptography (Apache-2.0 / BSD), recorded in
  THIRD_PARTY.md. Tested against a local stand-in for McMaster-Carr's API
  (log-in, subscribe, product, CAD download, errors) and a generated .pfx.
  Not yet run against McMaster-Carr itself (needs your approved access).
- Text (Model > Engrave / Raise Text on Picked Face): any system font, letter
  height, depth, engraved or raised, placed from the face's centre, turned
  and aligned; letters keep their holes (A, O, 8). The text, font and sizes
  are editable in Properties afterwards. Tested (real kernel): "FORGE 8"
  engraved 0.6 mm removes exactly the letters' area x depth; "1/4-20" raised
  0.4 mm on the bottom face, turned 90°; text changed afterwards; from the
  window on a screw head.
- Thread tables (core/threads.py): ISO metric coarse (M1.6 to M36) and fine
  (M8x1 to M36x3), UNC (#2-56 to 1-8) and UNF (#2-64 to 1-12) with major
  diameters, pitches and usual tap drills. Thread Hole takes every size.
- External threads (Selection > External Thread on Shaft): a modeled thread
  cut into a round shaft, pin or screw shank from its free end (a chamfered
  tip still counts), for a set length or the whole shaft.
- Screws, bolts and nuts from tables (Model > Screw / Bolt / Nut): socket
  head (ISO 4762 / ASME B18.3), hex head (ISO 4017 / ASME B18.2.1), button
  head (ISO 7380), flat countersunk head (ISO 10642 90° / ASME 82°) and hex
  nuts (ISO 4032 / ASME B18.2.2) in metric and inch. Pick the type and thread
  and type the length; the head, socket, tip chamfer and optionally a modeled
  thread (ISO / inch thread length) are built as ordinary editable features
  in one undoable step, named by callout ("M6x20"). The dialog shows the
  table values used.
- Inch sizes in the Hole tool (#4 to 3/4): ASME clearance holes (close,
  normal, loose), tap drills, counterbores, 82° countersinks.
- Insert Part (Model menu): put another ForgeCAD part into this one, moved
  into place, and Boolean > Subtract with "Keep the tool bodies" cuts its
  shape out and keeps it (a screw and its hole, a pin and its bore).
- Tapered helix: Helical Sweep takes a taper angle for conical springs and
  tapered thread forms.
- Tested (real kernel): every fastener type in metric and inch, sizes and
  bounding boxes; an M6x20 cap screw's volume; a modeled thread on an M5
  screw and in an M8 nut; an M6 screw inserted into a plate and subtracted
  with the screw kept (hole volume exact); a 1/4-20 clearance hole at
  0.266 in; a conical spring's volume; the dialogs in the window.

## 0.11.0 - 2026-12-28

Assembly workspace and motion, machining annotation, offset and auxiliary
views, fill and hole patterns, drag handles, your own keyboard shortcuts, and
Claude built in. Everything below passed on CI (Windows and Linux) except
what is marked as not yet run on a real screen or against the real Claude API.

### Added
- Assembly motion study (Assembly > Motion Study): drive one mate's offset or
  angle from one value to another in steps; the assembly is solved at each
  step (starting from the last, so parts move continuously), collisions and
  mates that stop holding are found, and the clear ranges are reported ("first
  collision at 55 mm: stop and car; clear 0 to 50 and 70 to 90"). The motion
  then plays in the view and the mate goes back to its value. Tested (real
  kernel): a car sliding along a rail hits a stop exactly between 55 and 65 mm
  (touching at 50 and 70 is not a collision); playback steps through the
  positions and restores the mate.
- Drag handle on round faces: pick a hole wall and one arrow changes the
  hole's diameter; pick a fillet and it changes the radius (the status bar
  shows the new size as you drag). Click an arrow without dragging to type
  the exact distance, angle, diameter or radius instead. Tested (still-picture
  viewport, real kernel): Ø 6.6 hole dragged to Ø 8.6, then typed to Ø 10; a
  R3 fillet resized from its handle.
- Drawings: offset (stepped) section views, from a cutting line of several
  segments (cut, step, cut...), each cut at its own depth, with hatching on
  every cut face and the stepped line and arrows on the parent; auxiliary
  views looking square onto a sloped face (click its edge in a front, top or
  side view, then where the view goes), drawn with that edge level and marked
  with a viewing arrow; geometric tolerance frames edited in place
  (double-click). Tested (real kernel): a stepped section through two holes
  at different depths (4 hatched faces, both holes cut through the middle),
  an auxiliary view of a 45° chamfer showing its true 7.07 mm width and the
  part's 10 mm height, a frame changed from flatness to perpendicularity.
- File > Import as Separate Bodies: a STEP file with several parts (an
  assembly from another program, say) comes in as one body per solid, each
  with its name and colour from the file (parts inside assemblies included,
  placed). Tested (real kernel): two named, coloured bodies written to STEP
  come back as "Base plate" in red and "Riser" in blue with the right volumes.
- Claude, built in (Tools > Claude Assistant, Ctrl+Shift+Space; Tools >
  Claude Settings for your API key and model): ask for an edit ("make the
  holes 8 mm") or a simple part ("a 60 x 40 x 6 bracket with two M5 holes")
  and Claude does it with ForgeCAD's own commands, reading each result and
  fixing failures. What it makes is ordinary features in the tree, undoable
  one by one or all at once (Undo Claude's Changes). The picked faces are
  passed along, so "this face" works. Models: Sonnet 5.6 (default), Opus 5.6,
  Haiku 5.5, Fable 5.2, or a typed model name. No new dependency (standard
  library HTTP); the key is stored readable by you only, or taken from
  ANTHROPIC_API_KEY. Tested: a scripted Claude builds a 60 x 40 x 6 plate on
  the real kernel, edits it, undoes it; refusals and failures go back to
  Claude; the panel in the window; the request format and error messages
  against a local stand-in server.
  Not yet run against the real API (this build machine has no internet
  access to it): check by hand (README, Verifying).
- Keyboard shortcuts you set (Tools > Keyboard Shortcuts, Ctrl+Alt+K): every
  menu command (215 of them, ribbon buttons included, since they are the
  same commands) in a searchable list with its keys. Pick one, press the keys,
  Set; keys another command has are moved only after you say so. No Keys,
  Default and Reset All undo changes. Your keys are saved to shortcuts.json in
  your user data folder (only what you changed), loaded at every start, and
  can be exported and imported to carry them to another computer; commands a
  file names that this version lacks are skipped and named. Help > Shortcut
  List shows every key in use. The default keys share none. Drag Handle moved
  to Shift+H (H is the sketch Horizontal constraint) and into the Selection
  menu. Tested: set, take, save, reload in a new window, export/import, bad
  files, the dialog driven end to end.
- Drag handle (Selection > Drag Handle on Picked Faces, Shift+H; Direct Edit tab):
  arrows and rings on the picked flat face. The blue arrow along the normal
  pushes/pulls, the orange and green arrows slide the face (stretch), the
  purple rings tilt it about the face's own axes where those are model axes.
  Drags snap to 0.5 mm / 5° (.025 in for inch parts), Shift for 0.01 mm /
  0.5°; the live value shows in the status bar and release makes one
  undoable command. Tested: the handle geometry, hits and drag maths; a drag
  in the window on the still-picture viewport (top face pushed 5 mm, real
  kernel); slide and tilt commands on the real kernel.
  Written, not yet executed: drawing the handle and turning the mouse into a
  ray in the interactive 3D viewport (`ui/viewport.py`): check by hand (see
  README, Verifying).
- Fill pattern (Features > Fill, Model menu): copies of a body on a grid
  (square or staggered, turned to any angle) wherever the whole copy plus a
  margin fits inside a closed sketch outline, the grid running through the
  original. Any pattern can now be cut out of another body in the same step
  (a vent grid or lightening holes from one tool body), and patterns can be
  edited after they are made (Edit Pattern; edit_pattern command). Tested
  (real kernel): 45 holes in a 100 x 60 plate at 10 mm with a 2.5 mm margin,
  47 staggered, overlap refused; round outline (fake kernel).
- Hole patterns found in any solid, imported ones included (Find Hole
  Patterns): holes alike in size, depth and type are grouped and named as a
  bolt circle (diameter, centre, even or uneven), a row (spacing) or a grid.
  Edit Hole Pattern, from one picked wall, changes the whole pattern in one
  rebuild: bolt circle diameter and turn, row or grid spacing, hole diameter;
  the result is checked to be the pattern asked for, or refused. Drawing hole
  callouts add "EQ SP ON Ø .. B.C." for an even bolt circle. Tested (real
  kernel, on a STEP file read back): 6-hole bolt circle Ø 50 → Ø 60 turned
  30°, 4-hole row 15 → 20 mm opened to Ø 5, a row run off the plate refused;
  grid respaced from the window.
- Drawing annotation for machining: geometric tolerance frames (all 14
  characteristics drawn as vector symbols, tolerance, Ø zone, (M)/(L)
  modifier, up to three datums, with or without a leader; types that need a
  datum refuse without one), datum feature symbols (boxed letter, filled
  triangle on the feature, letters assigned A, B, C... and never repeated),
  surface finish marks standing on an edge (value, material-removal bar),
  ordinate dimensions (a zero point, then click each point; the row of values
  goes on the zero's side and can be dragged), and centre lines midway
  between two parallel edges. All in the editor (Drawing tab > Dimension and
  Tolerance groups), in PDF and DXF (SYMBOLS and CENTER layers, entity counts
  checked on read-back), undoable, saved, and ordinates follow part changes.
  Tested (real kernel): every tool by clicks in the window; labels, refusals,
  DXF text read back.
- Assembly workspace: an Assembly panel lists the parts (tick to show or
  hide, grounded marked, their mates underneath, the explode steps) with a
  right-click menu. Hide, Hide Others and Show All change only what is shown:
  hidden parts are still solved and checked for interference. Edit Part opens
  a part of the assembly (picked or chosen in the list); Back to Assembly
  saves it and re-solves the assembly with the change. Exploded views as
  steps (which parts move, and how far): Auto Explode spreads the parts along
  X, Y or Z in the order they sit, each clear of the ones before it; Explode
  Selected Parts adds a step; Show Exploded / Assembled switches; steps are
  saved in the .fcasm. Drawings of an assembly show what it shows (exploded,
  without hidden parts). Tested (real kernel): a cap on a base explodes 7 mm
  clear along Z while its solved position stays; isolate and show all; the
  cap edited to 8 mm thick comes back in place with its top at 18 mm.

## 0.10.0 - 2026-12-28

### Added
- Assembly drawings: New Drawing accepts an assembly (.fcasm, or the open
  assembly) and draws all its placed parts; views start without hidden lines.
  Parts List puts the bill of materials above the title block (item, part,
  quantity, material from each part file; a part used twice is one row with
  quantity 2; headings at the bottom, items numbered upward). Balloon All
  Parts puts one numbered balloon per part around the selected view, its
  leader on that part, numbered as in the parts list. The title block weight
  adds each part at its own material. PDF and DXF carry the table. Tested
  (real kernel): a base with the same pad used twice lists base x1 and pad x2
  with their materials, balloons 1 and 2 point at their parts, PDF and DXF
  written and read back, the drawing reopens with its three components.
- Drawings: section views, detail views and angle dimensions (Drawing tab).
  Section: click the two ends of a cutting line across a front, top or side
  view (ends snap to centres and corners), then where the section goes; the
  part is cut by that plane, what lies behind is projected true size, the cut
  faces are hatched at 45°, the parent shows the chain-line cutting plane with
  arrows (the way it is seen) and letters, and the view is captioned
  SECTION A-A. Detail: click the middle of an area, its radius, and where the
  detail goes; it is enlarged to twice the parent's scale (next standard
  scale), clipped to its circle, and the parent shows the lettered circle.
  Both can be dimensioned like any view and follow the part on Refresh;
  deleting a parent deletes the views made from it. Angle: click two straight
  edges and where the arc goes (that picks the angle's side). DXF gets real
  hatches, clipped detail geometry and angular dimensions. Kernel:
  `projected_view` takes any (toward, x axis) direction; new `section_view`.
  Tested (real kernel): a section through an M6 clearance hole hatches the
  two sides and dimensions the hole 6.60 across; a detail around it reads
  Ø 6.60 at twice the scale; a 45° chamfer and a 90° corner measure exactly;
  parallel edges refused; PDF, DXF (1 hatch, 4 dimensions) and save/load.
- Spline-only imports get true geometry. Many IGES (and some STEP) files from
  other CAD systems store every face as a spline surface and every edge as a
  spline curve, so holes, flats and rounds are not recognised as such. On
  import, spline faces that are really planes, cylinders, cones, spheres or
  tori, and spline edges that are really lines or circles, are now rebuilt as
  true geometry (OCCT's surface recognition, ForgeCAD's own line and circle
  fit for edges), in place on a copy so faces, edges and seams keep their
  topology. Every face must stay valid and keep its area, the whole must be
  valid and keep its volume (1 part in 10,000, measured by adaptive
  integration), or that face goes back to its spline and the pass runs again;
  faces that stay splines are left exactly as they were. The import report
  says how many faces were rebuilt. This runs before the import's repair pass.
  Hole recognition, hole callouts with THRU, depth and counterbores, live
  rules and direct edits now work on such parts. Tested: a filleted block
  converted to all-spline geometry comes back as 6 planes and 4 cylinders,
  volume unchanged; checked by hand on a user's spline-only IGES parts (not
  included): 74 of 78 faces rebuilt, stepped holes called out with their
  counterbores as on the original drawing.
- Volumes of parts with spline faces are measured by adaptive integration: the
  default rule was off by up to about 1 % on spline faces (weights in title
  blocks, verification of transforms).
- Drawings: a hole drawn as two half arcs counts as a full circle for snapping
  and callouts; a stepped hole gets one callout (through diameter plus its
  counterbores) instead of one per circle; hole callouts use the hole's own
  diameter; face rules accept "radius_tol" for loose imports.
- Drafting (Drawing tab and menu): 2D drawings made from a part, kept as their
  own file (.fcdrw) that refers to the part. New Drawing from Part generates
  any of front, back, top, bottom, right, left and isometric views at once,
  one per sheet (each its own page) or all on one sheet in third-angle
  layout, at one standard scale (the iso view its own); ANSI A-E and ISO
  A4-A0 sheets with a US-style title block (drawn/checked/approvals,
  "unless otherwise specified" tolerances, title, size, drawing number,
  revision, scale, weight from the material, sheet N of M, file name) and a
  revision history. Dimensions in inches (.320 style, no leading zero) or
  millimetres. Tools: Smart Dimension (click two points; horizontal,
  vertical or aligned from where you put it), Horizontal / Vertical /
  Aligned, Radius, Diameter, Hole Callout (count, THRU or depth,
  counterbore and countersink found on the 3D part, and a thread from a
  list of UNC/UNF/metric sizes), Call Out All Holes (stacked beside the
  view), Note, Leader Note and numbered Balloon; clicks snap to ends,
  midpoints, centres and quadrants; select, drag, edit text, delete,
  undo/redo; centre marks on holes; sheet tabs, add/delete sheets, sheet
  size, view scale, hidden lines on/off. Refresh from Part projects the
  views again; dimensions re-attach, and a dimension end whose corner moved
  follows the edge whose other end stayed (a height change updates the
  height dimension); anything that cannot re-attach is shown red, never
  dropped. Output: PDF with one page per sheet at true sheet size (drawn by
  the same code as the screen), and one DXF per sheet with real DXF
  dimensions; both read back. Command line:
  `python -m forgecad.tools.make_drawing PART OUT.pdf --views ... --dxf --keep`.
  IGES written by other CAD systems often stores every edge as a spline:
  projected splines that are really lines, circles or arcs are recognised
  (pieces of one circle fitted together, to 0.005 mm) so they snap and
  dimension correctly.
  Tested (real kernel): a 2.000 x 1.000 x .500 plate dimensions 2.000 and
  .500 by clicks; "2X Ø .177 THRU" called out automatically for two M4
  clearance holes; "2X 8-32 UNC THRU" with a thread; the height dimension
  follows the part from .500 to .750 after an edit while the width stays;
  isometric dimensions refused; save/load round trip; PDF 4 pages at D size;
  4 DXFs with their dimensions; the editor driven by clicks in the window.
  Also checked by hand against a user's spline-only IGES parts and their
  original drawings (not included): radii and hole sizes read as drawn.
  Not yet: section and detail views, angle and ordinate dimensions, parts
  lists, and THRU/depth on holes of spline-only IGES parts (they read as
  plain diameters).
- New window layout, organised the way Solid Edge and SolidWorks users expect
  (their behaviour as a guide; no names, icons or artwork copied):
  a tabbed command ribbon (Home, Sketch, Features, Direct Edit, Assembly,
  Export, View) of grouped large and small buttons with short labels; 135
  ForgeCAD icons drawn in code, also shown in the menus and the model
  tree; the model tree above the selected feature's properties on the
  left, with Variables behind it as a tab; the Sketch tab and the
  Constraints panel come up by themselves while a sketch is open; a thinner
  message strip (View menu toggles each panel); a view bar over the model
  (fit, standard views, perspective, grid, pick filter, measure); a light
  blue-grey theme. In the 3D view: a soft gradient background and an
  orientation cube in the top right corner (click a face, edge or corner
  to look along it). Where 3D graphics cannot start, the view now shows a
  still, shaded picture of the model instead of a blank panel.
  Tested: every main command is on the ribbon, labels stay short, all
  icons draw, the sketch tab/panel switching, and the still picture
  (real kernel: model pixels in the middle, background around). Written,
  not yet executed: the gradient and orientation cube in the real 3D view
  (CI has no screen); check them by hand. Screenshots: docs/screenshots.
- The full set of assembly relationships (Assembly menu), each by picking
  on the moving part first: Mate and Align (flat faces, with a gap), Axial
  (round faces, circular or straight edges), Insert (a pin or bolt into a
  hole in one step: axial plus shoulder face), Connect (the centre of a
  circular edge, a straight edge or a face onto a point, edge or face),
  Parallel, Angle (degrees, between faces, axes or edges), Tangent (a round
  face against a flat face or another round face, with clearance), Center
  (centred between two parallel faces; one or two references on the part
  being centred), Lock Together (keeps the present relative position), and
  Ground / Unground. Edges are picked as well as faces, and are stored in
  the part's own terms like faces. The placement solver now solves each
  part's turn and move together by least squares from where it is, so it
  moves as little as the mates allow (a part free to spin stays as it was),
  and still measures every mate afterwards. Tests (real kernel): a bar
  rolled against the plate's side lands at exactly x 40..50; a second bar
  touches it at x 30..40; a block centred between the plate's ends sits at
  x 15..25; a block turned 30° measures cos 30° exactly; a locked block
  follows its pin up 4 mm; a pin's head centre connected to a hole rim and
  kept parallel lands at (4,4,10)-(16,16,33); and in the window, Insert,
  an edge-to-edge Axial, Center from four picked faces and Ground. Not yet:
  motion relationships (gear, cam, path, sliding limits).
- Assembly menu: New Assembly from Parts (the first part stays fixed), Open
  Assembly, Add Part, then Mate, Align and Axial by picking a face on the
  part that should move and a face on the part it goes to (Mate and Align
  ask for a gap). Faces picked on a part that has already moved are stored
  in that part's own terms, so the mate still holds when it moves again.
  Every change is solved before it is saved; a mate that cannot be solved
  is taken back. Remove Last Mate, Check Interference and Export Assembly
  STEP. Part files are never changed from the assembly. Test (real kernel,
  driving the window): a cap mated onto a base, then aligned flush on two
  sides by picking its faces after it moved, lands at exactly
  (30,20,10)-(40,30,15); the saved file reopens the same; removing a mate
  and exporting STEP work.
- Export sets (File > Export Set, then Export Set Again, Ctrl+Shift+E):
  pick any of STEP, IGES, STL, 3MF, Rhino 3DM and a DXF/SVG drawing, and
  one click writes them all into "<part> exports" next to the part (or a
  folder you choose). Each file is written under a temporary name and read
  back; only a file that verifies replaces the previous one, so a failed
  format never destroys a good earlier file, and one failure does not stop
  the others. After each run the part and every file are copied into
  `backups/<date time>/`, keeping the newest 10 (adjustable); folders there
  that ForgeCAD did not name are never touched. Tick "Write the set again
  every time I save" and Save does it automatically. Settings are kept in
  the part file (command `set_export_set`, undoable). Batch export takes
  several formats at once: `--format step,iges,stl`. Parasolid is not
  offered: writing it needs Siemens' licensed kernel; asking for it gives a
  plain explanation. Tests (real kernel): five formats written and verified,
  STEP read back at exactly 12000 mm³; after two edits and saves the STEP
  holds the new 18000 mm³ part and only 2 backups remain; an IGES failure
  leaves the old IGES untouched while STEP is still written.
- Assemblies: individual part files (.fcad, STEP, IGES, STL...) placed by
  mates and saved as a `.fcasm` file. Mates: Mate (flat faces against each
  other, with an optional gap), Align (flat faces flush, same way round) and
  Axial (two round faces on one axis). One part is grounded; each other part
  is turned and moved by the least amount that satisfies its mates, and every
  mate is measured again afterwards, so a mate that cannot hold is reported
  rather than silently ignored. Interference check (shared volume between
  any two parts) and STEP export with one named solid per part, read back to
  check. File > Open Assembly shows the placed parts to look at and export;
  `python -m forgecad.tools.assemble jig.fcasm [out.step]` does the same from
  the command line. Tests (real kernel): a headed pin dropped into an M6 hole
  lands on the hole's axis with its head on the top face; a block sits flush
  in the plate's corner; no interference; three solids in the STEP file; a
  conflicting mate is reported; a cap sunk 2 mm into a base shows exactly
  2400 mm³ of interference. Not yet: picking mates by clicking faces in the
  3D view (they are written in the .fcasm file or built in Python for now),
  and parts that move after placement (no motion or limits).
- Kept relationships between faces (Selection > Relate Faces): Keep Coplanar,
  Keep Coaxial (a hole moves onto another round face's axis) and Keep Offset.
  Pick the face that moves first, then the one it keeps to. They stay in the
  feature tree and are applied again on every recompute, so when an earlier
  change moves the second face the first follows. Command `create_relation`.
  Tests: a low top kept coplanar with a raised step follows it from 15 to
  18 mm; a hole re-centred in a rounded end, volume unchanged.
- Reference planes (Model > Reference Planes), from what is picked in the 3D
  view: offset from a flat face, at an angle through a straight edge, tangent
  to a cylinder at a chosen angle round it, midway between two parallel
  faces, or through three points. New Sketch on Reference Plane draws on one;
  the sketch, and the extrudes and cuts made from it, follow the plane when
  its distance or angle is edited or the face it came from moves. Commands
  `create_ref_plane` and `create_sketch_on_plane`. Tests: a pocket cut from a
  plane 5 mm above the top (then moved to 3 mm), a flat cut 2 mm into a round
  bar from a tangent plane, all exact.

## 0.9.0 - 2026-12-28

### Added
- Body colours: Model > Body Colour (`set_body_colour`, undoable) colours a
  body in the 3D view and in STEP files (XDE surface colour, written with the
  body name). STEP export reads the file back and checks each colour; STEP
  import picks up the colour when the file gives its bodies one colour.
  Test: a blue box written, read back and imported blue.
- Edits follow their faces: when an earlier change moves the face a
  push/pull, stretch, driving dimension or hole edit was made on, so that its
  face rule matches nothing, the face is found again from what it was like
  (kind, outward direction, size, nearest place) instead of failing. A face
  that is really gone (or two equally likely candidates) is still reported.
  Test: making the base block taller keeps the push/pull on its top face and
  the driving dimension at its value.
- Angle dimensions on the solid: pick two flat faces that are not parallel
  and Driving Dimension (Shift+D) asks for the angle between them, inside the
  material (a 45 degree chamfer reads 135). The first face turns about the line
  where the two planes meet and its flat neighbours meet it again (the face is
  taken out and the corner cut back along the turned plane). For now the
  faces must meet along an X, Y or Z line. Test: a chamfer turned from 135 to
  150 degrees, exact volume.
- Model > Thin Wall from Sketch: a wall of a given thickness along a sketch's
  lines and arcs (open or closed; centred, left or right), extruded as a new
  body or added to one (`create_thin_extrude`). Exact: the wall's area is its
  middle line's length times the thickness, checked every time.
- Model > Rib: a line sketched on a plane through the part grows in that plane
  until it meets the body, as a wall of the given thickness (`create_rib`,
  OCCT's linear form). Verified: volume added = thickness x the rib's area in
  the plane. Test: a 3 mm triangular gusset in an L bracket, exact.
- Model > Pattern Along Path: copies spaced along a sketch's lines and arcs,
  evenly or at a set spacing, optionally turned to follow the path
  (`create_pattern` kind "path").
- Sketching: lines drawn within 3 degrees of horizontal or vertical become
  exactly that; slanted lines become square or parallel to a line they join;
  an end landing on a line or circle stays on it (Sketch > Auto-Constrain
  While Drawing, on by default; constraints the sketch already implies are
  skipped). Sketch > Mirror Selection copies lines, arcs and circles across a
  selected construction line (`sketch_mirror`); a half profile mirrored
  closes into one outline.
- Every number box and prompt takes units and sums: `1.5in`, `3/8"`,
  `1 1/2 in`, `2cm`, `10 + 2in`, or variables; plain numbers are mm.
- GUI tests now fail instead of hanging when a dialog opens that the test did
  not expect.
- Two more live rules (Selection > Live Rules): "Concentric faces move
  together" (on by default; for Stretch: holes and bosses on the axis of a
  moved round face go with it) and "Symmetric faces follow" (for push/pull
  and driving dimensions: the mirror-image face across the part moves too).
  Each edit records only the rules that mean something for it. Stretch now
  accepts bodies that come back from Booleans as a one-solid compound.
- Mesh to features now rebuilds cones too: countersinks, chamfered hole
  edges and cone bosses (cone fitted to the mesh vertices). Holes with a
  countersink or counterbore are rebuilt as one revolved shape: a cut
  0.001 mm oversize clears the facets, the clean oversize faces are removed,
  and the exact shape is cut, so no edge of the result rests on a facet.
  Positions snap to 0.0001 mm and diameters to 0.001 mm when the file allows.
  Tests: M6 countersunk and counterbored holes from coarse and fine STLs come
  back with the original face count and volume (to 1e-4 mm³).

## 0.8.0 - 2026-12-28

### Added
- Sketch on any flat face, sloped ones included (Selection > Sketch on
  Selected Face): the sketch plane is taken from the face (normal out of the
  part, X along its longest straight edge) and the face's outline comes in as
  construction geometry. Extrudes and cuts from such sketches go square to
  the face. Command `create_sketch_on_face`; sketches can also have a custom
  plane (`plane: "custom"` with a frame).
- Project into sketch (Sketch > Project Picked Faces / Edges, Shift+P): the
  outlines of faces and the edges picked in the 3D view are brought into the
  open sketch, as normal or construction geometry. Circles square to the
  sketch stay circles and arcs; other curves become polylines. Command
  `sketch_project`. Tests: a hole cut square into a 45 degree chamfer face
  (exact volume), its rim projected back as a circle, a plate's top face
  with its two holes projected as 4 lines and 2 circles.
- Sketch tools: Arc Through 3 Points; Tangent Arc (click the end of a line or
  arc, then where the arc ends; it stays tangent); Trim (click the piece of a
  line, arc or circle to cut away between crossings; a circle becomes an
  arc); Extend (click near a line end to lengthen it to the next line, arc or
  circle). Shortcuts: Shift+T tangent arc, X trim, Shift+X extend. Each is also
  a command (`sketch_add_arc_3pt`, `sketch_add_tangent_arc`, `sketch_trim`,
  `sketch_extend`) and is undoable.
- Driving dimensions on the solid (Selection > Driving Dimension, Shift+D):
  pick two parallel flat faces (the one to move first) for a distance, or one
  hole / boss wall for its radius, and type the value. The face moves (with
  the live rules switched on) and the dimension stays in the feature tree:
  edit its value in the properties panel or bind it to a variable and the
  part follows. Every result is measured again and refused unless it reads
  the value. Works on imported and STL-rebuilt solids too. Tests: wall
  distances both ways round, coplanar faces following, one hole and all
  equal holes to a new radius, non-parallel faces refused.
- Mesh to features: STL imports now come back with real holes, counterbores,
  blind holes, bosses and rounds instead of strips of flat facets. Facet
  strips are fitted to cylinders (diameters snapped to 0.001 mm when the file
  allows it) and rebuilt; each rebuild must keep the solid valid, replace the
  strip by one face without reshaping its neighbours, and change the volume
  by no more than the faceting error. The import report lists what was
  rebuilt and what was left as facets. Model > Rebuild Holes and Rounds from
  Mesh does it for any body; `ImportFile(..., merge=False)` skips it.
  On a test part exported to a coarse STL and read back, 86 facets became the
  original 12 faces and the volume matched the CAD original to 1e-4 mm³; hole
  recognition, Edit Hole and Resize Fillet work on the result.
  Not yet: cones (countersinks, chamfered holes stay as facets), spheres, tori,
  and very large meshes may hit the 3-minute limit.
- Live rules (Selection > Live Rules): "Coplanar faces move together" (on
  by default) and "Equal holes / bosses change together". The rules are kept
  with each push/pull and applied to the body as it is whenever the edit
  recomputes, so faces that became coplanar or equal upstream follow too.
  Edit Hole with the equal rule changes every hole of that size (for example
  all M6 clearance holes to M8). Real-kernel tests with exact volumes on a
  slotted block (two coplanar tops) and a plate with three holes.

## 0.7.0 - 2026-12-27

### Added
- 3D milling: File > Export 3D Finishing G-code (mill). Parallel zig-zag
  passes over all bodies with a ball-end or flat end mill (drop-cutter on the
  verified mesh: vertex, facet and edge contacts), straight runs merged,
  stepover, point spacing, direction, feeds and spindle settable. Every path
  is checked for gouges against the mesh before writing, and the written file
  is read back move by move. Tests against exact answers (ball over a box
  edge, ball and flat mill on a 30 degree plane, ball over a sphere = offset
  sphere) and on a real filleted part. opencamlib was planned, but it has no
  wheels for Python 3.12 or later, so the algorithm is ForgeCAD's own.
  Roughing (waterline / step-down) is not done yet.
- Rhino .3dm files (new dependency: rhino3dm, MIT; run
  `pip install -r requirements.txt`):
  - Import reads every surface, solid and extrusion as exact NURBS, sews the
    faces, makes solids of closed shells, and converts the file unit to mm
    (inch, cm, m, ...). Meshes, curves and points are skipped and counted in
    the import report. Ported from Pliable, updated for rhino3dm 9.
  - File > Export Rhino 3DM writes each body as a named closed mesh in mm
    (rhino3dm cannot write trimmed NURBS), verified by reading it back with
    rhino3dm (triangle counts, volume, closed). Also in batch export.
  Real-kernel tests: box + cylinder + sphere import (volume to 1e-5, three
  solids), inch file scaled, export read back.
- Tool pack:
  - Chamfer by two distances or by distance and angle; variable-radius fillet
    (start radius to end radius along each edge). Fillet / Chamfer dialogs
    have a Type list; old documents and scripts are unchanged.
  - Model > Scale Body (uniform, about the origin; 25.4 turns inches into mm).
  - Model > Cut With Plane: XY / XZ / YZ at an offset, keep either side.
    Refuses a plane that misses the body; the two sides must add up to the
    original volume.
  - Linear patterns can be grids (a second direction and row count).
  - Mirror about an offset plane, and mirror without keeping the original.
  - Measure two parallel flat faces to get the mid-plane between them.
  - The property panel edits choice parameters (axis, plane, side) as lists;
    they used to show as checkboxes.
  Real-kernel tests with exact volumes (chamfers exact; variable fillet
  between the R-start and R-end volumes).
  Not done yet: pattern along a path.
- Clean up split faces: STEP / IGES imports now join faces that lie on one
  surface but were split by the exporting system (cylinders, cones, spheres,
  tori and planes, compared by the surfaces themselves, not just how the file
  describes them); the import report says how many faces went away. Kept only
  when the solid stays valid and its volume and area are unchanged. Model >
  Clean Up Faces does the same to any body (and refuses when there is nothing
  to join). `ImportFile(..., merge=False)` keeps the faces as they are.
  Ported from Pliable. Real-kernel tests on a split spherical cavity.
- Better measuring (Selection > Measure, M): each picked face, edge or point
  is described (flat face width / height / normal, cylinder or fillet radius
  and sweep, cone angles, arc angle and centre, and the hole it belongs to
  with its counterbore or countersink); several items get total length or
  area; two items get the distance and angle, centre-to-centre for two holes
  and hole-centre-to-face for a hole and a face. With nothing picked, the
  body's volume, surface area, centre of mass, size and mass in its material.
  Ported from Pliable. Real-kernel and GUI tests.
- Helical sweep (Model > Helical Sweep; command `create_helical_sweep`): wind
  a sketch profile along a helix about the sketch X or Y axis or a sketch line
  (springs, coils, thread forms), as a new body or added to / cut from one.
  The coil's volume must equal area x 2 pi x centroid radius x turns, which
  also catches overlapping turns. Ported from Pliable.
- Thread hole (Selection > Thread Hole; command `thread_hole`): a modeled
  ISO-profile groove cut into the bore of an existing hole picked by any of
  its faces, M3 to M20 coarse or a custom pitch, left or right hand, any
  length. Ported from Pliable. Real-kernel tests: a spring's exact volume,
  overlap refusal, an M8 thread in a 6.75 mm tap hole; GUI test.
- Select Related Faces (Selection menu, Ctrl+L): from one picked face, add the
  coplanar, parallel, equal-radius, coaxial or symmetric faces; the next
  Selection action (push/pull, remove, resize...) works on all of them until
  the next pick. Kernel `related_faces`. Ported from Pliable.
- Symmetric push/pull (Selection > Symmetric Push/Pull; `symmetric` option of
  `create_push_pull` and the push/pull feature): the picked face and its
  mirror twin across the nearest origin plane move together. Ported from
  Pliable. Real-kernel tests: equal-radius holes pushed together (exact
  volume), related faces of a box end, a symmetric push/pull, and a refusal
  where no twin exists; GUI test.
- Edit pockets and slots (Selection > Edit Pocket / Slot, Ctrl+K; command
  `edit_cut`), also on imported parts: pick one wall or the floor of a
  straight-walled cut (square, slot, any profile) and move it, grow or shrink
  every wall, make it longer or wider at each end or side, or set its depth
  (through or blind). Round holes are left to Edit Hole. The cut is filled
  with an exact solid of its own profile and cut again (ported from Pliable),
  refused if the filler does not exactly fill it. Real-kernel tests with
  exact volumes for a pocket and a slot; refusals; fake-kernel and GUI tests.
- Resize fillets and chamfers (Selection > Resize Fillet / Chamfer, Ctrl+R;
  command `resize_round`), also on imported parts: pick one face; the round
  is removed and the sharp edge rounded again at the new radius (a whole chain
  of tangent fillets of one radius together, or a variable radius on a single
  fillet) or chamfered with one or two distances; 0 leaves a sharp edge.
  Ported from Pliable. Real-kernel tests with exact volumes, a fillet chain
  round trip, refusals; GUI test.
- Offset (kernel `offset_contour`, sketch command `sketch_offset`, Sketch >
  Offset Loops): an offset copy of each closed loop, round or sharp corners,
  checked by measuring that every sampled point of the copy lies exactly the
  offset distance from the original.
- Kerf compensation for cutting G-code (Kerf width in the cutting dialog):
  outlines move out and holes in by half the kerf, so parts come out at their
  drawn size; a hole narrower than the kerf is refused. Tests on OCCT check
  the compensated cut length exactly.
- Stretch (Selection > Stretch Selected Faces, Ctrl+T; command
  `create_stretch`): the selected faces move as one rigid piece (shift, and
  tilts in the property editor) while the faces joining them to the rest
  stretch like rubber over a band (automatic, or a set length); holes and
  other features beyond the band stay where they are. Ported from Pliable's
  stretch package (deformation field, surface recognition, rebuild with the
  same topology, fillet re-making). A flat end moved straight along its normal
  falls back to push/pull when it cannot be stretched. Real-kernel tests:
  lengthen and shorten a plate with a hole (exact volume, hole unmoved), a
  tilted stretch; fake-kernel and GUI tests.
- Edit hole (Selection > Edit Hole..., Ctrl+H; command `edit_hole`): pick any
  face of an existing hole, including on imported parts, and change its
  diameter, through or blind depth, and head (none, counterbore, countersink).
  The dialog starts with the hole's measured values. The hole is filled with
  an exact solid of its own profile and cut again (rebuild ported from
  Pliable); refused when the filler does not exactly fill the old cut. The
  edit is a feature in the history, so its values can be changed later.
  Real-kernel tests with exact volumes; GUI test.
- Flat patterns of branched sheet parts: a base flange can now carry flanges
  on several sides, with bends in different directions, each unfolded about
  the edge it shares with the face before it. Sides that close on themselves
  (tubes, boxes with joined corners) are refused with a message asking for a
  seam or corner relief. Bend labels now run along their bend line. Real-
  kernel test: a base with flanges on two sides (exact area, square bend
  lines). The blank's X axis runs along the picked face's longest edge.

## 0.6.0 - 2026-12-27

All automated tests pass on Windows and Linux CI with real OCCT and Qt (340
tests). New menu actions are exercised headless; using them on a real screen
is still to do, like the 3D viewport.

### Changed
- ForgeCAD is now free software under the GNU AGPL, version 3 or later
  (LICENSE, NOTICE), replacing the earlier closed-source licence. Licence
  rules in CLAUDE.md and docs/THIRD_PARTY.md updated: GPL-3/AGPL-3 projects
  such as Pliable and SolveSpace can now be drawn on with attribution.
- SPDX licence headers on all source files; Help > About shows the licence,
  the no-warranty notice and the source location (tested headless).
- CI: pull requests (including from forks) attach their results to the run
  instead of publishing to the results branches.

### Added
- CONTRIBUTING.md (rules, DCO sign-off), CODE_OF_CONDUCT.md, issue and pull
  request templates.
- Push/pull up to a face (Selection menu: pick the faces, then the target
  last; command `create_push_pull` with `up_to`): flat targets, parallel or
  tilted, ahead (adds material) or behind (removes it), and curved targets
  (adds material; trusted only when sampled rays all reach the target and the
  volume agrees). Ported from Pliable (AGPL-3.0). Exact-volume tests on OCCT.
- Push/pull of curved faces: cylinder, cone and similar faces are offset
  along the surface (a hole wall pulled +1 mm makes the hole 1 mm smaller in
  radius). Ported from Pliable. Exact-volume tests on OCCT for hole walls and
  a round boss.
- Holes and round bosses recognised without history (ported from Pliable):
  pick any one face of a hole (wall, counterbore, countersink, bottom) or of
  a boss (wall or top). Selection > Hole / Boss Info (I) describes it, for
  example "Hole: Ø6.6 mm through (10 mm), Ø11 x 6.4 mm counterbore";
  Selection > Remove Whole Hole / Boss (Shift+Delete) deletes it.
  `Session.find_feature` gives the same for scripts. Pockets, slots and
  partial rounds are deliberately not reported. Real-kernel tests: M6
  counterbore and countersink holes, a round boss, exact volumes after
  removal.
- Sheet-metal flat patterns (Selection > Export Flat Pattern; pick a face
  on the side to view from, give the K-factor; `Session.export_flat_pattern`):
  bent parts of one thickness with all bends running one way unfold with each
  bend at R_inner + K x T. The DXF has the outline and holes, dashed bend
  lines labelled "UP 90° R3", and a title with thickness, K-factor and blank
  size. Trusted only when the part's volume equals T x flat area +
  T^2 (0.5 - K) x sum(bend area / radius), exactly; other solids are refused.
  The DXF is read back and its closed outline's exact area must match.
  Unrolling scheme and chain helpers follow Pliable. Real-kernel tests: an
  L-bracket with a hole (both sides, K 0.33 and 0.5), a Z-bend, a plain plate,
  and a refused non-sheet part.
- Face rules for conical faces (`{"select": "cone", "angle": 45}`) and
  toroidal faces (`{"select": "torus", "radius": 2}`), so countersinks and
  fillets around round edges can be picked and edited.

### Fixed
- Push/pull up to a face now really refuses curved faces to move (the check
  looked for a zero normal, which curved faces never report); found while
  adding cone and torus rules. Real-kernel test added.
- Several selection actions (up to face, face DXF, face G-code, measure)
  stayed enabled in sketch mode, where their shortcuts could collide with
  the sketcher's.

### Added (continued)
- SolveSpace as a second sketch solver (py-slvs, GPL-3.0, installed with the
  requirements on x86-64): used only when ForgeCAD's solver fails, and its
  answer is kept only if ForgeCAD's own equations confirm every constraint.
  Set FORGECAD_SOLVER=builtin to turn it off. Tangent and symmetric
  constructions follow Pliable.

## 0.5.0 - 2026-12-27

All automated tests pass on Windows and Linux CI with real OCCT and Qt
(309 tests). The new menu entries and dialogs are exercised headless; using
them on a real screen is still to do, like the 3D viewport.

### Added
- Parametric variables (Variables panel; commands `set_variable`,
  `delete_variable`, `bind_parameter`): named values and expressions with
  units (mm, cm, m, in, deg) and degree trigonometry, evaluated by a
  whitelist parser (never `eval`). They drive feature parameters and sketch
  dimensions (model tree > Drive by Expression), are saved in `.fcad` and
  undoable. A bad value fails only the affected feature.
- Move / rotate body feature (`create_move_body`).
- Drawings (File > Export Drawing, Ctrl+D): hidden-line front, top, right and
  isometric views from OCCT HLR in a third-angle layout with overall
  dimensions, visible and dashed hidden layers; DXF verified per layer on
  read-back, plus an SVG that prints at 1:1.
- 3MF export (File menu, batch export): one named object per body in mm,
  meshed through the verified STL path, read back by an independent parser.
- Profile-cutting G-code (Sketch and Selection menus, `Session.export_gcode`)
  for plasma, laser and waterjet: holes before outlines, outlines clockwise
  and holes counter-clockwise, lead-ins from the scrap side, arcs with I/J
  (over 180 degrees split), configurable feed, pierce delay and torch codes.
  Every program is replayed by an independent parser (cut length, pierces,
  extents, arc radius consistency, no rapids with the torch on). No kerf
  compensation; dry-run in the controller's simulator before cutting.

### Fixed (found by CI)
- Drawing read-back counted sampled polylines (iso views) segment by segment.

### Added in this release earlier the same day
- DXF exchange through ezdxf (MIT) for laser, plasma, waterjet and router work:
  export a sketch (Sketch > Export Sketch as DXF), a cross-section of the
  bodies at XY/XZ/YZ plus an offset (File > Export Section as DXF) or a
  picked flat face (Selection > Export Selected Face as DXF). Files are in
  millimetres and are read back and checked (entity count, total length).
- DXF import into the open sketch (Sketch > Import DXF into Sketch, command
  `sketch_import_dxf`): lines, arcs, circles and polylines including bulge
  arcs; inch and cm drawings converted to mm; text, dimensions, hatches and
  splines reported as skipped. Undoable.
- Kernel operations `section_curves` and `face_profile`.

### Written, not yet executed
- `scripts/setup_linux.sh`: Linux counterpart of `setup_windows.ps1` (Python
  3.10-3.13 with 3.12 preferred, `.venv`, requirements, tests offscreen as in
  CI, end-to-end check, application-menu and desktop entries, `.fcad` file
  association, missing Qt/OpenGL system libraries reported with the apt
  command). Run so far only up to the requirements install (Python detection,
  library check and the plain-sentence failure path checked); the full run on
  a Linux desktop is still to do.

## 0.4.0 - 2026-11-30

All items pass on CI (Windows and Linux, real OCCT 7.9 and Qt 6), 264 tests,
nothing skipped; real-kernel tests check exact volumes where geometry allows.
The 3D picking itself (mouse clicks in the viewport) needs a real screen and
is not covered by CI; the actions it drives are.

### Added
- **Direct editing**: push/pull flat faces; remove faces (delete holes,
  bosses, fillets on any solid, including imported ones); shell; draft.
- **Face rules** ("related faces" as data): flat faces by normal/coordinate,
  cylinders by radius/axis, optional box, and {"any": [...]} for several.
- **Click to select in the 3D view**: hover highlight, faces/edges filter,
  Shift to add; Selection menu acts on the picks (push/pull, remove, fillet,
  chamfer, shell, draft, sketch on face, measure). Picks become exact rules,
  so edits replay without topological naming. "Include related faces" widens
  picks to the same plane or radius.
- **Loft** between sketches (smooth or ruled) and **sweep** along a line/arc
  path, as new body / add / cut.
- **Extrude** second-side distance and **through all**.
- **Sketch**: slot tool, corner fillets, midpoint and symmetric constraints.
- **Measure** picked items (area, length, radius, distance, angle).
- **Materials** with nominal densities; mass shown for bodies.
- **STL import** (mesh to solid, planar faces merged) and **native CAD
  import** (Solid Edge, SolidWorks, Inventor, CATIA, Fusion, Rhino, ...)
  through the external open-source converter cadmpeg when installed.
- **STEP export keeps body names** (checked in the read-back).
- **AI interface**: JSON-Schema catalogue of all commands
  (`forgecad.ai.catalog`) and `python -m forgecad.tools.run_commands` to build
  parts from JSON command scripts.
- Closed-source licence and third-party policy (LICENSE, docs/THIRD_PARTY.md);
  clean-room direct-modeling design input (docs/design/).

### Fixed
- Test double now clips Boolean tools to the target (through-all cuts).

## 0.3.0 - 2026-11-29

All items below pass on CI (Windows and Linux, real OCCT 7.9 and Qt 6),
224 tests, nothing skipped. Real-kernel tests check exact volumes.

### Added
- **Sketch constraint solver**: coincident, horizontal, vertical, parallel,
  perpendicular, equal length/radius, tangent, concentric, point on
  line/circle, fix, and dimensions (distance, length, horizontal/vertical
  distance, radius, diameter, angle). Degrees-of-freedom analysis with
  per-point status; redundant and conflicting constraints are rejected and
  the sketch left unchanged. Dragging respects constraints. Rectangles and
  exactly horizontal/vertical lines get constraints automatically.
- **Constraint UI**: Constrain menu (H, V, T, D), point selection, colour by
  status (blue free, black defined, red conflict), constraint glyphs and
  dimension values on the sketch, Constraints panel with edit/delete.
- **Cut (pocket) and add** modes for extrude; **revolve** and **revolved cut**
  (verified by Pappus' theorem); **Boolean** union/subtract/intersect, each
  step verified by inclusion-exclusion against an independent intersection.
- **Fillet and chamfer** with edge selectors (all, parallel to an axis, at a
  coordinate, circular, within a box) until viewport edge picking exists.
- **Linear pattern, circular pattern, mirror** of bodies.
- **Hole**: simple, counterbore, countersink at sketch circle centres; metric
  M2-M24 clearance (close/normal/loose) and tap drill sizes; blind or through.
- **Sketch plane offsets** (sketch on a plane parallel to XY/XZ/YZ).
- **Construction geometry** (K), ignored by profiles, usable as revolve axis.
- CI on Windows and Linux publishing results to `ci-results-*` branches;
  `scripts/setup_windows.ps1` one-command setup with desktop shortcut.

### Fixed (found by CI)
- Dragging the end point of an arc snapped it back onto the old circle.
- Booleans called a method OCP does not expose; all Booleans failed (and were
  reported as failed features, never wrong solids).
- Fusing overlapping pattern copies in one OCCT call lost material (1500
  instead of 2000 mm^3); tools are now applied one at a time and verified.
- Through-all counterbored holes were 1 mm too shallow.

### Verification update for earlier releases
Everything listed below as "written, not yet executed" for 0.1.0 and 0.2.0
now passes on CI, except interactive viewport rendering.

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
