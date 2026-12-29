# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Drawing output: a PDF with one page per sheet (drawn by the same renderer as the
editor) and one DXF per sheet (paper millimetres, 1:1, with real DXF dimensions),
each read back before it is reported as written."""
from __future__ import annotations

import math
import os

from forgecad.drafting.model import SHEETS, label, margin, text_height, title_block_rect, to_paper
from forgecad.drafting.model import DrawingError


def export_pdf(session, path: str) -> dict:
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter
    from forgecad.drafting.render import ensure_gui, paper_transform, render_sheet
    ensure_gui()
    d = session.drawing
    if not d.sheets:
        raise DrawingError("The drawing has no sheets.")
    tmp = path + ".tmp.pdf"
    writer = QPdfWriter(tmp)
    writer.setResolution(600)
    writer.setTitle(d.title.title or "Drawing")
    writer.setCreator("ForgeCAD")

    def layout(sheet):
        W, H = SHEETS[sheet.size]
        return QPageLayout(QPageSize(QSizeF(W, H), QPageSize.Unit.Millimeter, sheet.size,
                                     QPageSize.SizeMatchPolicy.ExactMatch),
                           QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0))
    writer.setPageLayout(layout(d.sheets[0]))
    painter = QPainter()
    if not painter.begin(writer):
        raise DrawingError(f"Could not write '{path}'.")
    try:
        for i, sheet in enumerate(d.sheets):
            if i:
                writer.setPageLayout(layout(sheet))
                writer.newPage()
            painter.save()
            paper_transform(painter, sheet, writer.width(), writer.height())
            render_sheet(painter, session, sheet)
            painter.restore()
    finally:
        painter.end()
    report = _check_pdf(tmp, d)
    os.replace(tmp, path)
    report["path"] = path
    report["summary"] = (f"Exported and verified {os.path.basename(path)}: {report['pages']} page"
                         f"{'s' if report['pages'] != 1 else ''} ({', '.join(report['sizes'])}).")
    return report


def _check_pdf(path: str, drawing) -> dict:
    """Open the written PDF: one page per sheet, each at its sheet size, with ink on it."""
    from PySide6.QtCore import QSize
    from PySide6.QtPdf import QPdfDocument
    doc = QPdfDocument()
    if doc.load(path) != QPdfDocument.Error.None_:
        raise DrawingError("The written PDF could not be read back.")
    try:
        if doc.pageCount() != len(drawing.sheets):
            raise DrawingError(f"The PDF has {doc.pageCount()} pages for {len(drawing.sheets)} sheets.")
        sizes = []
        for i, sheet in enumerate(drawing.sheets):
            pts = doc.pagePointSize(i)
            W, H = SHEETS[sheet.size]
            if abs(pts.width() - W / 25.4 * 72) > 1.0 or abs(pts.height() - H / 25.4 * 72) > 1.0:
                raise DrawingError(f"Page {i + 1} is {pts.width():.0f} x {pts.height():.0f} pt, not sheet {sheet.size}.")
            image = doc.render(i, QSize(400, int(400 * H / W)))
            dark = sum(1 for y in range(0, image.height(), 3) for x in range(0, image.width(), 3)
                       if image.pixelColor(x, y).lightness() < 200)
            if dark < 50:
                raise DrawingError(f"Page {i + 1} of the PDF came out blank.")
            sizes.append(sheet.size)
        return {"pages": doc.pageCount(), "sizes": sizes}
    finally:
        doc.close()


def export_dxf(session, path: str) -> dict:
    """One DXF per sheet: `path` for a single sheet, else name_sheet1.dxf, name_sheet2.dxf..."""
    from forgecad.exchange.dxf import _ezdxf
    ezdxf = _ezdxf()
    d = session.drawing
    base, ext = os.path.splitext(path)
    written = []
    for i, sheet in enumerate(d.sheets):
        target = path if len(d.sheets) == 1 else f"{base}_sheet{i + 1}{ext or '.dxf'}"
        doc = ezdxf.new("R2010", setup=True)
        doc.units = ezdxf.units.MM
        for name, colour, ltype in (("BORDER", 7, "CONTINUOUS"), ("VISIBLE", 7, "CONTINUOUS"), ("HATCH", 8, "CONTINUOUS"),
                                    ("HIDDEN", 8, "DASHED"), ("CENTER", 5, "CENTER"), ("DIMENSIONS", 5, "CONTINUOUS"),
                                    ("NOTES", 5, "CONTINUOUS"), ("SYMBOLS", 5, "CONTINUOUS"),
                                    ("TITLE", 7, "CONTINUOUS")):
            doc.layers.add(name, color=colour, linetype=ltype if ltype in doc.linetypes else "CONTINUOUS")
        msp = doc.modelspace()
        expected = _write_sheet(msp, session, sheet)
        tmp = target + ".tmp"
        try:
            doc.saveas(tmp)
        except OSError as exc:
            raise DrawingError(f"Could not write '{target}': {exc.strerror or exc}.") from exc
        _check_dxf(ezdxf, tmp, expected)
        os.replace(tmp, target)
        written.append(target)
    return {"files": written, "summary": f"Exported and verified {len(written)} DXF file"
                                          f"{'s' if len(written) != 1 else ''}: "
                                          + ", ".join(os.path.basename(f) for f in written) + "."}


def _write_sheet(msp, session, sheet) -> dict:
    d = session.drawing
    th = text_height(d, sheet)
    W, H = SHEETS[sheet.size]
    m = margin(sheet.size)
    counts = {"VISIBLE": 0, "HIDDEN": 0, "DIMENSIONS": 0}
    msp.add_lwpolyline([(m, m), (W - m, m), (W - m, H - m), (m, H - m)], close=True, dxfattribs={"layer": "BORDER"})
    for v in sheet.views:
        g = session.geoms[v.id]
        for layer, entities in (("VISIBLE", g.visible), ("HIDDEN", g.hidden if v.hidden else [])):
            for e in entities:
                if g.clip is not None:
                    counts[layer] += _clipped(msp, e, v, layer, g.clip)
                else:
                    _entity(msp, e, v, layer)
                    counts[layer] += 1
        if g.clip is not None:
            msp.add_circle(to_paper(v, g.clip[0], g.clip[1]), g.clip[2] * v.scale, dxfattribs={"layer": "NOTES"})
        if g.hatch:
            hatch = msp.add_hatch(dxfattribs={"layer": "HATCH"})
            hatch.set_pattern_fill("ANSI31", scale=0.5 * th)
            for loop in g.hatch:
                pts = [to_paper(v, *q) for q in loop]
                if g.clip is not None:
                    c = to_paper(v, g.clip[0], g.clip[1])
                    if not all(math.hypot(q[0] - c[0], q[1] - c[1]) <= g.clip[2] * v.scale for q in pts):
                        continue                     # a detail keeps only the hatching fully inside it
                hatch.paths.add_polyline_path(pts, is_closed=True)
        x0, y0, x1, _ = session.view_bounds_paper(v)
        from forgecad.drafting.model import VIEW_NAMES, scale_text
        letter = v.ref.get("letter", "")
        name = {"section": f"SECTION {letter}-{letter}", "detail": f"DETAIL {letter}",
                "auxiliary": f"VIEW {letter}"}.get(v.kind, VIEW_NAMES.get(v.orient, ""))
        msp.add_text(v.label or f"{name}   SCALE {scale_text(v.scale)}", height=0.7 * th,
                     dxfattribs={"layer": "NOTES"}).set_placement(((x0 + x1) / 2, y0 - 2.2 * th),
                                                                  align=_align("MIDDLE_CENTER"))
    counts["SYMBOLS"] = 0
    from forgecad.drafting.symbols import SYMBOL_TYPES, primitives
    for ann in sheet.annotations:
        if ann["type"] in SYMBOL_TYPES:
            counts["SYMBOLS"] += _primitives(msp, primitives(session, sheet, ann, th))
        elif _annotation(msp, session, sheet, ann, th):
            counts["DIMENSIONS"] += 1
    x, y, w, h = title_block_rect(d, sheet)
    msp.add_lwpolyline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], close=True, dxfattribs={"layer": "TITLE"})
    t = d.title
    number = d.sheets.index(sheet) + 1
    for text, tx, ty, hh in ((t.title, x + w * 0.71, y + h * 0.57, 1.4 * th),
                             (f"DWG NO {t.drawing_number}   REV {t.revision}   SIZE {sheet.size}", x + w * 0.71,
                              y + h * 0.26, 0.6 * th),
                             (f"SHEET {number} OF {len(d.sheets)}   WEIGHT {session.weight_text()}", x + w * 0.71,
                              y + h * 0.08, 0.55 * th),
                             (f"DRAWN {t.drawn_by} {t.drawn_date}", x + w * 0.21, y + h * 0.40, 0.55 * th)):
        if text.strip():
            msp.add_text(text, height=hh, dxfattribs={"layer": "TITLE"}).set_placement(
                (tx, ty), align=_align("MIDDLE_CENTER"))
    return counts


def _primitives(msp, prims) -> int:
    """Write symbol primitives on the SYMBOLS layer (centre lines on CENTER); returns
    how many entities went in, for the read-back check."""
    n = 0
    for prim in prims:
        kind = prim[0]
        attrs = {"layer": "SYMBOLS"}
        if kind == "line":
            if prim[3] == "center":
                attrs = {"layer": "CENTER"}
            msp.add_line(prim[1], prim[2], dxfattribs=attrs)
        elif kind == "poly":
            if prim[3]:
                hatch = msp.add_hatch(color=256, dxfattribs=attrs)
                hatch.paths.add_polyline_path(prim[1], is_closed=True)
            else:
                msp.add_lwpolyline(prim[1], close=prim[2], dxfattribs=attrs)
        elif kind == "circle":
            if prim[3]:
                hatch = msp.add_hatch(color=256, dxfattribs=attrs)
                hatch.paths.add_edge_path().add_arc(prim[1], prim[2], 0, 360)
            else:
                msp.add_circle(prim[1], prim[2], dxfattribs=attrs)
        elif kind == "arc":
            msp.add_arc(prim[1], prim[2], prim[3], prim[4], dxfattribs=attrs)
        elif kind == "text":
            _k, text, x, y, h, align, angle = prim
            attrs["rotation"] = angle
            msp.add_text(text, height=h, dxfattribs=attrs).set_placement(
                (x, y), align=_align({"left": "MIDDLE_LEFT", "center": "MIDDLE_CENTER", "right": "MIDDLE_RIGHT"}[align]))
        n += 1
    return n


def _align(name):
    from ezdxf.enums import TextEntityAlignment
    return getattr(TextEntityAlignment, name)


def _entity(msp, e, v, layer):
    kind = e[0]
    attrs = {"layer": layer}
    if kind == "line":
        msp.add_line(to_paper(v, *e[1]), to_paper(v, *e[2]), dxfattribs=attrs)
    elif kind == "poly":
        msp.add_lwpolyline([to_paper(v, *q) for q in e[1]], dxfattribs=attrs)
    elif kind == "circle":
        msp.add_circle(to_paper(v, *e[1]), e[2] * v.scale, dxfattribs=attrs)
    else:
        msp.add_arc(to_paper(v, *e[1]), e[2] * v.scale, e[3], e[4], dxfattribs=attrs)


def _clipped(msp, e, v, layer, clip) -> int:
    """Write the part of an entity inside a detail's circle (as polylines); returns how
    many curves were written."""
    from forgecad.exchange.drawing import _points
    cx, cy, r = clip
    if e[0] == "line":
        (x1, y1), (x2, y2) = e[1], e[2]
        pts = [(x1 + (x2 - x1) * i / 64, y1 + (y2 - y1) * i / 64) for i in range(65)]
    elif e[0] == "circle":
        (ox, oy), rr = e[1], e[2]
        pts = [(ox + rr * math.cos(2 * math.pi * i / 96), oy + rr * math.sin(2 * math.pi * i / 96)) for i in range(97)]
    else:
        pts = _points(e) if e[0] == "arc" else list(e[1])
    runs, run = [], []
    for q in pts:
        if math.hypot(q[0] - cx, q[1] - cy) <= r:
            run.append(to_paper(v, *q))
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    n = 0
    for run in runs:
        if len(run) >= 2:
            msp.add_lwpolyline(run, dxfattribs={"layer": layer})
            n += 1
    return n


def _annotation(msp, session, sheet, ann, th) -> bool:
    d = session.drawing
    view = next((v for v in sheet.views if v.id == ann.get("view")), None)
    rows = label(d, ann)
    attrs = {"layer": "DIMENSIONS"}
    style_over = {"dimtxt": 0.75 * th, "dimasz": 0.9 * th, "dimexo": 0.4 * th, "dimexe": 0.6 * th}
    t = ann["type"]
    if t == "linear" and view is not None:
        a, b, at = to_paper(view, *ann["p1"]), to_paper(view, *ann["p2"]), to_paper(view, *ann["at"])
        if ann["orient"] == "aligned":
            ux, uy = b[0] - a[0], b[1] - a[1]
            n = math.hypot(ux, uy)
            off = ((at[0] - a[0]) * -uy + (at[1] - a[1]) * ux) / n
            dim = msp.add_aligned_dim(p1=a, p2=b, distance=off, text=rows[0], override=style_over, dxfattribs=attrs)
        else:
            angle = 0 if ann["orient"] == "horizontal" else 90
            dim = msp.add_linear_dim(base=at, p1=a, p2=b, angle=angle, text=rows[0], override=style_over,
                                     dxfattribs=attrs)
        dim.render()
        return True
    if t in ("radius", "diameter", "hole") and view is not None:
        c, at = to_paper(view, *ann["center"]), to_paper(view, *ann["at"])
        r = ann["r"] * view.scale
        ang = math.degrees(math.atan2(at[1] - c[1], at[0] - c[0]))
        if t == "radius":
            dim = msp.add_radius_dim(center=c, radius=r, angle=ang, text=rows[0], override=style_over, dxfattribs=attrs)
            dim.render()
        else:
            dim = msp.add_diameter_dim(center=c, radius=r, angle=ang, text=rows[0], override=style_over,
                                       dxfattribs=attrs)
            dim.render()
            for k, extra in enumerate(rows[1:], start=1):
                msp.add_text(extra, height=0.75 * th, dxfattribs={"layer": "NOTES"}).set_placement(
                    (at[0], at[1] - 1.6 * 0.75 * th * k), align=_align("MIDDLE_CENTER"))
        return True
    if t == "angle" and view is not None:
        l1 = [to_paper(view, *q) for q in ann["l1"]]
        l2 = [to_paper(view, *q) for q in ann["l2"]]
        dim = msp.add_angular_dim_2l(base=to_paper(view, *ann["at"]), line1=l1, line2=l2, text=rows[0],
                                     override=style_over, dxfattribs=attrs)
        dim.render()
        return True
    if t == "parts_list":
        from forgecad.drafting.render import parts_list_cells
        for x0, y0, x1, y1, text, _bold in parts_list_cells(session, sheet, ann):
            msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "NOTES"})
            if text:
                msp.add_text(text, height=0.55 * th, dxfattribs={"layer": "NOTES"}).set_placement(
                    ((x0 + x1) / 2, (y0 + y1) / 2), align=_align("MIDDLE_CENTER"))
        return False
    if t in ("note", "balloon"):
        at = ann["sheet_at"]
        h = 0.75 * th
        for k, row in enumerate(rows):
            msp.add_text(row, height=h, dxfattribs={"layer": "NOTES"}).set_placement(
                (at[0], at[1] - 1.6 * h * k), align=_align("MIDDLE_CENTER"))
        if t == "balloon":
            msp.add_circle(at, 1.1 * th, dxfattribs={"layer": "NOTES"})
        target = None
        if ann.get("leader_view_point") is not None and view is not None:
            target = to_paper(view, *ann["leader_view_point"])
        elif ann.get("leader_paper") is not None:
            target = tuple(ann["leader_paper"])
        if target is not None:
            msp.add_line(at, target, dxfattribs={"layer": "NOTES"})
        return False
    return False


def _check_dxf(ezdxf, path: str, expected: dict) -> None:
    try:
        doc = ezdxf.readfile(path)
    except Exception as exc:
        raise DrawingError(f"The written DXF could not be read back ({exc}).") from None
    msp = doc.modelspace()
    for layer in ("VISIBLE", "HIDDEN"):
        got = len([e for e in msp if e.dxf.layer == layer and e.dxftype() in ("LINE", "CIRCLE", "ARC", "LWPOLYLINE")])
        if got != expected[layer]:
            raise DrawingError(f"The DXF holds {got} {layer.lower()} curves, {expected[layer]} were written.")
    symbols = len([e for e in msp if e.dxf.layer in ("SYMBOLS", "CENTER")])
    if symbols != expected.get("SYMBOLS", 0):
        raise DrawingError(f"The DXF holds {symbols} symbol pieces, {expected.get('SYMBOLS', 0)} were written.")
    dims = len(msp.query("DIMENSION"))
    if dims != expected["DIMENSIONS"]:
        raise DrawingError(f"The DXF holds {dims} dimensions, {expected['DIMENSIONS']} were written.")
