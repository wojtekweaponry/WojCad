# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Sheet-metal flat patterns as DXF: outline and holes on OUTLINE, bend lines
(dashed) on BEND with "UP 90° R3" labels on BEND_NOTES. Millimetres, 1:1, seen
from the picked side of the part, lower-left corner at (0, 0).

Verified on read-back: the OUTLINE layer must chain into closed loops whose exact
area (arcs included) equals the flat area computed from the solid, and every
layer must come back with the same number of curves and total length.
"""
from __future__ import annotations

import math
import os

from forgecad.cam.profile import region_area
from forgecad.core.errors import ExchangeError
from forgecad.exchange.drawing import bounds, translate
from forgecad.exchange.dxf import _ezdxf, _length


def _fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def place(pattern: dict) -> dict:
    """The pattern moved so its outline starts at (0, 0)."""
    x0, y0, _x1, _y1 = bounds(pattern["outline"])
    out = dict(pattern)
    out["outline"] = [translate(e, -x0, -y0) for e in pattern["outline"]]
    out["bends"] = [dict(b, line=translate(b["line"], -x0, -y0)) for b in pattern["bends"]]
    return out


def write_flat_pattern(pattern: dict, path: str, title: str = "") -> dict:
    ezdxf = _ezdxf()
    pattern = place(pattern)
    outline, bends = pattern["outline"], pattern["bends"]
    area, open_paths = region_area(outline)
    if open_paths:
        raise ExchangeError("The flat pattern's outline is not closed; it was not written.")
    if abs(area - pattern["area"]) > 1e-6 * max(1.0, pattern["area"]) + (
            1e-3 * pattern["area"] if any(e[0] == "poly" for e in outline) else 0.0):
        raise ExchangeError(f"The flat pattern's outline encloses {area:.4f} mm^2 but the part unfolds to "
                            f"{pattern['area']:.4f} mm^2; it was not written.")
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    doc.linetypes.add("BEND_MM", pattern=[10.0, 6.0, -2.0, 0.0, -2.0], description="Bend __ . __ (mm)")
    doc.layers.add("OUTLINE", color=7)
    doc.layers.add("BEND", color=1, linetype="BEND_MM")
    doc.layers.add("BEND_NOTES", color=1)
    msp = doc.modelspace()
    expected = {"OUTLINE": [0, 0.0], "BEND": [0, 0.0]}

    def add(e, layer):
        a = {"layer": layer}
        if e[0] == "line":
            msp.add_line(e[1], e[2], dxfattribs=a)
        elif e[0] == "circle":
            msp.add_circle(e[1], e[2], dxfattribs=a)
        elif e[0] == "arc":
            msp.add_arc(e[1], e[2], e[3], e[4], dxfattribs=a)
        else:
            msp.add_lwpolyline(e[1], dxfattribs=a)
        expected[layer][0] += 1
        expected[layer][1] += _length(e)

    for e in outline:
        add(e, "OUTLINE")
    t = pattern["thickness"]
    height = max(1.5, round(t * 1.2, 1))
    for b in bends:
        add(b["line"], "BEND")
        (xa, ya), (xb, yb) = b["line"][1], b["line"][2]
        note = f"{b['direction']} {_fmt(b['angle'])}° R{_fmt(b['inner_radius'])}"
        angle = math.degrees(math.atan2(yb - ya, xb - xa))
        if angle <= -90 or angle > 90:          # keep text readable (never upside down)
            angle -= 180 if angle > 90 else -180
        rad = math.radians(angle)
        side = (-math.sin(rad), math.cos(rad))   # beside the line, on the text's "up" side
        mid = ((xa + xb) / 2 + 0.5 * height * side[0], (ya + yb) / 2 + 0.5 * height * side[1])
        msp.add_text(note, height=height, rotation=angle, dxfattribs={"layer": "BEND_NOTES"}).set_placement(
            mid, align=ezdxf.enums.TextEntityAlignment.BOTTOM_CENTER)
    x0, y0, x1, y1 = bounds(outline)
    info = (f"{title + ' - ' if title else ''}FLAT PATTERN  T={_fmt(t)}  K={_fmt(pattern['k_factor'])}  "
            f"{_fmt(x1 - x0)} x {_fmt(y1 - y0)} mm")
    msp.add_text(info, height=height, dxfattribs={"layer": "BEND_NOTES"}).set_placement((x0, y0 - 3 * height))
    try:
        doc.saveas(path)
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc

    back = ezdxf.readfile(path)
    got = {"OUTLINE": [0, 0.0], "BEND": [0, 0.0]}
    for ent in back.modelspace():
        layer, kind = ent.dxf.layer, ent.dxftype()
        if layer not in got:
            continue
        if kind == "LINE":
            e = ("line", tuple(ent.dxf.start)[:2], tuple(ent.dxf.end)[:2])
        elif kind == "CIRCLE":
            e = ("circle", tuple(ent.dxf.center)[:2], ent.dxf.radius)
        elif kind == "ARC":
            e = ("arc", tuple(ent.dxf.center)[:2], ent.dxf.radius, ent.dxf.start_angle, ent.dxf.end_angle)
        elif kind == "LWPOLYLINE":
            e = ("poly", [(p[0], p[1]) for p in ent.get_points("xy")])
        else:
            continue
        got[layer][0] += 1
        got[layer][1] += _length(e)
    for layer, (n, length) in expected.items():
        if got[layer][0] != n or abs(got[layer][1] - length) > 1e-6 * max(1.0, length):
            raise ExchangeError(f"Flat pattern verification failed on layer {layer}.")
    return {"size": (x1 - x0, y1 - y0), "area": pattern["area"], "bends": len(bends), "thickness": t,
            "summary": (f"Exported and verified {os.path.basename(path)} (flat pattern DXF): "
                        f"{_fmt(x1 - x0)} x {_fmt(y1 - y0)} mm blank, T {_fmt(t)} mm, K {_fmt(pattern['k_factor'])}, "
                        f"{len(bends)} bend{'s' if len(bends) != 1 else ''}"
                        + ("" if not bends else ": " + "; ".join(
                            f"{b['direction']} {_fmt(b['angle'])}° R{_fmt(b['inner_radius'])}" for b in bends))
                        + ". Check the K-factor against your brake and material before cutting.")}
