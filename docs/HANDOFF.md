# ForgeCAD handoff (for a fresh working session)

State on 2026-12-28, night: `main` at the mate-limits commit, pushed to
github.com/wojtekweaponry/WojCad. 497 tests; CI green on Windows and Linux for the commit before it
(check the CI branches for the last one). Release 0.11.0 is out (version in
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
- 3D roughing (`cam/roughing.py`, File > Export 3D Roughing G-code): ramp / helix entry, runs
  linked at a level, rest machining (`rough(..., after=(tool, settings))`, `Stock`).
- Broken-out sections in drawings (`breakout_view` kernel op; `DraftSession.add_breakout` /
  `remove_breakouts`; stored on the view as `ref["breakouts"]`; Drawing tab > Broken-out).

- Assembly couplings (`Assembly.couple` / `apply_couplings`, `couplings` in the .fcasm:
  gear, rack, screw, cam), the signed `turn` mate (`face_b2` is the axis on b), mate limits
  (`Mate.limits`, `Assembly.set_limits`, reported by `solve` and `sweep`).
- Example files: `python -m forgecad.tools.make_examples examples` (setup scripts run it).

- STL spheres and rings (`occt_meshfeat.py`: `_curved`, `_fit_sphere`, `_fit_torus`, `_via_shell`,
  ball-nosed holes as `Stack` with `nose`). Rounds on circular edges of bosses/holes are found
  but `blocked` (left as facets, reported): exact booleans against facets are degenerate and
  the shell method gave invalid solids for tori. The way forward is one revolved profile
  (cylinder + arcs) per boss/hole, cut or fused through the oversize route.

## Waiting on the user (do not guess)

- Hand checks on a real screen: 3D viewport, picking, drag handles, drawing-editor clicks,
  the Claude panel with a real API key, McMaster with real access (README, "Verifying").
- Code-signing decision for the Windows installer.

## Next, in order

1. STL: rounds on circular edges (revolved profile per boss/hole, see above).
2. Drawings: revolved sections; auxiliary views turned to their edge.
3. Assemblies: path couplings.
4. CAM: waterline passes; router mode for 2D profiles.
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
- `DraftSession.change` puts back copies of the sheets when a change is refused, and undo does
  the same: fetch sheets and views again from `ds.drawing` afterwards (old objects are stale).
- Fonts differ by platform: test text geometry by area ratios, not by subpath counts.
