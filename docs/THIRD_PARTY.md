# Third-party components and licence obligations

ForgeCAD is free software under the GNU Affero General Public License,
version 3 or later (see LICENSE and NOTICE). Decision recorded 2026-12-27; it
replaces the closed-source decision of 2026-11-29.

## Allowed and forbidden licences

- Allowed, as dependencies and as copied or adapted code: MIT, BSD, ISC,
  zlib, PSF, Apache-2.0, LGPL-2.1/3.0, GPL-3.0 (and "or later"), AGPL-3.0.
  GPL-2.0 "or later" is fine (used under version 3).
- Forbidden: GPL-2.0-only (incompatible with version 3), SSPL, "non-commercial"
  or "no derivatives" licences, proprietary code, code without a licence.
- Copied or adapted code keeps its original copyright and licence notices,
  names its source in the file header, and gets a row in the table at the end
  of this file in the same commit.
- Projects earlier kept at arm's length because ForgeCAD was closed (Pliable,
  SolveSpace, KodaCAD, DeclaraCAD, PyQt) can now be used under these rules.
  Check the exact licence version of the specific repository first.
- Distributing ForgeCAD (installers, zips): ship LICENSE, NOTICE and this file,
  and the complete corresponding source of the version shipped (the GitHub
  repository at that tag satisfies this). AGPL section 13: anyone who runs a
  modified ForgeCAD for users over a network must offer those users its source.

## Current runtime dependencies

| Component | Licence | Notes |
|---|---|---|
| OCCT 7.9 (via cadquery-ocp) | LGPL-2.1 with Open CASCADE exception | Ship as separate shared libraries (not statically linked); include licence text; provide or offer the OCCT source; let users replace it. |
| cadquery-ocp (OCP bindings) | Apache-2.0 | Include licence and NOTICE. |
| PySide6 / Qt 6 | LGPL-3.0 | Ship Qt as separate shared libraries; include licence texts; provide or offer the Qt/PySide source for the version shipped; allow users to replace them (a PyInstaller "one-folder" build satisfies this, a static or locked build does not). |
| NumPy | BSD-3-Clause | Include licence. |
| ezdxf (DXF read/write; pulls in pyparsing MIT, typing_extensions PSF, fonttools MIT) | MIT | Include licence texts. Checked 2026-12-27. |
| cryptography (opening McMaster-Carr .pfx client certificates; pulls in cffi MIT, pycparser BSD-3) | Apache-2.0 OR BSD-3-Clause | Include licence text. Checked 2026-12-28. |
| rhino3dm (McNeel's openNURBS bindings; Rhino .3dm read/write; no further dependencies) | MIT | Include licence text. Checked 2026-12-27 (wheel metadata: MIT). |
| Python | PSF | Include licence. |
| py-slvs (SolveSpace's constraint solver; optional) | GPL-3.0 | Compatible with ForgeCAD's AGPL-3.0. Used only when ForgeCAD's own solver fails, and only if installed; its results are checked against ForgeCAD's equations. Ship its licence text with builds that include it. Checked 2026-12-27. |

## Optional external tools (not bundled, run as separate programs)

| Tool | Licence | How ForgeCAD uses it |
|---|---|---|
| cadmpeg | Apache-2.0 | If the user installs it, ForgeCAD runs it to convert native CAD files (Solid Edge, SolidWorks, ...) to STEP, then imports the STEP. Not linked or shipped; if it is ever bundled, include its licence and NOTICE. |

## Copied or adapted third-party code

Add a row here in the same commit as the copied code.

| File(s) in ForgeCAD | Source | Licence | Notes |
|---|---|---|---|
| forgecad/kernel/occt_pliable.py | Pliable, core/src/pliable/pushpull_upto.py, pushpull_curved.py and pushpull.py (_curved_prism), commit 0b5429c (https://github.com/DesignWeaver3D/Pliable) | AGPL-3.0-or-later | Push/pull up to a flat or curved face; push/pull of curved faces. Adapted to OCCT 7.9; reverse (remove) case and stricter volume checks added. |
| forgecad/kernel/occt_features.py | Pliable, core/src/pliable/holes.py, splitwalls.py, feature_finder.py, hole_rebuild.py and (reduced) topology.py, commit 0b5429c | AGPL-3.0-or-later | Hole and round-boss recognition and hole rebuilding without history. Joined into one file; Hole wall record simplified; copy-cutter and selection helpers left out. |
| forgecad/kernel/occt_sheet.py (unrolling scheme, _shared) | Pliable, core/src/pliable/unwrap_unrolling.py (_strip_unrolling, _shared), commit 0b5429c | AGPL-3.0-or-later | ForgeCAD adds the sheet side search, branched (tree) unfolding, thickness and inner radii, neutral-layer (K-factor) unrolling, outline mapping, bend lines and the exact volume check. |
| forgecad/kernel/occt_stretch/ (all but _shim.py), _shim.py | Pliable, core/src/pliable/stretch/ (all but gizmo.py); shim from validity.py, opserrors.py, ops.py, volume.py, measure.py; commit 0b5429c | AGPL-3.0-or-later | Stretch. Imports redirected to the shim; OCCT 8 collection types replaced by OCCT 7.9 equivalents; the tool's run logic rewritten as OcctKernel.stretch. |
| forgecad/kernel/occt_rounds.py | Pliable, core/src/pliable/shared/roundchain.py, shared/faces.py (_rebuild_round), tools/resize_chamfer.py (_sides), commit 0b5429c | AGPL-3.0-or-later | Fillet and chamfer resizing; merged into one function, Pliable Topology replaced. |
| forgecad/kernel/occt_voids.py | Pliable, core/src/pliable/voids.py, void_stretch.py, commit 0b5429c | AGPL-3.0-or-later | Finding and rebuilding straight-walled cuts; rebuild split into filler and cut for ForgeCAD's checked Booleans. |
| forgecad/kernel/occt_relations.py | Pliable, core/src/pliable/relations.py (without the edge-chain helpers), symmetric.py, opsgeom.py (planar_normal), commit 0b5429c | AGPL-3.0-or-later | Related faces and symmetric push/pull counterparts. |
| forgecad/kernel/occt_threads.py | Pliable, core/src/pliable/shared/helix.py, tools/helical_sweep.py, tools/thread_hole.py, hole_bore.py, commit 0b5429c | AGPL-3.0-or-later | Helical sweeps and threads; tool classes turned into functions; Pappus volume check added. |
| forgecad/kernel/occt_measure.py | Pliable, core/src/pliable/measure.py, measurebody.py, commit 0b5429c | AGPL-3.0-or-later | Measurement rows (dimension drawing data left out). |
| forgecad/kernel/occt_samesurface.py | Pliable, core/src/pliable/samesurface.py and mergelimits.py, commit 0b5429c | AGPL-3.0-or-later | Joins faces of one surface that OCCT's own merge leaves split. |
| forgecad/kernel/occt_3dm.py | Pliable, core/src/pliable/files3dm.py (import half), commit 0b5429c | AGPL-3.0-or-later | Adapted to rhino3dm 9, unit scaling and closed shells made solids added. |
| forgecad/sketch/slvs_backend.py (tangent and symmetric constructions) | Pliable, core/src/pliable/sketch/solver.py, commit 0b5429c | AGPL-3.0-or-later | Same constructions, rewritten for ForgeCAD's sketch model. |

This file records engineering policy, not legal advice. Before selling or
distributing ForgeCAD, have the final dependency list and packaging reviewed.
