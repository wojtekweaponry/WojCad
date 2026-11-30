# Working on ForgeCAD

ForgeCAD is a locally running parametric mechanical CAD application: Python,
OCCT through the OCP bindings (`cadquery-ocp`), and PySide6. Read
`docs/ARCHITECTURE.md` before changing structure, and `ROADMAP.md` for what
comes next.

## First thing on a new machine

The OCCT adapter (`forgecad/kernel/occt_kernel.py`) and the Qt UI
(`forgecad/ui/`) were written without OCCT or Qt available, so their tests had
never run before the first Windows session. Until the items below are
confirmed, treat that code as unverified:

1. `python -m venv .venv`, activate, `pip install -r requirements.txt`
2. `python -m pytest -q` - **no test may be skipped**; a skip means a library
   did not import. Fix failures in the code, not by loosening tests.
3. `python scripts/verify_milestone1.py out` - all steps PASS.
4. `python -m forgecad` - work through "Verifying" in README.md by hand,
   especially the 3D viewport (`ui/viewport.py`, the least-proven module).
5. Record results in CHANGELOG.md, moving items from "written, not yet
   executed" to "tested", and commit.

Likely trouble spots if something fails: OCP enum spellings
(`Graphic3d_Camera` projection), `StlAPI_Writer.ASCIIMode`, the
`IGESControl_Writer` constructor, `GC_MakeArcOfCircle(...).Value()`,
`BRep_Tool.IsClosed_s`, `TopoDS.Shell_s`, and the native window handle
passed to `WNT_Window`.

## Rules

- Geometry correctness over appearance. Every kernel operation validates its
  result (`BRepCheck_Analyzer` plus analytic cross-checks where possible) and
  raises `KernelError` rather than return a shape it cannot vouch for.
- Only `kernel/occt_kernel.py` and `ui/viewport.py` import OCP.
- The UI never mutates a document directly; every change is a `Command`
  executed through `Session.execute` (validated, logged, undoable).
- Exports are verified by reading the written file back.
- Never claim a feature works unless it is implemented and tested. CHANGELOG
  separates "tested" from "written, not yet executed".
- No GPL code or dependencies (PyQt, SolveSpace's solver). LGPL/BSD/MIT/Apache only.
  FreeCAD is LGPL-2.1-or-later: its algorithms and data may be studied and
  adapted. Code copied or translated from it stays LGPL - keep it in clearly
  marked files with attribution and record it in docs/THIRD_PARTY.md. Check the
  licence of each FreeCAD module/addon individually; some differ.
- User-facing errors are plain sentences, never tracebacks; unexpected
  exceptions are logged to the user data folder.

## Commands

```
python -m pytest -q                         # all tests
python -m pytest -q tests/test_occt_kernel.py   # real-kernel tests only
python scripts/verify_milestone1.py out     # headless end-to-end on OCCT
python -m forgecad                          # the application
python -m forgecad.tools.batch_export SRC OUT --format step
```

## Adding a modeling feature

Subclass `Feature` (features/), `@register_feature`, add kernel operations to
`GeometryKernel` + `OcctKernel` + `tests/fakes.py`, add a `Command`, add tests
on both the fake and the real kernel, add a menu action. Commit one feature
per commit with its tests.
