# Contributing to ForgeCAD

Thanks for helping. ForgeCAD is a parametric mechanical CAD program for
making real parts, so the bar is: **geometry you can trust**. A feature that
sometimes produces a wrong solid, drawing or toolpath is worse than a missing
feature.

## Getting set up

```bash
git clone https://github.com/wojtekweaponry/WojCad.git forgecad
cd forgecad
bash scripts/setup_linux.sh          # Windows: powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
python -m pytest -q                   # every test must pass, none skipped
python -m forgecad
```

Read `docs/ARCHITECTURE.md` before changing structure, and `ROADMAP.md` for
what is planned. Good first issues are labelled `good first issue`.

## How changes are made

- **One feature or fix per pull request, with its tests.** CI runs every test
  on Windows and Linux with the real OCCT kernel and Qt.
- **Every kernel operation checks its result** (`BRepCheck_Analyzer` plus an
  analytic cross-check, such as exact volume, where possible) and raises
  `KernelError` rather than return a shape it cannot vouch for.
- **Every export is verified by reading the written file back.**
- **Only `kernel/occt_kernel.py`, `kernel/occt_*` modules and packages (ported
  OCCT algorithms) and `ui/viewport.py` import OCP.**
- **The UI never changes a document directly**: every change is a `Command`
  run through `Session.execute` (validated, logged, undoable).
- **Errors shown to users are plain sentences**, never tracebacks.
- **Be honest in CHANGELOG.md**: list a feature as working only when it is
  implemented and tested; say what was not checked (for example, anything
  that needs a real screen).
- Adding a modeling feature: subclass `Feature` (features/), add kernel
  operations to `GeometryKernel`, `OcctKernel` and `tests/fakes.py`, add a
  `Command`, tests on both kernels, and a menu action. See CLAUDE.md.

Things CI cannot check, such as the interactive 3D viewport, need a manual
test on a real screen; describe what you tried in the pull request.

## Licence of contributions

ForgeCAD is licensed under the GNU AGPL, version 3 or later. By submitting a
contribution you agree that it is licensed under the same terms. Please sign
off your commits (`git commit -s`) to certify the
[Developer Certificate of Origin](https://developercertificate.org/): that
you wrote the change or otherwise have the right to submit it under this
licence.

Code from other projects is welcome when its licence is compatible
(MIT, BSD, Apache-2.0, LGPL, GPL-3.0, AGPL-3.0; **not** GPL-2.0-only or
unlicensed code). Keep its copyright notice, name the source in the file
header, and add a row to `docs/THIRD_PARTY.md` in the same commit. New
dependencies are recorded there before they are added.

## Reporting bugs

Use the bug report template. The most useful reports include the `.fcad`
file (or a STEP file) that shows the problem, what you expected, and the log
file (`%APPDATA%\ForgeCAD\forgecad.log` on Windows,
`~/.local/state/ForgeCAD/` on Linux).

## Conduct

Be kind and constructive; see CODE_OF_CONDUCT.md.
