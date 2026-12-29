# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Drawings: views from the part, snapped dimensions, callouts, re-attachment after a
part edit, and PDF / DXF output read back."""
import math
import os

import pytest

from forgecad.document.session import Session
from forgecad.drafting.curves import recognise
from forgecad.drafting.model import DrawingError, fmt, label, load_drawing, save_drawing, to_paper
from forgecad.drafting.session import DraftSession, drawing_for_part

INCH = 25.4


def _plate(kernel, path, width=2 * INCH, depth=INCH, height=0.5 * INCH, holes=True):
    s = Session(kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0,
                    "x2": width, "y2": depth})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": height})["feature_id"]
    if holes:
        top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": height})["feature_id"]
        for x in (0.4 * INCH, width - 0.4 * INCH):
            s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": x, "cy": depth / 2, "radius": 1.0})
        s.execute_dict({"command": "create_hole", "sketch_id": top, "target": body, "size": "M4"})
    s.save(str(path))
    return s


def test_views_dimensions_callouts_and_output_on_occt(occt_kernel, tmp_path):
    _plate(occt_kernel, tmp_path / "plate.fcad")
    ds = drawing_for_part(occt_kernel, str(tmp_path / "plate.fcad"), str(tmp_path / "plate.fcdrw"))
    # one view per sheet, every orthographic sheet at one standard scale
    orients = [s.views[0].orient for s in ds.drawing.sheets]
    assert orients == ["front", "top", "right", "iso"]
    scales = {s.views[0].scale for s in ds.drawing.sheets if s.views[0].orient != "iso"}
    assert len(scales) == 1 and scales.pop() in (5, 10)
    front = ds.drawing.sheets[0]
    v = front.views[0]
    # width: snap to the two lower corners (clicks a little off still snap)
    a = ds.add_dimension(front, to_paper(v, 0.05, 0.0), to_paper(v, 2 * INCH, 0.05), (to_paper(v, INCH, 0)[0],
                                                                                      to_paper(v, 0, -6)[1]))
    assert a["orient"] == "horizontal" and label(ds.drawing, a) == ["2.000"]
    h = ds.add_dimension(front, to_paper(v, 2 * INCH, 0), to_paper(v, 2 * INCH, 0.5 * INCH),
                         (to_paper(v, 2 * INCH + 8, 0)[0], to_paper(v, 0, 6)[1]))
    assert h["orient"] == "vertical" and label(ds.drawing, h) == [".500"]
    with pytest.raises(DrawingError):
        ds.add_dimension(front, to_paper(v, 30, 30), to_paper(v, 2 * INCH, 0), to_paper(v, 0, -10))
    iso = ds.drawing.sheets[3]
    corners = [p for p in ds.geoms[iso.views[0].id].points if p[2] == "end"][:2]
    with pytest.raises(DrawingError, match="isometric"):
        ds.add_dimension(iso, to_paper(iso.views[0], *corners[0][:2]), to_paper(iso.views[0], *corners[1][:2]),
                         (100, 100))
    # holes from the top: callout knows they go through, and counts them
    top = ds.drawing.sheets[1]
    added = ds.callout_holes(top)
    assert len(added) == 1 and label(ds.drawing, added[0]) == ["2X Ø .177 THRU"]
    tv = top.views[0]
    cx, cy, r, _ = ds.geoms[tv.id].circles[0]
    tapped = ds.add_circle_note(top, "hole", to_paper(tv, cx + r, cy), to_paper(tv, cx, cy + 15), "8-32 UNC")
    assert label(ds.drawing, tapped)[0] == "2X 8-32 UNC THRU"
    rad = ds.add_circle_note(top, "radius", to_paper(tv, cx, cy - r), to_paper(tv, cx - 10, cy - 10))
    assert label(ds.drawing, rad) == [f"R {fmt(ds.drawing, r)}"]
    note = ds.add_note(top, "BREAK ALL SHARP EDGES", (150, 80))
    balloon = ds.add_note(top, "", (60, 300), leader=to_paper(tv, 0, 0), balloon=True)
    assert balloon["text"] == "1" and balloon["leader_free"] is False
    # undo and redo
    ds.delete_annotation(note["id"])
    assert ds.undo() and any(x["id"] == note["id"] for x in ds.drawing.sheets[1].annotations)
    assert ds.redo() and not any(x["id"] == note["id"] for x in ds.drawing.sheets[1].annotations)
    ds.set_title(drawn_by="J. Smith", drawing_number="FC-001", revision="A",
                 revisions=[["A", "Initial release", "12/28/26", "WS"]])
    assert ds.weight_text().endswith(" lb")
    # files: the drawing round-trips; PDF has a page per sheet at D size; DXF per sheet
    save_drawing(ds.drawing, str(tmp_path / "plate.fcdrw"))
    again = DraftSession(occt_kernel, load_drawing(str(tmp_path / "plate.fcdrw")))
    assert again.detached == 0 and label(again.drawing, again.drawing.sheets[0].annotations[0]) == ["2.000"]
    from forgecad.drafting.export import export_dxf, export_pdf
    pdf = export_pdf(again, str(tmp_path / "plate.pdf"))
    assert pdf["pages"] == 4 and pdf["sizes"] == ["D"] * 4
    dxf = export_dxf(again, str(tmp_path / "plate.dxf"))
    assert [os.path.basename(f) for f in dxf["files"]] == [f"plate_sheet{i}.dxf" for i in range(1, 5)]
    import ezdxf
    msp = ezdxf.readfile(dxf["files"][0]).modelspace()
    assert len(msp.query("DIMENSION")) == 2


def test_dimensions_follow_the_part_on_occt(occt_kernel, tmp_path):
    s = _plate(occt_kernel, tmp_path / "p.fcad", holes=False)
    ds = drawing_for_part(occt_kernel, str(tmp_path / "p.fcad"), str(tmp_path / "p.fcdrw"), orients=("front",))
    sheet = ds.drawing.sheets[0]
    v = sheet.views[0]
    ann = ds.add_dimension(sheet, to_paper(v, 0, 0.5 * INCH), to_paper(v, 0, 0), to_paper(v, -8, 5))
    assert label(ds.drawing, ann) == [".500"]
    width = ds.add_dimension(sheet, to_paper(v, 0, 0), to_paper(v, 2 * INCH, 0), to_paper(v, 20, -8))
    save_drawing(ds.drawing, str(tmp_path / "p.fcdrw"))
    # the part gets taller: the height dimension follows; the width is untouched
    extrude = next(f for f in s.document.features if f.type_name == "extrude")
    s.execute_dict({"command": "set_feature_params", "feature_id": extrude.id, "params": {"distance": 0.75 * INCH}})
    s.save()
    again = DraftSession(occt_kernel, load_drawing(str(tmp_path / "p.fcdrw")))
    anns = {a["id"]: a for a in again.drawing.sheets[0].annotations}
    assert label(again.drawing, anns[ann["id"]]) == [".750"]
    assert label(again.drawing, anns[width["id"]]) == ["2.000"]
    assert again.detached == 0


def test_spline_circles_are_recognised():
    """Splines that are really circles (IGES from other CAD) become circles and arcs."""
    full = [(10 + 3 * math.cos(t), 5 + 3 * math.sin(t)) for t in [i * 2 * math.pi / 40 for i in range(41)]]
    half1 = [(3 * math.cos(t), 3 * math.sin(t)) for t in [i * math.pi / 20 for i in range(21)]]
    half2 = [(3 * math.cos(t), 3 * math.sin(t)) for t in [math.pi + i * math.pi / 20 for i in range(21)]]
    straight = [(0, 0), (1, 1e-5), (2, 0), (3, 0)]
    wobbly = [(0, 0), (1, 0.5), (2, -0.5), (3, 0.4), (4, 0)]
    back_and_forth = [(0, 0), (1, 0.01), (2, 0), (1, -0.01), (0, 0)]
    out = recognise([("poly", full), ("poly", half1), ("poly", half2), ("poly", straight), ("poly", wobbly),
                     ("poly", back_and_forth)])
    kinds = sorted(e[0] for e in out)
    assert kinds == ["circle", "circle", "line", "poly", "poly"]
    c = next(e for e in out if e[0] == "circle" and abs(e[1][0] - 10) < 1e-6)
    assert c[2] == pytest.approx(3.0, abs=1e-9)


def test_inch_and_mm_formatting(fake_kernel):
    from forgecad.drafting.model import Drawing, Style
    d = Drawing("x.fcad")
    d.style = Style("inch", 3, False)
    assert fmt(d, 8.128) == ".320" and fmt(d, 27.5082) == "1.083"
    d.style = Style("mm", 2, True)
    assert fmt(d, 0.5) == "0.50"


def test_drawing_editor_in_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    _plate(occt_kernel, tmp_path / "plate.fcad")
    win = MainWindow(occt_kernel, use_3d_viewport=False)
    win.resize(1400, 900)
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.open_document(str(tmp_path / "plate.fcad"))
    assert not win.act_dwg_pdf.isEnabled()
    win.new_drawing(values={"orients": ["front", "top", "iso"], "layout": "separate", "size": "B", "units": "inch"})
    ed = win.drawing_editor
    assert win.stack.currentWidget() is ed and ed.tabs.count() == 3 and win.act_dwg_pdf.isEnabled()
    canvas = ed.canvas
    canvas.resize(1200, 700)
    sheet = canvas.sheet
    v = sheet.views[0]
    # smart dimension by clicks: two corners, then below the part -> horizontal 2.000
    canvas.set_tool("dimension")
    canvas.click(*to_paper(v, 0.02, 0.01))
    canvas.click(*to_paper(v, 2 * INCH - 0.02, 0.0))
    canvas.hover(*to_paper(v, INCH, -6))
    assert canvas._preview["orient"] == "horizontal"
    canvas.click(*to_paper(v, INCH, -6))
    dims = [a for a in sheet.annotations if a["type"] == "linear"]
    assert len(dims) == 1 and label(win.draft.drawing, dims[0]) == ["2.000"]
    # tolerance tools by clicks: datum on the bottom, a flatness frame and a finish on the top,
    # ordinates from the left corner, a centre line between top and bottom
    H = 0.5 * INCH
    canvas.set_tool("datum")
    canvas.click(*to_paper(v, INCH, 0.0))
    canvas.click(*to_paper(v, INCH, -8))
    canvas.ask_fcf = lambda current=None: {"symbol": "parallelism", "tolerance": ".002", "datums": ["A"], "leader": True}
    canvas.set_tool("fcf")
    canvas.click(*to_paper(v, 0.5 * INCH, H))
    canvas.click(*to_paper(v, 0.5 * INCH, H + 8))
    canvas.ask_text = lambda title, current="": current
    canvas.set_tool("finish")
    canvas.click(*to_paper(v, 1.5 * INCH, H))
    canvas.set_tool("ordinate_x")
    canvas.click(*to_paper(v, 0.0, 0.0))
    canvas.click(*to_paper(v, 2 * INCH, 0.0))
    canvas.set_tool("centerline")
    canvas.click(*to_paper(v, 1.2 * INCH, 0.0))
    canvas.click(*to_paper(v, 1.2 * INCH, H))
    kinds = {a["type"]: a for a in sheet.annotations}
    assert {"datum", "fcf", "finish", "ordinate", "centerline"} <= set(kinds)
    assert label(win.draft.drawing, kinds["fcf"]) == [".002", "A"] and kinds["finish"]["text"] == "Ra 63"
    assert label(win.draft.drawing, kinds["ordinate"]) == ["0", "2.000"]
    canvas.set_tool("select")                        # drag the ordinate values to a new row
    canvas.click(*to_paper(v, 0.0, 0.0))
    assert canvas.selected == kinds["ordinate"]["id"]
    canvas.drag(to_paper(v, 0.0, 0.0), (0.0, to_paper(v, 0.0, -20)[1]))
    assert win.draft.find(kinds["ordinate"]["id"])[1]["level"] == pytest.approx(to_paper(v, 0.0, -20)[1])
    canvas.grab()                                    # paints with every symbol on the sheet
    # an offset section by clicks: corners, a double-click on the last, then where it goes
    canvas.set_tool("offset_section")
    for x, y in ((-0.2 * INCH, 0.1 * INCH), (INCH, 0.1 * INCH), (INCH, 0.3 * INCH)):
        canvas.click(*to_paper(v, x, y))
    last = to_paper(v, 2.2 * INCH, 0.3 * INCH)
    canvas.click(*last)
    canvas.click(*last, double=True)
    canvas.click(*to_paper(v, INCH, -1.5 * INCH))
    assert any(w.kind == "section" and w.ref.get("path") for w in canvas.sheet.views)
    win.drawing_undo()
    # a hole callout with a thread, on the top view's sheet
    ed.show_sheet(1)
    top = canvas.sheet
    tv = top.views[0]
    cx, cy, r, _ = win.draft.geoms[tv.id].circles[0]
    canvas.ask_thread = lambda: "8-32 UNC"
    canvas.set_tool("hole")
    canvas.click(*to_paper(tv, cx + r, cy))
    canvas.click(*to_paper(tv, cx + 10, cy + 10))
    hole = next(a for a in top.annotations if a["type"] == "hole")
    assert label(win.draft.drawing, hole)[0] == "2X 8-32 UNC THRU"
    # a note, then select it, drag it, delete it, undo
    canvas.ask_text = lambda title, current="": "DEBURR"
    canvas.set_tool("note")
    canvas.click(120.0, 60.0)
    note = next(a for a in top.annotations if a["type"] == "note")
    canvas.set_tool("select")
    canvas.click(120.0, 60.0)
    assert canvas.selected == note["id"]
    canvas.drag((120.0, 60.0), (140.0, 70.0))
    assert win.draft.find(note["id"])[1]["sheet_at"] == [140.0, 70.0]
    canvas.click(140.0, 70.0)
    assert canvas.delete_selected()
    win.drawing_undo()
    assert any(a["type"] == "note" for a in canvas.sheet.annotations)
    win.drawing_callout_holes()          # the hole size already has a callout: nothing doubled
    assert len([a for a in canvas.sheet.annotations if a["type"] == "hole"]) == 1
    # tabs: another ribbon tab shows the model, the Drawing tab the drawing again
    win.ribbon.show_page("Home")
    assert win.stack.currentWidget() is win.viewport
    win.ribbon.show_page("Drawing")
    assert win.stack.currentWidget() is ed
    win.drawing_export_pdf(str(tmp_path / "plate.pdf"))
    assert said[-1].startswith("Exported and verified plate.pdf: 3 pages")
    assert win.save_drawing() and os.path.exists(tmp_path / "plate.fcdrw")
    win.close_drawing()
    assert win.stack.currentWidget() is win.viewport and not win.act_dwg_pdf.isEnabled()
    win.open_drawing(str(tmp_path / "plate.fcdrw"))
    assert ed.tabs.count() == 3
    win.draft.dirty = False
    win.session.document.dirty = False
    win.close()


def test_make_drawing_command_line_on_occt(occt_kernel, tmp_path, capsys):
    from forgecad.tools.make_drawing import main
    _plate(occt_kernel, tmp_path / "plate.fcad")
    assert main([str(tmp_path / "plate.fcad"), str(tmp_path / "out.pdf"), "--views", "front,top",
                 "--size", "B", "--dxf", "--keep"]) == 0
    out = capsys.readouterr().out
    assert "Called out 1 hole size(s)." in out and "out.pdf: 2 pages (B, B)" in out
    assert (tmp_path / "out_sheet2.dxf").exists() and (tmp_path / "out.fcdrw").exists()
    assert main([str(tmp_path / "missing.fcad"), str(tmp_path / "x.pdf")]) == 1


def test_two_half_arcs_count_as_a_hole():
    """A hole drawn as two half arcs (one visible, one hidden) is a full circle for snapping
    and callouts; arcs that do not close are not."""
    from forgecad.drafting.model import view_geometry
    g = view_geometry([("arc", (5.0, 5.0), 2.0, 0.0, 180.0), ("arc", (20.0, 5.0), 1.0, 0.0, 90.0)],
                      [("arc", (5.0, 5.0), 2.0, 180.0, 360.0)])
    full = [c for c in g.circles if c[3]]
    assert len(full) == 1 and full[0][:3] == (5.0, 5.0, 2.0)


def test_section_detail_and_angle_on_occt(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 20.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    s.execute_dict({"command": "create_fillet", "target": body, "size": 5.0, "chamfer": True,
                    "edges": {"select": "parallel", "axis": "Z", "within": [39, -1, -1, 41, 1, 11]}})
    body = s.document.bodies()[-1].id
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": 15.0, "cy": 10.0, "radius": 1.0})
    s.execute_dict({"command": "create_hole", "sketch_id": top, "target": body, "size": "M6"})
    s.save(str(tmp_path / "p.fcad"))
    ds = drawing_for_part(occt_kernel, str(tmp_path / "p.fcad"), str(tmp_path / "p.fcdrw"), orients=("top",),
                          size="B", units="mm")
    sheet = ds.drawing.sheets[0]
    tv = sheet.views[0]
    # section A-A along the hole's centre line (y = 10), placed below the top view
    sec = ds.add_section_view(sheet, to_paper(tv, -5, 10), to_paper(tv, 45, 10), to_paper(tv, 20, -25))
    assert sec.kind == "section" and sec.ref["letter"] == "A"
    g = ds.geoms[sec.id]
    assert len(g.hatch) == 2                         # material either side of the hole
    tops = sorted({round(p[0], 3) for p in g.points if p[2] == "end" and abs(p[1] - 10) < 1e-6})
    walls = [x for x in tops if round(abs(x), 3) in (11.7, 18.3)]
    assert len(walls) == 2                           # the 6.6 mm hole's walls, true size, top up
    assert max(p[1] for p in g.points) == pytest.approx(10.0) and min(p[1] for p in g.points) == pytest.approx(0.0)
    gap = ds.add_dimension(sheet, to_paper(sec, walls[0], 10), to_paper(sec, walls[1], 10),
                           (to_paper(sec, sum(walls) / 2, 0)[0], to_paper(sec, 0, 16)[1]))
    assert label(ds.drawing, gap) == ["6.60"]
    # detail B around the hole, enlarged to twice the scale
    det = ds.add_detail_view(sheet, to_paper(tv, 15, 10), to_paper(tv, 23, 10), (300.0, 200.0))
    assert det.kind == "detail" and det.ref["letter"] == "B" and det.scale == pytest.approx(2 * tv.scale) or \
        det.scale > tv.scale
    dg = ds.geoms[det.id]
    assert any(abs(c[2] - 3.3) < 1e-6 for c in dg.circles)
    dia = ds.add_circle_note(sheet, "diameter", to_paper(det, 15 + 3.3, 10), to_paper(det, 25, 18))
    assert label(ds.drawing, dia) == ["Ø 6.60"]
    # angles in the top view: the chamfer against the end and against the long side
    ang = ds.add_angle(sheet, to_paper(tv, 37.5, 2.5), to_paper(tv, 20, 20), to_paper(tv, 30, 14))
    assert label(ds.drawing, ang) in (["45.0°"], ["135.0°"])
    square = ds.add_angle(sheet, to_paper(tv, 0, 10), to_paper(tv, 20, 20), to_paper(tv, 4, 16))
    assert label(ds.drawing, square) == ["90.0°"]
    with pytest.raises(DrawingError, match="parallel"):
        ds.add_angle(sheet, to_paper(tv, 20, 0), to_paper(tv, 20, 20), to_paper(tv, 20, 10))
    # the part changes: views made from views follow; deleting the parent takes them too
    from forgecad.drafting.export import export_dxf, export_pdf
    assert export_pdf(ds, str(tmp_path / "p.pdf"))["pages"] == 1
    files = export_dxf(ds, str(tmp_path / "p.dxf"))["files"]
    import ezdxf
    msp = ezdxf.readfile(files[0]).modelspace()
    assert len(msp.query("HATCH")) == 1 and len(msp.query("DIMENSION")) == 4
    save_drawing(ds.drawing, str(tmp_path / "p.fcdrw"))
    again = DraftSession(occt_kernel, load_drawing(str(tmp_path / "p.fcdrw")))
    assert again.detached == 0 and len(again.geoms[sec.id].hatch) == 2
    again.delete_view(tv.id)
    assert again.drawing.sheets[0].views == []


def test_assembly_drawing_parts_list_and_balloons_on_occt(occt_kernel, tmp_path):
    from forgecad.assembly import Assembly, save_assembly
    _plate(occt_kernel, tmp_path / "base.fcad", 60.0, 30.0, 10.0, holes=False)
    _plate(occt_kernel, tmp_path / "pad.fcad", 10.0, 10.0, 5.0, holes=False)
    asm = Assembly(path=str(tmp_path / "jig.fcasm"))
    asm.add("base", "base.fcad", grounded=True)
    asm.add("pad", "pad.fcad")
    asm.add("pad (2)", "pad.fcad")
    plane = lambda n, v: {"select": "plane", "normal": n, "value": v}            # noqa: E731
    for name, x in (("pad", 0.0), ("pad (2)", 50.0)):
        asm.mate("mate", name, plane("Z", 0.0), "base", plane("Z", 10.0))
        asm.mate("align", name, plane("X", 0.0 if x == 0 else 10.0), "base", plane("X", x if x == 0 else 60.0))
        asm.mate("align", name, plane("Y", 0.0), "base", plane("Y", 0.0))
    save_assembly(asm, asm.path)
    ds = drawing_for_part(occt_kernel, asm.path, str(tmp_path / "jig.fcdrw"), orients=("front", "iso"), size="B")
    rows = ds.bill_of_materials()
    assert [(r["item"], r["part"], r["qty"]) for r in rows] == [(1, "base", 1), (2, "pad", 2)]
    assert all(r["material"] for r in rows)                     # from the part files
    front = ds.drawing.sheets[0]
    assert front.views[0].hidden is False                       # assemblies without hidden lines
    pl = ds.add_parts_list(front)
    with pytest.raises(DrawingError):
        ds.add_parts_list(front)
    balloons = ds.balloon_parts(front.views[0].id)
    assert sorted(b["text"] for b in balloons) == ["1", "2"]
    # the pads sit at the base's two ends on top: their balloons point at them
    pad_balloon = next(b for b in balloons if b["text"] == "2")
    px, py = pad_balloon["leader_view_point"]
    assert py >= 10.0 - 1e-6
    from forgecad.drafting.render import parts_list_cells
    texts = [c[4] for c in parts_list_cells(ds, front, pl)]
    assert texts[:4] == ["ITEM", "PART", "QTY", "MATERIAL"] and "pad" in texts and "2" in texts
    assert ds.weight_text().endswith(" lb")
    from forgecad.drafting.export import export_dxf, export_pdf
    assert export_pdf(ds, str(tmp_path / "jig.pdf"))["pages"] == 2
    export_dxf(ds, str(tmp_path / "jig.dxf"))
    save_drawing(ds.drawing, str(tmp_path / "jig.fcdrw"))
    again = DraftSession(occt_kernel, load_drawing(str(tmp_path / "jig.fcdrw")))
    assert len(again.components) == 3 and again.detached == 0


def test_gdt_datum_finish_ordinate_and_centerline_on_occt(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 40.0, "y2": 20.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": 15.0, "cy": 10.0, "radius": 1.0})
    s.execute_dict({"command": "create_hole", "sketch_id": top, "target": body, "size": "M6"})
    s.save(str(tmp_path / "p.fcad"))
    ds = drawing_for_part(occt_kernel, str(tmp_path / "p.fcad"), str(tmp_path / "p.fcdrw"), orients=("top",),
                          size="B", units="mm")
    sheet = ds.drawing.sheets[0]
    tv = sheet.views[0]
    P = lambda x, y: to_paper(tv, x, y)                                       # noqa: E731
    datum = ds.add_datum(sheet, P(20, 0), (P(20, 0)[0], P(20, 0)[1] - 15))
    assert datum["text"] == "A" and not datum["leader_free"]
    with pytest.raises(DrawingError, match="already"):
        ds.add_datum(sheet, P(0, 10), (P(0, 10)[0] - 15, P(0, 10)[1]), letter="A")
    assert ds.add_datum(sheet, P(0, 10), (P(0, 10)[0] - 15, P(0, 10)[1]))["text"] == "B"
    with pytest.raises(DrawingError, match="datum"):
        ds.add_fcf(sheet, "position", "0.1", (300, 200))
    with pytest.raises(DrawingError, match="positive"):
        ds.add_fcf(sheet, "flatness", "-1", (300, 200))
    frame = ds.add_fcf(sheet, "position", "0.1", (P(30, 30)[0], P(30, 30)[1] + 10), leader=P(18.3, 10),
                       diameter=True, modifier="M", datums=["a", "B"])
    assert label(ds.drawing, frame) == ["Ø0.1 (M)", "A", "B"]
    flat = ds.add_fcf(sheet, "flatness", "0.02", (P(40, 25)[0] + 5, P(40, 25)[1]))
    from forgecad.drafting.symbols import characteristic, fcf_cells
    assert len(fcf_cells(flat, 3.5)) == 2 and len(fcf_cells(frame, 3.5)) == 4
    from forgecad.drafting.model import GDT
    for sym in GDT:                                   # every characteristic draws something
        assert characteristic(sym, 0, 0, 5.0)
    finish = ds.add_finish(sheet, P(20, 20.3), "Ra 1.6")
    assert finish["point"][1] == pytest.approx(20.0)
    with pytest.raises(DrawingError, match="straight edge"):
        ds.add_finish(sheet, (5.0, 5.0), "Ra 1.6")
    ords = ds.add_ordinate(sheet, P(0, 0), "x")
    ds.add_ordinate_point(ords["id"], P(15, 10))      # the hole's centre
    ds.add_ordinate_point(ords["id"], P(40, 0))
    with pytest.raises(DrawingError, match="already"):
        ds.add_ordinate_point(ords["id"], P(40, 20))
    assert label(ds.drawing, ords) == ["0", "15.00", "40.00"]
    cl = ds.add_centerline(sheet, P(10, 0), P(10, 20))
    from forgecad.drafting.symbols import primitives
    (line,) = primitives(ds, sheet, cl, 3.5)
    assert line[3] == "center" and line[1][1] == pytest.approx(P(0, 10)[1]) and line[2][1] == pytest.approx(P(0, 10)[1])
    with pytest.raises(DrawingError, match="parallel"):
        ds.add_centerline(sheet, P(10, 0), P(0, 10))
    # undo takes the last one away; output and read-back
    ds.undo()
    assert not any(a["type"] == "centerline" for a in ds.drawing.sheets[0].annotations)
    ds.redo()
    from forgecad.drafting.export import export_dxf, export_pdf
    assert export_pdf(ds, str(tmp_path / "p.pdf"))["pages"] == 1
    files = export_dxf(ds, str(tmp_path / "p.dxf"))["files"]
    import ezdxf
    msp = ezdxf.readfile(files[0]).modelspace()
    texts = {e.dxf.text for e in msp.query("TEXT")}
    assert {"A", "B", "Ø0.1 (M)", "Ra 1.6", "15.00", "40.00", "0.02"} <= texts
    assert len([e for e in msp if e.dxf.layer == "CENTER"]) == 1
    # the part changes: ordinates follow their points
    save_drawing(ds.drawing, str(tmp_path / "p.fcdrw"))
    again = DraftSession(occt_kernel, load_drawing(str(tmp_path / "p.fcdrw")))
    assert again.detached == 0
    ann = next(a for a in again.drawing.sheets[0].annotations if a["type"] == "ordinate")
    assert label(again.drawing, ann) == ["0", "15.00", "40.00"]


def test_offset_section_auxiliary_view_and_frame_edit_on_occt(occt_kernel, tmp_path):
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": 60.0, "y2": 30.0})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10.0})["feature_id"]
    s.execute_dict({"command": "create_fillet", "target": body, "size": 5.0, "chamfer": True,
                    "edges": {"select": "parallel", "axis": "Z", "within": [59, 29, -1, 61, 31, 11]}})
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    for cx, cy in ((15.0, 10.0), (40.0, 20.0)):
        s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": cx, "cy": cy, "radius": 1.0})
    s.execute_dict({"command": "create_hole", "sketch_id": top, "target": s.document.bodies()[-1].id, "size": "M6"})
    s.save(str(tmp_path / "p.fcad"))
    ds = drawing_for_part(occt_kernel, str(tmp_path / "p.fcad"), str(tmp_path / "p.fcdrw"), orients=("top",),
                          size="C", units="mm")
    sheet = ds.drawing.sheets[0]
    tv = sheet.views[0]
    P = lambda x, y: to_paper(tv, x, y)                                       # noqa: E731
    # stepped line through both holes: along y = 10, step at x = 28, along y = 20
    with pytest.raises(DrawingError, match="cut, step, cut"):
        ds.add_offset_section(sheet, [P(-5, 10), P(28, 10), P(28, 20)], P(30, -30))
    with pytest.raises(DrawingError, match="square to it"):
        ds.add_offset_section(sheet, [P(-5, 10), P(28, 10), P(35, 20), P(65, 20)], P(30, -30))
    sec = ds.add_offset_section(sheet, [P(-5, 10), P(28, 10), P(28, 20), P(65, 20)], P(30, -40))
    g = ds.geoms[sec.id]
    assert len(g.hatch) == 4                          # material either side of each hole
    xs = {round(abs(p[0]), 3) for p in g.points if p[2] == "end"}
    assert {11.7, 18.3, 36.7, 43.3} <= xs             # both 6.6 mm holes cut through their middles
    # an auxiliary view square onto the chamfer (the sloped line at the top view's corner)
    with pytest.raises(DrawingError, match="level or upright"):
        ds.add_auxiliary_view(sheet, P(30, 0), P(30, -80))
    aux = ds.add_auxiliary_view(sheet, P(57.5, 27.5), P(100, 60))
    ag = ds.geoms[aux.id]
    assert ag.bounds[3] - ag.bounds[1] == pytest.approx(10.0)          # the part's height, true size
    lengths = [math.hypot(e[2][0] - e[1][0], e[2][1] - e[1][1]) for e in ag.lines()]
    assert any(abs(L - 5 * math.sqrt(2)) < 1e-6 for L in lengths)     # the chamfer face, true width
    # edit a frame in place
    fr = ds.add_fcf(sheet, "flatness", "0.05", (P(70, 40)[0], P(70, 40)[1]))
    ds.edit_fcf(fr["id"], "perpendicularity", "0.02", datums=["a"])
    assert label(ds.drawing, ds.find(fr["id"])[1]) == ["0.02", "A"]
    with pytest.raises(DrawingError, match="datum"):
        ds.edit_fcf(fr["id"], "position", "0.1")
    from forgecad.drafting.export import export_dxf, export_pdf
    assert export_pdf(ds, str(tmp_path / "p.pdf"))["pages"] == 1
    export_dxf(ds, str(tmp_path / "p.dxf"))
    save_drawing(ds.drawing, str(tmp_path / "p.fcdrw"))
    again = DraftSession(occt_kernel, load_drawing(str(tmp_path / "p.fcdrw")))
    assert len(again.geoms[sec.id].hatch) == 4 and again.geoms[aux.id].bounds == pytest.approx(ag.bounds)
