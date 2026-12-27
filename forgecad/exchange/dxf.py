# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""DXF exchange (via ezdxf, MIT licence).

- Export a sketch, a cross-section of a body, or a flat face as 2D DXF in
  millimetres - the usual input for laser, plasma, waterjet and CNC routers.
- Import lines, arcs, circles and polylines (with bulges) from a DXF file into
  a sketch. Inch drawings are converted to millimetres.

Every export is read back and checked: same number of entities and the same
total length, so a file is never reported as written when it is not right.
2D geometry crosses this module as plain tuples:
    ("line", (x1, y1), (x2, y2))
    ("arc", (cx, cy), r, start_deg, end_deg)      counter-clockwise
    ("circle", (cx, cy), r)
    ("poly", [(x, y), ...])                        open polyline (curves the
                                                    kernel could only sample)
"""
from __future__ import annotations

import math
import os
from typing import Iterable

from forgecad.core.errors import ExchangeError

Entity = tuple

_INSUNITS_MM = 4
_UNIT_TO_MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}   # unitless treated as mm


def _ezdxf():
    try:
        import ezdxf
    except ImportError as exc:
        raise ExchangeError("DXF support needs the 'ezdxf' package: pip install -r requirements.txt") from exc
    return ezdxf


def _length(e: Entity) -> float:
    kind = e[0]
    if kind == "line":
        return math.dist(e[1], e[2])
    if kind == "circle":
        return 2 * math.pi * e[2]
    if kind == "arc":
        sweep = (e[4] - e[3]) % 360.0 or 360.0
        return math.radians(sweep) * e[2]
    pts = e[1]
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def sketch_entities(sketch, include_construction: bool = False) -> list[Entity]:
    out: list[Entity] = []
    skip = set() if include_construction else sketch.construction
    for lid, ln in sketch.lines.items():
        if lid not in skip:
            a, b = sketch.points[ln.p1], sketch.points[ln.p2]
            out.append(("line", (a.x, a.y), (b.x, b.y)))
    for aid, arc in sketch.arcs.items():
        if aid not in skip:
            c, s, e = (sketch.points[getattr(arc, k)] for k in ("center", "start", "end"))
            r = math.hypot(s.x - c.x, s.y - c.y)
            a0 = math.degrees(math.atan2(s.y - c.y, s.x - c.x))
            a1 = math.degrees(math.atan2(e.y - c.y, e.x - c.x))
            out.append(("arc", (c.x, c.y), r, a0 % 360.0, a1 % 360.0))
    for cid, circ in sketch.circles.items():
        if cid not in skip:
            c = sketch.points[circ.center]
            out.append(("circle", (c.x, c.y), circ.radius))
    return out


def write_dxf(entities: Iterable[Entity], path: str, layer: str = "PROFILE") -> dict:
    """Write entities to a DXF file in millimetres, read it back and verify it."""
    ezdxf = _ezdxf()
    entities = list(entities)
    if not entities:
        raise ExchangeError("There is nothing to write to the DXF file.")
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = _INSUNITS_MM
    doc.header["$MEASUREMENT"] = 1
    if layer not in doc.layers:
        doc.layers.add(layer)
    msp = doc.modelspace()
    attrs = {"layer": layer}
    for e in entities:
        kind = e[0]
        if kind == "line":
            msp.add_line(e[1], e[2], dxfattribs=attrs)
        elif kind == "circle":
            msp.add_circle(e[1], e[2], dxfattribs=attrs)
        elif kind == "arc":
            msp.add_arc(e[1], e[2], e[3], e[4], dxfattribs=attrs)
        elif kind == "poly":
            msp.add_lwpolyline(e[1], dxfattribs=attrs)
        else:
            raise ExchangeError(f"Unknown 2D entity '{kind}'.")
    try:
        doc.saveas(path)
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc
    back = read_dxf(path)
    expected = sum(_length(e) for e in entities)
    got = sum(_length(e) for e in back["entities"])
    problems = []
    if len(back["entities"]) != len(entities):
        problems.append(f"{len(back['entities'])} entities read back, {len(entities)} written")
    if abs(got - expected) > 1e-6 * max(expected, 1.0):
        problems.append(f"total length {got:.6f} mm read back, {expected:.6f} mm written")
    if problems:
        raise ExchangeError(f"DXF verification failed for '{os.path.basename(path)}': " + "; ".join(problems) + ".")
    return {"entities": len(entities), "length": expected,
            "summary": f"Exported and verified {os.path.basename(path)} (DXF): {len(entities)} entities, "
                       f"total length {expected:.3f} mm, millimetres."}


def read_dxf(path: str) -> dict:
    """Read 2D entities from a DXF file's model space, converted to millimetres.
    Returns {"entities": [...], "skipped": {type: count}, "unit_scale": factor}."""
    ezdxf = _ezdxf()
    try:
        doc = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError) as exc:
        raise ExchangeError(f"'{os.path.basename(path)}' could not be read as a DXF file ({exc}).") from exc
    scale = _UNIT_TO_MM.get(int(doc.header.get("$INSUNITS", 0)), 1.0)
    out: list[Entity] = []
    skipped: dict[str, int] = {}

    def s(p):
        return (p[0] * scale, p[1] * scale)

    for e in doc.modelspace():
        t = e.dxftype()
        if t == "LINE":
            out.append(("line", s(e.dxf.start), s(e.dxf.end)))
        elif t == "CIRCLE":
            out.append(("circle", s(e.dxf.center), e.dxf.radius * scale))
        elif t == "ARC":
            out.append(("arc", s(e.dxf.center), e.dxf.radius * scale, e.dxf.start_angle % 360.0,
                        e.dxf.end_angle % 360.0))
        elif t in ("LWPOLYLINE", "POLYLINE"):
            out.extend(_polyline_entities(e, s, scale))
        else:
            skipped[t] = skipped.get(t, 0) + 1
    return {"entities": out, "skipped": skipped, "unit_scale": scale}


def _polyline_entities(e, s, scale) -> list[Entity]:
    """Split a (LW)POLYLINE into lines and arcs, honouring bulges."""
    if e.dxftype() == "LWPOLYLINE":
        verts = [(v[0], v[1], v[4]) for v in e.get_points("xyseb")]
        closed = e.closed
    else:
        verts = [(v.dxf.location[0], v.dxf.location[1], v.dxf.bulge) for v in e.vertices]
        closed = e.is_closed
    if closed and len(verts) > 1:
        verts = verts + [verts[0]]
    out: list[Entity] = []
    for (x1, y1, bulge), (x2, y2, _b) in zip(verts, verts[1:]):
        a, b = s((x1, y1)), s((x2, y2))
        if math.dist(a, b) < 1e-9:
            continue
        if abs(bulge) < 1e-12:
            out.append(("line", a, b))
            continue
        theta = 4 * math.atan(bulge)                       # included angle, signed
        chord = math.dist(a, b)
        r = chord / (2 * math.sin(abs(theta) / 2))
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        h = r * math.cos(abs(theta) / 2)
        ux, uy = (b[0] - a[0]) / chord, (b[1] - a[1]) / chord
        sign = 1 if (bulge > 0) == (abs(theta) < math.pi) else -1
        c = (mx - uy * h * sign, my + ux * h * sign)
        start, end = (a, b) if bulge > 0 else (b, a)        # arcs are stored counter-clockwise
        a0 = math.degrees(math.atan2(start[1] - c[1], start[0] - c[0])) % 360.0
        a1 = math.degrees(math.atan2(end[1] - c[1], end[0] - c[0])) % 360.0
        out.append(("arc", c, r, a0, a1))
    return out


def add_entities_to_sketch(sketch, entities: Iterable[Entity]) -> dict:
    """Add DXF entities to a sketch (lines/arcs share end points). All-or-nothing."""
    from forgecad.core.errors import ProfileError
    snapshot = sketch.to_dict()
    added: list[str] = []
    try:
        for e in entities:
            kind = e[0]
            if kind == "line":
                if math.dist(e[1], e[2]) > 1e-9:
                    added.append(sketch.add_line(*e[1], *e[2]))
            elif kind == "circle":
                added.append(sketch.add_circle(e[1][0], e[1][1], e[2]))
            elif kind == "arc":
                (cx, cy), r, a0, a1 = e[1], e[2], math.radians(e[3]), math.radians(e[4])
                added.append(sketch.add_arc(cx, cy, cx + r * math.cos(a0), cy + r * math.sin(a0),
                                            cx + r * math.cos(a1), cy + r * math.sin(a1)))
            elif kind == "poly":
                for p, q in zip(e[1], e[1][1:]):
                    if math.dist(p, q) > 1e-9:
                        added.append(sketch.add_line(*p, *q))
    except ProfileError:
        sketch._restore(snapshot)
        raise
    return {"entity_ids": added}
