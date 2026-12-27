# Third-party components and licence obligations

ForgeCAD is closed-source (see LICENSE). Every dependency must permit use in
proprietary software. Decision recorded 2026-11-29.

## Allowed and forbidden licences

- Allowed: MIT, BSD, Apache-2.0, ISC, zlib, PSF, and LGPL **used as separate,
  replaceable libraries**.
- Forbidden: GPL, AGPL, SSPL, and any "non-commercial" licence - as
  dependencies, and as code copied, translated or closely adapted into
  ForgeCAD. Examples: PyQt (GPL), SolveSpace (GPL), Pliable (AGPL),
  KodaCAD and DeclaraCAD (GPL).
- Ideas, algorithms described in papers or docs, and standard engineering data
  are fine from any source; do not translate GPL/AGPL code line by line.
- LGPL source (e.g. FreeCAD's planegcs): only as a separately built library or
  a clearly separate module that stays LGPL, with its source offered, so the
  rest of ForgeCAD can remain closed. Record it in the table below first.

## Current runtime dependencies

| Component | Licence | Obligations when distributing ForgeCAD |
|---|---|---|
| OCCT 7.9 (via cadquery-ocp) | LGPL-2.1 with Open CASCADE exception | Ship as separate shared libraries (not statically linked); include licence text; provide or offer the OCCT source; let users replace it. |
| cadquery-ocp (OCP bindings) | Apache-2.0 | Include licence and NOTICE. |
| PySide6 / Qt 6 | LGPL-3.0 | Ship Qt as separate shared libraries; include licence texts; provide or offer the Qt/PySide source for the version shipped; allow users to replace them (a PyInstaller "one-folder" build satisfies this, a static or locked build does not). |
| NumPy | BSD-3-Clause | Include licence. |
| ezdxf (DXF read/write; pulls in pyparsing MIT, typing_extensions PSF, fonttools MIT) | MIT | Include licence texts. Checked 2026-12-27. |
| Python | PSF | Include licence. |

## Optional external tools (not bundled, run as separate programs)

| Tool | Licence | How ForgeCAD uses it |
|---|---|---|
| cadmpeg | Apache-2.0 | If the user installs it, ForgeCAD runs it to convert native CAD files (Solid Edge, SolidWorks, ...) to STEP, then imports the STEP. Not linked or shipped; if it is ever bundled, include its licence and NOTICE. |

## Copied or adapted third-party code

None. Add a row here before adding any.

| File(s) in ForgeCAD | Source | Licence | Notes |
|---|---|---|---|

This file records engineering policy, not legal advice. Before selling or
distributing ForgeCAD, have the final dependency list and packaging reviewed.
