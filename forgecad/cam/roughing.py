# SPDX-License-Identifier: AGPL-3.0-or-later
"""3D roughing: step-down (Z-level) raster clearing of a block of stock down to the part,
leaving an even allowance for the finishing pass.

At each level, from the top of the stock down in equal step-downs, the tool runs
parallel passes at that height wherever the part (grown by the allowance, as the
drop-cutter sees it) lies below the level, and lifts clear over the rest. The stock is
the part's box plus the margin. Every cutting point is checked above the
allowance-grown surface, and after the last level no more than one step-down of
material is left above it (the steps on sloped walls), which the finishing pass takes.

Plunges go straight down at the plunge feed, so use a centre-cutting end mill.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from forgecad.cam.surface import Tool, as_array, drop_cutter
from forgecad.core.errors import ExchangeError


@dataclass
class RoughSettings:
    stepdown: float = 2.0        # mm between levels
    stepover: float = 3.0        # mm between passes (usually 40-60 % of the cutter)
    step: float = 0.5            # mm between surface samples along a pass
    allowance: float = 0.3       # mm of stock left on the part for finishing
    direction: str = "X"
    margin: float | None = None  # mm of stock beyond the part outline; default: the tool radius
    stock_top: float | None = None   # top of the stock; default: the top of the part
    floor: float | None = None   # lowest level; default: the bottom of the part
    safe_z: float = 5.0          # mm above the stock for moves between cuts
    feed: float = 1200.0
    plunge: float = 300.0
    spindle: float = 10000.0
    decimals: int = 4
    notes: list[str] = field(default_factory=list)


def _grid(tris, tool: Tool, s: RoughSettings):
    lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
    margin = tool.radius if s.margin is None else s.margin
    along, across = (0, 1) if s.direction == "X" else (1, 0)
    a0, a1 = lo[along] - margin, hi[along] + margin
    c0, c1 = lo[across] - margin, hi[across] + margin
    n_along = max(2, int(math.ceil((a1 - a0) / s.step)) + 1)
    n_across = max(1, int(math.ceil((c1 - c0) / s.stepover)) + 1)
    if n_along * n_across > 4_000_000:
        raise ExchangeError("That would be more than 4 million points; use a larger step or stepover.")
    av, cv = np.linspace(a0, a1, n_along), np.linspace(c0, c1, n_across)
    grown = Tool(tool.kind, tool.diameter + 2 * s.allowance)      # the part as the tool must stay off it
    rows = []
    for c in cv:
        pts = np.empty((n_along, 2))
        pts[:, along], pts[:, across] = av, c
        rows.append((pts, drop_cutter(tris, grown, pts) + s.allowance))
    return lo, hi, rows


def rough(triangles, tool: Tool, settings: RoughSettings | None = None) -> list[tuple[float, list[np.ndarray]]]:
    """[(level z, [cuts])], each cut a (K, 3) array of tool-tip points at that level, top
    level first, zig-zag across."""
    s = settings or RoughSettings()
    if not s.stepdown > 0 or not s.stepover > 0 or not s.step > 0 or s.allowance < 0:
        raise ExchangeError("Step-down, stepover and step must be greater than zero; the allowance not negative.")
    if s.stepover > tool.diameter:
        raise ExchangeError("The stepover is larger than the cutter; it would leave ridges of stock.")
    if s.direction not in ("X", "Y"):
        raise ExchangeError("Passes run along X or Y.")
    tris = as_array(triangles)
    lo, hi, rows = _grid(tris, tool, s)
    top = hi[2] if s.stock_top is None else s.stock_top
    floor = lo[2] if s.floor is None else s.floor
    if floor >= top:
        raise ExchangeError("The floor is at or above the top of the stock: nothing to rough.")
    levels = []
    z = top - s.stepdown
    while z > floor + 1e-9:
        levels.append(z)
        z -= s.stepdown
    levels.append(floor)
    out = []
    for z in levels:
        cuts = []
        for i, (pts, h) in enumerate(rows):
            free = h <= z + 1e-9                         # the tool may sit at this level here
            if not free.any():
                continue
            edges = np.flatnonzero(np.diff(np.concatenate([[0], free.astype(int), [0]])))
            runs = list(zip(edges[::2], edges[1::2]))
            if i % 2:
                runs = [(a, b) for a, b in reversed(runs)]
            for a, b in runs:
                seg = np.column_stack([pts[a:b], np.full(b - a, z)])
                if i % 2:
                    seg = seg[::-1]
                if len(seg) == 1:
                    seg = np.vstack([seg, seg])
                cuts.append(seg)
        if cuts:
            out.append((z, cuts))
    return out


def check(triangles, tool: Tool, levels, settings: RoughSettings | None = None) -> dict:
    """{"gouge": deepest cut into the allowance-grown part (0 = none), "left": most stock
    left above it (at most a step-down where walls slope)}, on the cutting grid."""
    s = settings or RoughSettings()
    tris = as_array(triangles)
    pts = np.concatenate([c[:, :2] for _z, cuts in levels for c in cuts])
    zs = np.concatenate([c[:, 2] for _z, cuts in levels for c in cuts])
    grown = Tool(tool.kind, tool.diameter + 2 * s.allowance)
    h = drop_cutter(tris, grown, pts) + s.allowance
    gouge = float(max(0.0, (h - zs).max()))
    lo, hi, rows = _grid(tris, tool, s)
    top = hi[2] if s.stock_top is None else s.stock_top
    floor = lo[2] if s.floor is None else s.floor
    lowest = {}
    for (x, y), z in zip(map(tuple, np.round(pts, 6)), zs):
        lowest[(x, y)] = min(z, lowest.get((x, y), np.inf))
    left = 0.0
    for p, hh in rows:
        for (x, y), surface in zip(map(tuple, np.round(p, 6)), hh):
            reach = max(surface, floor)
            cut = lowest.get((x, y), top)
            left = max(left, cut - reach)
    return {"gouge": gouge, "left": float(left)}


def write_gcode(levels, path: str, tool: Tool, settings: RoughSettings | None = None, title: str = "") -> dict:
    """Roughing G-code (mm, absolute): each cut plunges at its level, runs, and lifts clear.
    The file is read back and every cutting move compared."""
    s = settings or RoughSettings()
    top = max(c[:, 2].max() for _z, cuts in levels for c in cuts) + s.stepdown
    safe = top + s.safe_z
    f = s.decimals

    def num(v):
        text = f"{v:.{f}f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    lines = ["%", f"(ForgeCAD 3D roughing{': ' + title if title else ''})",
             f"({tool.kind} end mill D{num(tool.diameter)}, step-down {num(s.stepdown)}, stepover {num(s.stepover)}, "
             f"allowance {num(s.allowance)})", "(Z is the tool tip; plunges straight down: centre-cutting mill)",
             "G21", "G90", "G17", "G94", f"S{num(s.spindle)} M3", f"G0 Z{num(safe)}"]
    meant = []
    for _z, cuts in levels:
        for c in cuts:
            x0, y0, z0 = c[0]
            lines += [f"G0 X{num(x0)} Y{num(y0)}", f"G1 Z{num(z0)} F{num(s.plunge)}", f"F{num(s.feed)}"]
            meant.append((x0, y0, z0))
            for x, y, z in c[1:]:
                lines.append(f"G1 X{num(x)} Y{num(y)} Z{num(z)}")
                meant.append((x, y, z))
            lines.append(f"G0 Z{num(safe)}")
    lines += ["M5", "G0 X0 Y0", "M30", "%", ""]
    try:
        with open(path, "w", encoding="ascii", newline="\n") as fh:
            fh.write("\n".join(lines))
    except OSError as exc:
        raise ExchangeError(f"Could not write '{path}': {exc.strerror or exc}.") from exc
    from forgecad.cam.surface import read_moves
    with open(path, encoding="ascii") as fh:
        back = read_moves(fh.read())
    if len(back) != len(meant) or np.abs(np.asarray(back) - np.asarray(meant)).max() > 10 ** -f:
        raise ExchangeError("The G-code read back does not match the toolpath.")
    length = float(sum(np.linalg.norm(np.diff(c, axis=0), axis=1).sum() for _z, cuts in levels for c in cuts))
    return {"path": path, "levels": len(levels), "cuts": sum(len(c) for _z, c in levels), "length": length,
            "minutes": length / s.feed, "safe_z": safe}
