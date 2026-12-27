# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""2D drawings: hidden-line projections of the bodies laid out as a shop drawing.

Third-angle layout (North American practice): front view at the lower left,
top view above it, right view to its right, isometric at the upper right.
Visible edges go on layer VISIBLE, hidden edges dashed on HIDDEN, overall
dimensions on DIMENSIONS. Output is a DXF in millimetres (true scale) and,
optionally, an SVG with the same geometry for printing at 1:1.

Every file is read back: the DXF must contain the same visible and hidden
geometry (entity count and total length per layer), the SVG must parse.
"""
from __future__ import annotations

import math
import os
import xml.etree.ElementTree as ET

from forgecad.core.errors import ExchangeError
from forgecad.exchange.dxf import _ezdxf, _length

VIEWS = ("front", "top", "right", "iso")
LABELS = {"front": "FRONT", "top": "TOP", "right": "RIGHT", "iso": "ISOMETRIC"}


# --- 2D helpers ----------------------------------------------------------------
def _points(e) -> list[tuple[float, float]]:
    kind = e[0]
    if kind == "line":
        return [e[1], e[2]]
    if kind == "poly":
        return list(e[1])
    (cx, cy), r = e[1], e[2]
    if kind == "circle":
        return [(cx - r, cy - r), (cx + r, cy + r)]
    a0, a1 = math.radians(e[3]), math.radians(e[4])
    sweep = (a1 - a0) % (2 * math.pi) or 2 * math.pi
    return [(cx + r * math.cos(a0 + sweep * i / 16), cy + r * math.sin(a0 + sweep * i / 16)) for i in range(17)]


def bounds(entities) -> tuple[float, float, float, float]:
    pts = [p for e in entities for p in _points(e)]
    if not pts:
        return (0.0, 0.0, 0.0, 0.0)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def translate(e, dx: float, dy: float):
    m = lambda p: (p[0] + dx, p[1] + dy)  # noqa: E731
    kind = e[0]
    if kind == "line":
        return ("line", m(e[1]), m(e[2]))
    if kind == "poly":
        return ("poly", [m(p) for p in e[1]])
    if kind == "circle":
        return ("circle", m(e[1]), e[2])
    return ("arc", m(e[1]), e[2], e[3], e[4])


def _key(e, nd: int = 5):
    r = lambda p: (round(p[0], nd) + 0.0, round(p[1], nd) + 0.0)  # noqa: E731
    kind = e[0]
    if kind == "line":
        return ("line", *sorted([r(e[1]), r(e[2])]))
    if kind == "circle":
        return ("circle", r(e[1]), round(e[2], nd))
    if kind == "arc":
        return ("arc", r(e[1]), round(e[2], nd), round(e[3] % 360, 3), round(e[4] % 360, 3))
    return ("poly", tuple(sorted({r(p) for p in e[1]})))


def clean(visible, hidden):
    """Drop zero-length and duplicate curves, and hidden curves lying exactly on
    visible ones (e.g. a back edge directly behind a front edge)."""
    def keep(e):
        return _length(e) > 1e-7
    seen, vis = set(), []
    for e in visible:
        k = _key(e)
        if keep(e) and k not in seen:
            seen.add(k)
            vis.append(e)
    hid = []
    for e in hidden:
        k = _key(e)
        if keep(e) and k not in seen:
            seen.add(k)
            hid.append(e)
    return vis, hid


# --- layout --------------------------------------------------------------------
def text_height(size: float) -> float:
    return max(2.5, round(size / 40, 1))


def layout(views: dict[str, tuple[list, list]], gap: float | None = None) -> dict[str, tuple[list, list, tuple]]:
    """Place the views in third-angle positions. Returns {view: (visible, hidden, bbox)}."""
    boxes = {v: bounds(vis + hid) for v, (vis, hid) in views.items()}
    size = max(max(b[2] - b[0], b[3] - b[1]) for b in boxes.values())
    # Room for the dimension above each lower view plus the label under each upper view.
    gap = gap if gap is not None else max(0.35 * size, 13 * text_height(size))

    def w(v):
        return boxes[v][2] - boxes[v][0] if v in boxes else 0.0

    def h(v):
        return boxes[v][3] - boxes[v][1] if v in boxes else 0.0

    left_w = max(w("front"), w("top"))
    low_h = max(h("front"), h("right"))
    origin = {"front": (0.0, 0.0), "top": (0.0, low_h + gap),
              "right": (left_w + gap, 0.0), "iso": (left_w + gap, low_h + gap)}
    placed = {}
    for v, (vis, hid) in views.items():
        b = boxes[v]
        dx, dy = origin[v][0] - b[0], origin[v][1] - b[1]
        placed[v] = ([translate(e, dx, dy) for e in vis], [translate(e, dx, dy) for e in hid],
                     (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy))
    return placed


# --- writing -------------------------------------------------------------------
def write_drawing(views: dict[str, tuple[list, list]], path: str, title: str = "",
                  svg_path: str | None = None, dimensions: bool = True) -> dict:
    ezdxf = _ezdxf()
    if not views:
        raise ExchangeError("There are no views to draw.")
    views = {v: clean(*views[v]) for v in VIEWS if v in views}
    placed = layout(views)
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LTSCALE"] = 1.0
    doc.linetypes.add("HIDDEN_MM", pattern=[6.0, 4.0, -2.0], description="Hidden __ __ __ (mm)")
    doc.layers.add("VISIBLE", color=7, lineweight=50)
    doc.layers.add("HIDDEN", color=8, linetype="HIDDEN_MM", lineweight=25)
    doc.layers.add("DIMENSIONS", color=1, lineweight=18)
    doc.layers.add("TEXT", color=7)
    msp = doc.modelspace()
    expected = {"VISIBLE": [0, 0.0], "HIDDEN": [0, 0.0]}

    def add(e, layer):
        a = {"layer": layer}
        kind = e[0]
        if kind == "line":
            msp.add_line(e[1], e[2], dxfattribs=a)
        elif kind == "circle":
            msp.add_circle(e[1], e[2], dxfattribs=a)
        elif kind == "arc":
            msp.add_arc(e[1], e[2], e[3], e[4], dxfattribs=a)
        else:
            msp.add_lwpolyline(e[1], dxfattribs=a)
        expected[layer][0] += 1
        expected[layer][1] += _length(e)

    size = max(max(b[2] - b[0], b[3] - b[1]) for _v, _h, b in placed.values())
    text_h = text_height(size)
    dim_style = {"dimtxt": text_h, "dimasz": text_h, "dimlfac": 1.0, "dimdec": 2, "dimzin": 8,
                 "dimexo": 1.0, "dimexe": 1.5, "dimgap": 0.8}
    for v, (vis, hid, b) in placed.items():
        for e in vis:
            add(e, "VISIBLE")
        for e in hid:
            add(e, "HIDDEN")
        msp.add_text(LABELS[v], height=text_h, dxfattribs={"layer": "TEXT"}).set_placement(
            ((b[0] + b[2]) / 2, b[1] - 3.2 * text_h), align=ezdxf.enums.TextEntityAlignment.TOP_CENTER)
        if dimensions and v != "iso":
            off = 1.6 * text_h + 4
            msp.add_linear_dim(base=(b[0], b[3] + off), p1=(b[0], b[3]), p2=(b[2], b[3]), angle=0,
                               dimstyle="EZDXF", override=dim_style,
                               dxfattribs={"layer": "DIMENSIONS"}).render()
            msp.add_linear_dim(base=(b[0] - off, b[1]), p1=(b[0], b[1]), p2=(b[0], b[3]), angle=90,
                               dimstyle="EZDXF", override=dim_style,
                               dxfattribs={"layer": "DIMENSIONS"}).render()
    if title:
        x0 = min(b[0] for *_x, b in placed.values())
        y0 = min(b[1] for *_x, b in placed.values())
        msp.add_text(title, height=1.4 * text_h, dxfattribs={"layer": "TEXT"}).set_placement(
            (x0, y0 - 9 * text_h))
    try:
        doc.saveas(path)
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc

    # Read back and compare geometry per layer.
    back = ezdxf.readfile(path)
    got = {"VISIBLE": [0, 0.0], "HIDDEN": [0, 0.0]}
    for ent in back.modelspace():
        if ent.dxf.layer not in got:
            continue
        t = ent.dxftype()
        if t == "LINE":
            e = ("line", tuple(ent.dxf.start)[:2], tuple(ent.dxf.end)[:2])
        elif t == "CIRCLE":
            e = ("circle", tuple(ent.dxf.center)[:2], ent.dxf.radius)
        elif t == "ARC":
            e = ("arc", tuple(ent.dxf.center)[:2], ent.dxf.radius, ent.dxf.start_angle, ent.dxf.end_angle)
        elif t == "LWPOLYLINE":
            e = ("poly", [(p[0], p[1]) for p in ent.get_points("xy")])
        else:
            continue
        got[ent.dxf.layer][0] += 1
        got[ent.dxf.layer][1] += _length(e)
    for layer in got:
        n, length = expected[layer]
        if got[layer][0] != n or abs(got[layer][1] - length) > 1e-6 * max(1.0, length):
            raise ExchangeError(f"DXF drawing verification failed on layer {layer}: wrote {n} curves "
                                f"({length:.4f} mm), read back {got[layer][0]} ({got[layer][1]:.4f} mm).")
    report = {"views": list(placed), "visible": expected["VISIBLE"][0], "hidden": expected["HIDDEN"][0],
              "summary": f"Exported and verified {os.path.basename(path)} (DXF drawing): "
                         f"{', '.join(LABELS[v].lower() for v in placed)} views, "
                         f"{expected['VISIBLE'][0]} visible and {expected['HIDDEN'][0]} hidden curves, 1:1 in mm."}
    if svg_path:
        _write_svg(back, svg_path)
        report["summary"] += f" Printable copy: {os.path.basename(svg_path)} (print at 100% for 1:1)."
    return report


def _write_svg(doc, path: str) -> None:
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout as dlayout, svg
    backend = svg.SVGBackend()
    cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
                               color_policy=config.ColorPolicy.BLACK,
                               lineweight_policy=config.LineweightPolicy.ABSOLUTE)
    Frontend(RenderContext(doc), backend, config=cfg).draw_layout(doc.modelspace())
    page = dlayout.Page(0, 0, dlayout.Units.mm, margins=dlayout.Margins.all(10))
    text = backend.get_string(page, settings=dlayout.Settings(scale=1.0, fit_page=False))
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise ExchangeError(f"SVG verification failed for '{os.path.basename(path)}': {exc}.") from exc
    if not root.tag.endswith("svg") or not root.get("width", "").endswith("mm"):
        raise ExchangeError(f"SVG verification failed for '{os.path.basename(path)}': no page size in mm.")
