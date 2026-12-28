# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""2D profile cutting G-code for plasma, laser, waterjet and similar thin-kerf cutters.

Takes 2D curves (a sketch, a section or a flat face, see exchange/dxf.py tuples),
chains them into contours and writes G-code that:
- cuts holes and inner features before the outline that holds them
  (deepest nesting first), so parts do not drop before they are finished;
- cuts outlines clockwise and holes counter-clockwise (the usual plasma rule
  for the good side of the cut with a standard swirl ring), so the scrap is
  always on the left of the direction of travel;
- pierces in the scrap and enters along a short straight lead-in;
- uses G2/G3 arcs with I/J centre offsets relative to the arc start, full
  circles split into two halves for controllers that refuse 360-degree arcs.

Kerf compensation (CutSettings.kerf > 0, needs the geometry kernel's offset):
every outline is moved outward and every hole inward by half the kerf, so the
cut runs in the scrap and the part comes out at its drawn size. With kerf 0 the
torch follows the drawn line.

The written program is parsed again by an independent reader that replays the
moves and checks the cut length, the number of pierces, the extents and that
every arc's radius is consistent at both ends (the most common controller
error). Nothing here replaces dry-running the file in the machine's own
simulator before cutting.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field

from forgecad.core.errors import ExchangeError

Pt = tuple[float, float]
TOL = 1e-4


@dataclass
class CutSettings:
    feed: float = 2000.0            # mm/min while cutting
    pierce_delay: float = 0.5       # s dwell after torch on
    lead_in: float = 3.0            # mm, straight lead-in from the scrap side (0 = none)
    torch_on: str = "M3"
    torch_off: str = "M5"
    decimals: int = 4
    kerf: float = 0.0               # mm, width of the cut; 0 = follow the drawn line

    def check(self) -> None:
        if not (1.0 <= self.feed <= 100000.0):
            raise ExchangeError("The feed rate must be between 1 and 100000 mm/min.")
        if not (0.0 <= self.pierce_delay <= 60.0):
            raise ExchangeError("The pierce delay must be between 0 and 60 seconds.")
        if not (0.0 <= self.lead_in <= 100.0):
            raise ExchangeError("The lead-in must be between 0 and 100 mm.")
        if not (0.0 <= self.kerf <= 20.0):
            raise ExchangeError("The kerf must be between 0 and 20 mm.")
        for code in (self.torch_on, self.torch_off):
            if not re.fullmatch(r"[MG]\d{1,3}(\.\d)?( [A-Z]-?\d+(\.\d+)?)*", code):
                raise ExchangeError(f"'{code}' is not a plain M or G code (e.g. M3, M5, M62 P1).")


# --- segments: ("L", p, q) or ("A", centre, r, p, q, ccw) ---------------------
def _rev(s):
    return ("L", s[2], s[1]) if s[0] == "L" else ("A", s[1], s[2], s[4], s[3], not s[5])


def _start(s) -> Pt:
    return s[1] if s[0] == "L" else s[3]


def _end(s) -> Pt:
    return s[2] if s[0] == "L" else s[4]


def _sweep(s) -> float:
    (cx, cy), _r, p, q, ccw = s[1:]
    a0, a1 = math.atan2(p[1] - cy, p[0] - cx), math.atan2(q[1] - cy, q[0] - cx)
    d = (a1 - a0) % (2 * math.pi) if ccw else (a0 - a1) % (2 * math.pi)
    return d or 2 * math.pi


def seg_length(s) -> float:
    return math.dist(s[1], s[2]) if s[0] == "L" else s[2] * _sweep(s)


def _samples(s, n: int = 12) -> list[Pt]:
    if s[0] == "L":
        return [s[1]]
    (cx, cy), r, p, _q, ccw = s[1:]
    a0, sw = math.atan2(p[1] - cy, p[0] - cx), _sweep(s) * (1 if ccw else -1)
    return [(cx + r * math.cos(a0 + sw * i / n), cy + r * math.sin(a0 + sw * i / n)) for i in range(n)]


def to_segments(entities) -> list[list]:
    """Entities -> list of segment groups; circles become their own closed group."""
    loose, circles = [], []
    for e in entities:
        kind = e[0]
        if kind == "line":
            if math.dist(e[1], e[2]) > TOL:
                loose.append(("L", tuple(e[1]), tuple(e[2])))
        elif kind == "poly":
            pts = [tuple(p) for p in e[1]]
            loose += [("L", a, b) for a, b in zip(pts, pts[1:]) if math.dist(a, b) > TOL]
        elif kind == "arc":
            (cx, cy), r = e[1], e[2]
            a0, a1 = math.radians(e[3]), math.radians(e[4])
            p = (cx + r * math.cos(a0), cy + r * math.sin(a0))
            q = (cx + r * math.cos(a1), cy + r * math.sin(a1))
            loose.append(("A", (cx, cy), r, p, q, True))
        elif kind == "circle":
            (cx, cy), r = e[1], e[2]
            p, q = (cx + r, cy), (cx - r, cy)
            circles.append([("A", (cx, cy), r, p, q, True), ("A", (cx, cy), r, q, p, True)])
    return [*chain(loose), *circles]


