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

## Other OCCT-based software (ideas only; check licences)

Bindings: pythonocc-core, PyOCCT, OCP (used here).
Applications: FreeCAD (LGPL), SALOME, TiGL, NaroCAD, insightcae, ESP
(https://acdl.mit.edu/ESP), declaracad, kodacad, CadQuery / build123d (Apache-2.0).
