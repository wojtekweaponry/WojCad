# Working on ForgeCAD

ForgeCAD is a locally running parametric mechanical CAD application: Python,
OCCT through the OCP bindings (`cadquery-ocp`), and PySide6. Read
`docs/ARCHITECTURE.md` before changing structure, and `ROADMAP.md` for what
comes next.

## Verification status

CI (`.github/workflows/tests.yml`) runs every test on Windows and Linux with
real OCCT and Qt and publishes logs to the `ci-results-Windows` /
`ci-results-Linux` branches (fetch them with git to read failures). The one
thing CI cannot check is the interactive 3D viewport (`ui/viewport.py`):
rendering, mouse navigation, standard views. Check that by hand on a real
screen and record the result in CHANGELOG.md.

On a new machine: `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1`
(Linux: `bash scripts/setup_linux.sh`)
(or create .venv, `pip install -r requirements.txt`, `python -m pytest -q`;
no test may be skipped), then `python -m forgecad` and work through
"Verifying" in README.md.

If the viewport fails, likely spots: the native window handle passed to
`WNT_Window`, `Graphic3d_Camera` projection enum spelling, grid API.
References: gkv311/occt-examples and Mayo (see docs/RESOURCES.md).

## Rules

- Geometry correctness over appearance. Every kernel operation validates its
  result (`BRepCheck_Analyzer` plus analytic cross-checks where possible) and
  raises `KernelError` rather than return a shape it cannot vouch for.
- Only `kernel/occt_kernel.py`, `kernel/occt_*` modules and packages (OCCT
  algorithms ported from other projects, called only by `occt_kernel.py`) and
  `ui/viewport.py` import OCP.
- The UI never mutates a document directly; every change is a `Command`
  executed through `Session.execute` (validated, logged, undoable).
- Exports are verified by reading the written file back.
- Never claim a feature works unless it is implemented and tested. CHANGELOG
  separates "tested" from "written, not yet executed".
- **ForgeCAD is open source under AGPL-3.0-or-later** (decision 2026-12-27,
  replacing the earlier closed-source decision; see LICENSE, NOTICE and
  docs/THIRD_PARTY.md). Dependencies and copied code must be AGPL-3.0
  compatible: MIT, BSD, Apache-2.0, LGPL, GPL-3.0(-or-later), AGPL-3.0 are
  fine; GPL-2.0-only, non-commercial, SSPL and proprietary are not. Code from
  Pliable (AGPL-3.0), SolveSpace, KodaCAD, DeclaraCAD (GPL-3.0) may be used:
  keep its copyright notices, say where it came from in the file header, and
  add a row to docs/THIRD_PARTY.md in the same commit. Check and record every
  new dependency there first. New source files start with
  `# SPDX-License-Identifier: AGPL-3.0-or-later`.
- User-facing errors are plain sentences, never tracebacks; unexpected
  exceptions are logged to the user data folder.

## Commands

```
python -m pytest -q                         # all tests
python -m pytest -q tests/test_occt_kernel.py   # real-kernel tests only
python scripts/verify_milestone1.py out     # headless end-to-end on OCCT
python -m forgecad                          # the application
python -m forgecad.tools.batch_export SRC OUT --format step
python -m forgecad.tools.run_commands script.json out.fcad   # JSON command scripts
python -m forgecad.tools.make_examples examples             # example part, drawing, assembly, G-code
```

## Adding a modeling feature

Subclass `Feature` (features/), `@register_feature`, add kernel operations to
`GeometryKernel` + `OcctKernel` + `tests/fakes.py`, add a `Command`, add tests
on both the fake and the real kernel, add a menu action. Commit one feature
per commit with its tests.