def chain(segments) -> list[list]:
    left = list(segments)
    out = []
    while left:
        path = [left.pop(0)]
        for _direction in range(2):
            grown = True
            while grown and math.dist(_end(path[-1]), _start(path[0])) > TOL:
                grown = False
                for i, s in enumerate(left):
                    if math.dist(_start(s), _end(path[-1])) <= TOL:
                        path.append(left.pop(i))
                        grown = True
                        break
                    if math.dist(_end(s), _end(path[-1])) <= TOL:
                        path.append(_rev(left.pop(i)))
                        grown = True
                        break
            if math.dist(_end(path[-1]), _start(path[0])) <= TOL:
                break
            path = [_rev(s) for s in reversed(path)]      # try growing from the other end
        out.append(path)
    return out


def is_closed(path) -> bool:
    return math.dist(_end(path[-1]), _start(path[0])) <= TOL


def polygon(path) -> list[Pt]:
    return [p for s in path for p in _samples(s)]


def signed_area(path) -> float:
    pts = polygon(path)
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))


def _inside(pt: Pt, poly: list[Pt]) -> bool:
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


@dataclass
class Contour:
    path: list
    depth: int = 0
    closed: bool = True

    @property
    def is_hole(self) -> bool:
        return self.depth % 2 == 1


def plan(entities) -> tuple[list[Contour], list[str]]:
    """Chain, nest, orient and order contours for cutting."""
    notes: list[str] = []
    groups = to_segments(entities)
    if not groups:
        raise ExchangeError("There is nothing to cut.")
    closed = [Contour(p) for p in groups if is_closed(p)]
    opened = [Contour(p, closed=False) for p in groups if not is_closed(p)]
    polys = [polygon(c.path) for c in closed]
    for i, c in enumerate(closed):
        probe = polys[i][0]
        c.depth = sum(1 for j, poly in enumerate(polys) if j != i and _inside(probe, poly))
        want_ccw = c.is_hole
        if (signed_area(c.path) > 0) != want_ccw:
            c.path = [_rev(s) for s in reversed(c.path)]
    if opened:
        notes.append(f"{len(opened)} open path(s) will be cut as single lines without a lead-in; "
                     "check that is intended (a closed outline was expected).")
    ordered, pos = [], (0.0, 0.0)
    for depth in sorted({c.depth for c in closed}, reverse=True):
        level = [c for c in closed if c.depth == depth]
        while level:
            nxt = min(level, key=lambda c: math.dist(pos, _start(c.path[0])))
            level.remove(nxt)
            ordered.append(nxt)
            pos = _start(nxt.path[0])
    return ordered + opened, notes


# --- writing -------------------------------------------------------------------
def _lead_in(c: Contour, length: float) -> Pt | None:
    if length <= 0 or not c.closed:
        return None
    s = c.path[0]
    p = _start(s)
    if s[0] == "L":
        tx, ty = s[2][0] - p[0], s[2][1] - p[1]
    else:
        (cx, cy), ccw = s[1], s[5]
        rx, ry = p[0] - cx, p[1] - cy
        tx, ty = (-ry, rx) if ccw else (ry, -rx)
    n = math.hypot(tx, ty)
    if n < 1e-12:
        return None
    # Keep the lead-in well inside small holes.
    size = math.sqrt(abs(signed_area(c.path)) / math.pi)
    length = min(length, 0.5 * size) if c.is_hole else length
    left = (-ty / n, tx / n)                     # scrap is on the left of travel
    return (p[0] + left[0] * length, p[1] + left[1] * length)


def path_entities(path) -> list:
    """Segments back to 2D entities (arcs counter-clockwise, as in exchange/dxf.py)."""
    out = []
    for s in path:
        if s[0] == "L":
            out.append(("line", s[1], s[2]))
            continue
        (cx, cy), r, p, q, ccw = s[1:]
        start, end = (p, q) if ccw else (q, p)
        out.append(("arc", (cx, cy), r, math.degrees(math.atan2(start[1] - cy, start[0] - cx)) % 360.0,
                    math.degrees(math.atan2(end[1] - cy, end[0] - cx)) % 360.0))
    return out


