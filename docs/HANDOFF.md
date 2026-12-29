# ForgeCAD handoff (for a fresh working session)

State on 2026-12-28, end of day: `main` at 344a668, pushed to github.com/wojtekweaponry/WojCad.
CI green on Windows and Linux (484 tests). Release 0.11.0 is out (version in
`forgecad/__init__.py`); everything after it is under "Unreleased" in CHANGELOG.md.

## Start here

1. Clone or attach `wojtekweaponry/WojCad`; read `CLAUDE.md`, `docs/ARCHITECTURE.md`, `ROADMAP.md`.
2. `pip install -r requirements.txt` (new: `cryptography`), then
   `QT_QPA_PLATFORM=offscreen python -m pytest -q` (no test may be skipped).
3. CI results: `git fetch origin ci-results-Linux ci-results-Windows` and read `summary.txt`
   and `pytest.txt` on those branches.

## Done since 0.11.0 (all tested, on CI)

- Thread tables (`core/threads.py`): metric coarse/fine, UNC, UNF; Thread Hole takes all.
- External threads (`thread_shaft` kernel op, feature, command, Selection menu).
- Screws/bolts/nuts from tables (`core/fasteners.py`, `create_fastener` composite command:
  one undo step, recomputes between sub-steps).
- Inch sizes in the Hole tool (`hole_standards.INCH`).
- Insert Part (`insert_part`) and Boolean `keep_tools`.
- Tapered helix (`taper` on helical sweep).
- Text engrave/emboss (`core/text_outline.py` via Qt fonts; `text` feature). Refuses
  with "No usable font" when Qt has no fonts (headless Windows CI).
- McMaster-Carr by part number (`exchange/mcmaster.py`; tested only against a local
  stand-in of their documented API; the user needs approved API access).
- 3D roughing (`cam/roughing.py`, File > Export 3D Roughing G-code).

## Waiting on the user (do not guess)

- Hand checks on a real screen: 3D viewport, picking, drag handles, drawing-editor clicks,
  the Claude panel with a real API key, McMaster with real access (README, "Verifying").
- Code-signing decision for the Windows installer.

## Next, in order

1. Broken-out sections in drawings.
2. Assembly couplings: gear and cam links (motion study drives one mate today:
   `assembly/motion.py`).
3. STL import: rebuild spheres and tori as true geometry.
4. Roughing: ramped / helical entry instead of straight plunges; rest machining.
5. Keep ROADMAP.md (and the project copy) in step with the above.

## Rules and gotchas learned

- Commit as Claude with the session trailer lines; one feature per commit with tests.
- Pushing tags is refused by the session proxy (403): do not work around it (v0.10.0 and
  v0.11.0 tags exist only locally in the old session).
- Never commit the user's part files (Arkto IGES/PDFs etc.); keep them out of the repo.
- GUI tests: set `document.dirty = False` before `close()`/`new_document()` or a modal
  prompt hangs offscreen; patch QMessageBox warning/critical to fail.
- Face rules: axis normals are unsigned (`"normal": "Z"`); thread flank faces have no
  rule (selector_for raises).
- Fonts differ by platform: test text geometry by area ratios, not by subpath counts.
