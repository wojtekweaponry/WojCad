# OCCT and CAD resources

Reading list for ForgeCAD development. Use these for understanding and ideas.
Copy code only from licence-compatible sources (LGPL, BSD, MIT, Apache) and only
after checking the licence of the specific project; never from GPL projects.

Source: CadQuery wiki "OCCT resources", plus notes on why each matters here.

## Kernel

- OCCT source: https://github.com/Open-Cascade-SAS/OCCT (LGPL-2.1 with exception).
  Ground truth when a call misbehaves. ForgeCAD uses OCCT 7.9 through the
  `cadquery-ocp` bindings; documentation for the version in use is at
  https://dev.opencascade.org (the 7.4 links on older pages are outdated).
- Draw test harness: https://github.com/Open-Cascade-SAS/OCCT/discussions/352 ,
  https://github.com/gkv311/occt-draw - reproduce kernel problems in isolation.

## Most relevant to upcoming work

- gkv311/occt-examples: https://github.com/gkv311/occt-examples - viewer embedding
  in Qt and other toolkits by OCCT's visualisation lead. Reference for
  `ui/viewport.py` and for face/edge/vertex selection.
- Mayo: https://github.com/fougue/mayo - Qt + OCCT viewer/converter; selection,
  highlighting, XDE (names/colours) handling.
- Analysis Situs: http://analysissitus.org/ and blog http://quaoar.su/blog/category/occt/
  - feature recognition, defeaturing, topological naming. Relevant to the
  direct-editing milestone and stable face/edge references.

## Blogs and examples

- https://opencascade.blogspot.com/
- https://neweopencascade.wordpress.com/
- http://opencascade.wikidot.com/start
- https://www.cnblogs.com/opencascade/
- https://unlimited3d.wordpress.com/
- https://draw.sview.ru/xde-create-nuts/ (XDE assemblies/colours)
- http://www.creativecadtechnology.com/OCC/
- https://www.youtube.com/playlist?list=PL_WFkJrQIY2iVVchOPhl77xl432jeNYfQ

## Other OCCT-based software (licences checked 2026-11-29)

| Project | Licence | Use here |
|---|---|---|
| Mayo (fougue/mayo) | BSD-2-Clause | Code may be adapted with attribution. C++/Qt viewer: selection, highlighting, XDE import/export. |
| FreeCAD | LGPL-2.1+ | Algorithms/data may be adapted (stays LGPL, marked files). See ROADMAP. |
| ESP / EGADS (acdl.mit.edu/ESP) | LGPL-2.1 | MIT aerospace parametric CAD on OCCT. Idea: attributes that propagate through Booleans, relevant to stable face/edge names. |
| SALOME / SHAPER | LGPL | Parametric modeller with OCAF-based naming; reference for topological naming. |
| CadQuery, build123d, OCP | Apache-2.0 | OCP is our binding; CadQuery/build123d show robust OCP usage. |
| Pliable (DesignWeaver3D/Pliable) | AGPL-3.0 | Ideas only, no code. Alpha direct modeler on OCP/build123d: push/pull, drag-to-fillet, "related faces" rules (coplanar, equal radius, coaxial), defeaturing; SolveSpace sketch solver. Closest existing open-source take on Solid Edge-style direct editing. |
| DeclaraCAD | GPL-3.0 | Ideas only, no code. |
| cadmpeg (cadmpeg/cadmpeg) | Apache-2.0 | Rust CLI that reads native CAD files (Solid Edge .par/.psm/.asm at its "L2 geometry" level as of 2026-11-29; SolidWorks, Inventor, CATIA L3) and converts to STEP. Candidate route for legacy Solid Edge parts without Solid Edge: run as a separate tool, then import + heal. Test on real files. |
| brepjs (andymai/brepjs) | Apache-2.0 | TypeScript OCCT library aimed at AI agents writing parts; ideas for the AI command API. |
| vcad (muni-works/vcad) | Apache-2.0 | Mac CAD on its own Rust BRep kernel with an AI agent; ideas for AI-assisted modeling. |
| node-occ | MIT | Node.js OCCT bindings; not needed (we use OCP). |
| stltostp | BSD with advertising clause | STL to STEP faceted conversion; the advertising clause is awkward for a product, and OCCT can do this directly, so not needed. |
| BREP.io (legacy) | MIT | Deprecated browser mesh CAD; successor is a separate Rust project. Not relevant. |
| KodaCAD | GPL-3.0 | Ideas only, no code (PyQt + pythonocc CAD, similar architecture). |
| Bitbybit (OCCT in WebAssembly) | - | Web/browser; not relevant to a local desktop app. |

Independent checking: Open Cascade's free CAD Assistant viewer/converter
(https://www.opencascade.com/products/cad-assistant/) is a good second
opinion on exported STEP/IGES files.