def kerf_compensate(entities, kerf: float, offsetter) -> list:
    """Outlines grown and holes shrunk by half the kerf, using the kernel's offset."""
    contours, _notes = plan(entities)
    out = []
    for c in contours:
        if not c.closed:
            raise ExchangeError("Kerf compensation needs closed outlines; this drawing has open paths.")
        moved = offsetter(path_entities(c.path), -kerf / 2 if c.is_hole else kerf / 2, "round")
        if not moved:
            raise ExchangeError(f"A hole or slot is narrower than the {kerf:g} mm kerf, so it cannot be cut.")
        out += moved
    return out


def write_gcode(entities, path: str, settings: CutSettings | None = None, title: str = "", offsetter=None) -> dict:
    settings = settings or CutSettings()
    settings.check()
    if settings.kerf > 0:
        if offsetter is None:
            raise ExchangeError("Kerf compensation needs the geometry kernel's offset.")
        entities = kerf_compensate(entities, settings.kerf, offsetter)
    contours, notes = plan(entities)
    d = settings.decimals

    def f0(v: float) -> str:
        text = f"{v:.{d}f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text

    lines = [f"(ForgeCAD profile cutting program{': ' + title if title else ''})",
             "(DRY-RUN THIS FILE IN YOUR CONTROLLER'S SIMULATOR BEFORE CUTTING)",
             ("(Units mm, absolute. Kerf compensation: path offset "
              f"{f0(settings.kerf / 2)} mm into the scrap for a {f0(settings.kerf)} mm kerf.)" if settings.kerf > 0
              else "(Units mm, absolute. No kerf compensation: the torch follows the drawn line.)"),
             f"(Feed {f0(settings.feed)} mm/min, pierce delay {f0(settings.pierce_delay)} s, "
             f"lead-in {f0(settings.lead_in)} mm, {len(contours)} contour(s))",
             "G21", "G90", "G17", "G40", "G94"]
    cut_len = 0.0
    pierces = 0
    moves = 0
    for n, c in enumerate(contours, start=1):
        start = _start(c.path[0])
        lead = _lead_in(c, settings.lead_in)
        kind = "hole" if c.is_hole else ("outline" if c.closed else "open path")
        lines.append(f"(Contour {n}: {kind})")
        first = lead or start
        lines.append(f"G0 X{f0(first[0])} Y{f0(first[1])}")
        lines.append(settings.torch_on)
        pierces += 1
        if settings.pierce_delay > 0:
            lines.append(f"G4 P{f0(settings.pierce_delay)}")
        lines.append(f"G1 X{f0(start[0])} Y{f0(start[1])} F{f0(settings.feed)}" if lead else f"F{f0(settings.feed)}")
        if lead:
            cut_len += math.dist(lead, start)
        for s in c.path:
            if s[0] == "L":
                lines.append(f"G1 X{f0(s[2][0])} Y{f0(s[2][1])}")
            else:
                (cx, cy), _r, p, q, ccw = s[1:]
                for a, b in _split_arc(s):
                    lines.append(f"{'G3' if ccw else 'G2'} X{f0(b[0])} Y{f0(b[1])} I{f0(cx - a[0])} J{f0(cy - a[1])}")
            cut_len += seg_length(s)
            moves += 2
        lines.append(settings.torch_off)
    lines += ["G0 X0 Y0", "M30", ""]
    text = "\n".join(lines)
    try:
        with open(path, "w", encoding="ascii", newline="\n") as fh:
            fh.write(text)
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc

    check = simulate(open(path, encoding="ascii").read(), settings)
    problems = []
    if check["pierces"] != pierces:
        problems.append(f"{check['pierces']} pierces read back, {pierces} written")
    # Each written coordinate is rounded to `decimals`, so allow that much per move.
    if abs(check["cut_length"] - cut_len) > 3 * 10 ** -d * (moves + len(contours)) + 1e-6 * cut_len:
        problems.append(f"cut length {check['cut_length']:.3f} mm read back, {cut_len:.3f} mm planned")
    problems += check["errors"]
    if problems:
        raise ExchangeError(f"G-code verification failed for '{os.path.basename(path)}': " + "; ".join(problems) + ".")
    x0, y0, x1, y1 = check["extents"]
    return {"contours": len(contours), "pierces": pierces, "cut_length": cut_len, "extents": check["extents"],
            "notes": notes,
            "summary": (f"Wrote and checked {os.path.basename(path)} (G-code): {len(contours)} contours, "
                        f"{pierces} pierces, {cut_len:.1f} mm of cut, about "
                        f"{cut_len / settings.feed + pierces * settings.pierce_delay / 60:.1f} min at the set feed. "
                        f"Cut area X {x0:.2f} to {x1:.2f}, Y {y0:.2f} to {y1:.2f} mm. "
                        "Dry-run it in your controller's simulator before cutting.")}


def _split_arc(s) -> list[tuple[Pt, Pt]]:
    """Arcs of more than 180 degrees are split in two (full circles included)."""
    (cx, cy), r, p, q, ccw = s[1:]
    sw = _sweep(s)
    if sw <= math.pi + 1e-9:
        return [(p, q)]
    a0 = math.atan2(p[1] - cy, p[0] - cx)
    am = a0 + (sw / 2 if ccw else -sw / 2)
    m = (cx + r * math.cos(am), cy + r * math.sin(am))
    return [(p, m), (m, q)]


# --- independent read-back ----------------------------------------------------
_WORD = re.compile(r"([A-Z])\s*(-?\d+(?:\.\d*)?|-?\.\d+)")


def simulate(text: str, settings: CutSettings) -> dict:
    """Replay a program: cut length while the torch is on, pierces, extents, arc checks."""
    x = y = 0.0
    on = False
    mode = None
    cut = 0.0
    pierces = 0
    errors: list[str] = []
    xs, ys = [], []
    on_code, off_code = settings.torch_on.split()[0], settings.torch_off.split()[0]
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = re.sub(r"\(.*?\)", "", raw).strip().upper()
        if not line:
            continue
        if line.split()[0] == on_code:
            on, pierces = True, pierces + 1
            continue
        if line.split()[0] == off_code:
            on = False
            continue
        words = dict((k, float(v)) for k, v in _WORD.findall(line))
        if "G" in words and words["G"] in (0, 1, 2, 3):
            mode = int(words["G"])
        if "X" not in words and "Y" not in words:
            continue
        nx, ny = words.get("X", x), words.get("Y", y)
        if mode in (2, 3):
            if "I" not in words and "J" not in words:
                errors.append(f"line {lineno}: arc without I/J")
                continue
            cx, cy = x + words.get("I", 0.0), y + words.get("J", 0.0)
            r0, r1 = math.hypot(x - cx, y - cy), math.hypot(nx - cx, ny - cy)
            if abs(r0 - r1) > 2e-3:
                errors.append(f"line {lineno}: arc radius differs at its ends ({r0:.4f} vs {r1:.4f} mm)")
            a0, a1 = math.atan2(y - cy, x - cx), math.atan2(ny - cy, nx - cx)
            sweep = (a1 - a0) % (2 * math.pi) if mode == 3 else (a0 - a1) % (2 * math.pi)
            if sweep < 1e-9 and math.dist((x, y), (nx, ny)) < 1e-9:
                sweep = 2 * math.pi
            length = r0 * sweep
            for k in range(9):
                a = a0 + (sweep if mode == 3 else -sweep) * k / 8
                if on:
                    xs.append(cx + r0 * math.cos(a))
                    ys.append(cy + r0 * math.sin(a))
        elif mode in (0, 1):
            length = math.dist((x, y), (nx, ny))
            if mode == 0 and on:
                errors.append(f"line {lineno}: rapid move with the torch on")
        else:
            errors.append(f"line {lineno}: move without a motion mode")
            length = 0.0
        if on and mode != 0:
            cut += length
            xs += [x, nx]
            ys += [y, ny]
        x, y = nx, ny
    if on:
        errors.append("the program ends with the torch on")
    extents = (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 0.0, 0.0)
    return {"cut_length": cut, "pierces": pierces, "extents": extents, "errors": errors}


def exact_area(path) -> float:
    """Signed area of a closed path of lines and arcs (Green's theorem; arcs exact)."""
    total = 0.0
    for s in path:
        if s[0] == "L":
            (x1, y1), (x2, y2) = s[1], s[2]
            total += x1 * y2 - x2 * y1
        else:
            (cx, cy), r, p, q, ccw = s[1:]
            sweep = _sweep(s) * (1 if ccw else -1)
            # integral of (x dy - y dx) along the arc = cx*(qy - py) - cy*(qx - px) + r^2 * sweep
            total += cx * (q[1] - p[1]) - cy * (q[0] - p[0]) + r * r * sweep
    return total / 2


def region_area(entities) -> tuple[float, int]:
    """Area enclosed by closed contours (holes subtract, islands add) and the number of open paths."""
    contours, _notes = plan(entities)
    area = sum(exact_area(c.path) for c in contours if c.closed)
    # plan() orients outlines clockwise (negative) and holes counter-clockwise (positive).
    area = -area
    return area, sum(1 for c in contours if not c.closed)
