# SPDX-License-Identifier: AGPL-3.0-or-later
"""3D roughing: step-down (Z-level) raster clearing of a block of stock down to the part,
leaving an even allowance for the finishing pass.

At each level, from the top of the stock down in equal step-downs, the tool runs
parallel passes at that height wherever the part (grown by the allowance, as the
drop-cutter sees it) lies below the level, and lifts clear over the rest. The stock is
the part's box plus the margin. Every cutting point is checked above the
allowance-grown surface, and after the last level no more than one step-down of
material is left above it (the steps on sloped walls), which the finishing pass takes.

Each cut enters the stock by a ramp along its own line (down a step-down at the ramp
angle, to and fro), or by a helix where there is room for the circle, at the plunge
feed; only where neither fits (a cut shorter than a few hundredths of a millimetre per
degree) does the tool plunge straight down, and those are counted in the notes.

Rest machining (`after`): a second pass with a smaller cutter that cuts only where the
earlier, larger cutter left stock. The stock left is worked out from the earlier
pass's own levels: under each place that cutter reached, down to the level it reached
there, over the cutter's footprint (flat, or the ball's curve). The smaller cutter then
runs, level by level, only where some of that stock is within its own footprint.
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
    entry: str = "ramp"          # into the stock: "ramp" | "helix" | "plunge"
    ramp_angle: float = 3.0      # degrees below level, for ramps and helices
    helix_diameter: float | None = None   # of the tool centre's circle; default 0.75 x the cutter
    rest_min: float = 0.05       # rest machining: stock thinner than this is left for finishing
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


def _check_settings(tool: Tool, s: RoughSettings) -> None:
    if not s.stepdown > 0 or not s.stepover > 0 or not s.step > 0 or s.allowance < 0:
        raise ExchangeError("Step-down, stepover and step must be greater than zero; the allowance not negative.")
    if s.stepover > tool.diameter:
        raise ExchangeError("The stepover is larger than the cutter; it would leave ridges of stock.")
    if s.direction not in ("X", "Y"):
        raise ExchangeError("Passes run along X or Y.")
    if s.entry not in ("ramp", "helix", "plunge"):
        raise ExchangeError("The tool enters by a ramp, a helix or a straight plunge.")
    if not 0.1 <= s.ramp_angle <= 45.0:
        raise ExchangeError("The ramp angle is between 0.1 and 45 degrees.")
    if s.helix_diameter is not None and not 0 < s.helix_diameter <= 2 * tool.diameter:
        raise ExchangeError("The helix is larger than zero and at most twice the cutter across.")


def _levels(lo, hi, s: RoughSettings) -> tuple[float, float, list]:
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
    return top, floor, levels


def _footprint(tool: Tool, cell: float) -> list[tuple[int, int, float]]:
    """(dx, dy, lift) for every raster cell under the cutter: how far above its tip the
    cutter's surface is there (0 all over a flat end; the ball's curve)."""
    n = int(math.floor(tool.radius / cell + 1e-9))
    out = []
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            d2 = (i * i + j * j) * cell * cell
            if d2 <= tool.radius ** 2 + 1e-12:
                lift = 0.0 if tool.kind == "flat" else tool.radius - math.sqrt(max(tool.radius ** 2 - d2, 0.0))
                out.append((i, j, lift))
    return out


def _spread(field: np.ndarray, footprint, lowest: bool, pad: float) -> np.ndarray:
    """Over the footprint: the lowest of field + lift (what a cutter leaves) or the highest
    of field - lift (what a cutter would meet)."""
    n = max(max(abs(i), abs(j)) for i, j, _l in footprint)
    big = np.pad(field, n, constant_values=pad)
    out = np.full(field.shape, np.inf if lowest else -np.inf)
    ny, nx = field.shape
    for i, j, lift in footprint:
        part = big[n + j:n + j + ny, n + i:n + i + nx]
        out = np.minimum(out, part + lift) if lowest else np.maximum(out, part - lift)
    return out


class Stock:
    """The stock an earlier roughing pass left, on a raster: `height` is its top there."""

    def __init__(self, triangles, tool: Tool, settings: RoughSettings, cell: float):
        _check_settings(tool, settings)
        tris = as_array(triangles)
        lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
        top, _floor, levels = _levels(lo, hi, settings)
        margin = tool.radius if settings.margin is None else settings.margin
        x0, x1, y0, y1 = lo[0] - margin, hi[0] + margin, lo[1] - margin, hi[1] + margin
        while ((x1 - x0) / cell + 1) * ((y1 - y0) / cell + 1) > 400_000:
            cell *= 1.5                              # a coarser picture of the stock: still on the safe side
        self.cell, self.x0, self.y0, self.top = cell, x0, y0, top
        xs = x0 + cell * np.arange(int(math.ceil((x1 - x0) / cell)) + 1)
        ys = y0 + cell * np.arange(int(math.ceil((y1 - y0) / cell)) + 1)
        gx, gy = np.meshgrid(xs, ys)
        grown = Tool(tool.kind, tool.diameter + 2 * settings.allowance)
        h = (drop_cutter(tris, grown, np.column_stack([gx.ravel(), gy.ravel()])) + settings.allowance).reshape(gx.shape)
        reached = np.full(h.shape, top)              # the lowest level the cutter's tip got to at each place
        for z in levels:
            reached = np.where(h <= z + 1e-9, z, reached)
        self.height = _spread(reached, _footprint(tool, cell), True, top)

    def meets(self, tool: Tool, own_best: np.ndarray | None = None, least: float = 0.0) -> np.ndarray:
        """The highest stock a cutter with its tip at each raster place would touch (taken
        over one cell more than its footprint, so places between the raster are covered).
        With `own_best` (the stock this cutter would leave at best, working everywhere it
        fits), only stock standing more than `least` above that counts: what no pass of
        this cutter can take, such as the finishing allowance on a wall, is not a reason
        to go there."""
        worth = self.height if own_best is None else np.where(self.height > own_best + least, self.height, -np.inf)
        wide = Tool(tool.kind, tool.diameter + 2 * self.cell)
        return _spread(worth, _footprint(wide, self.cell), False, -np.inf)

    def at(self, field: np.ndarray, pts) -> np.ndarray:
        pts = np.asarray(pts, float).reshape(-1, 2)
        i = np.rint((pts[:, 0] - self.x0) / self.cell).astype(int)
        j = np.rint((pts[:, 1] - self.y0) / self.cell).astype(int)
        inside = (i >= 0) & (j >= 0) & (i < field.shape[1]) & (j < field.shape[0])
        out = np.full(len(pts), -np.inf)             # beyond the stock block there is nothing
        out[inside] = field[j[inside], i[inside]]
        return out


def _own_best(tris, tool: Tool, s: RoughSettings, like: Stock) -> np.ndarray:
    """The stock this cutter would leave working everywhere it fits, on `like`'s raster."""
    ys, xs = like.height.shape
    gx, gy = np.meshgrid(like.x0 + like.cell * np.arange(xs), like.y0 + like.cell * np.arange(ys))
    lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
    top, _floor, levels = _levels(lo, hi, s)
    grown = Tool(tool.kind, tool.diameter + 2 * s.allowance)
    h = (drop_cutter(tris, grown, np.column_stack([gx.ravel(), gy.ravel()])) + s.allowance).reshape(gx.shape)
    reached = np.full(h.shape, top)
    for z in levels:
        reached = np.where(h <= z + 1e-9, z, reached)
    return _spread(reached, _footprint(tool, like.cell), True, top)


def _ramp(seg: np.ndarray, z: float, above: float, s: RoughSettings) -> np.ndarray | None:
    """Down from `above` to the cut's level along its own line, to and fro, ending at its start."""
    length = float(np.linalg.norm(seg[-1, :2] - seg[0, :2]))
    drop = above - z
    if length < 1e-6 or drop <= 1e-9:
        return None
    reach = min(length, max(drop / math.tan(math.radians(s.ramp_angle)) / 2.0, 1e-6))
    legs = 2 * int(math.ceil(drop / (2.0 * reach * math.tan(math.radians(s.ramp_angle))) - 1e-9))
    if legs > 200:
        return None                                  # too short a cut to ramp in
    far = seg[0, :2] + (seg[-1, :2] - seg[0, :2]) * (reach / length)
    pts = [(seg[0, 0], seg[0, 1], above)]
    for k in range(1, legs + 1):
        x, y = far if k % 2 else seg[0, :2]
        pts.append((x, y, above - drop * k / legs))
    return np.array(pts)


PER_TURN = 24       # straight moves to a turn of a helix


def _helix_circle(seg: np.ndarray, s: RoughSettings, tool: Tool) -> np.ndarray:
    """One turn of the helix beside the cut's start: its circle touches the start, on the
    cut's side; the first point is the start itself."""
    r = (0.75 * tool.diameter if s.helix_diameter is None else s.helix_diameter) / 2.0
    d = seg[-1, :2] - seg[0, :2]
    n = np.linalg.norm(d)
    d = d / n if n > 1e-9 else np.array([1.0, 0.0])
    ang = math.atan2(-d[1], -d[0]) + 2 * math.pi * np.arange(PER_TURN) / PER_TURN
    return seg[0, :2] + r * d + r * np.column_stack([np.cos(ang), np.sin(ang)])


def _helix(circle: np.ndarray, z: float, above: float, s: RoughSettings) -> np.ndarray | None:
    """Down the helix from `above` to the level, then one level turn, back at the start."""
    drop = above - z
    if drop <= 1e-9:
        return None
    r = float(np.linalg.norm(circle[0] - circle[PER_TURN // 2])) / 2.0
    turns = max(1, int(math.ceil(drop / (2 * math.pi * r * math.tan(math.radians(s.ramp_angle))) - 1e-9)))
    k = np.arange(0, (turns + 1) * PER_TURN + 1)
    return np.column_stack([circle[k % PER_TURN], np.maximum(above - drop * k / (turns * PER_TURN), z)])


def rough(triangles, tool: Tool, settings: RoughSettings | None = None,
          after: tuple[Tool, RoughSettings] | None = None) -> list[tuple[float, list[np.ndarray]]]:
    """[(level z, [cuts])], each cut a (K, 3) array of tool-tip points: its way into the
    stock (above the level), then the run at the level; top level first, zig-zag across.
    `after` (cutter, settings) of an earlier roughing pass makes this a rest-machining
    pass: it cuts only where that pass left stock. `settings.notes` tells what was done."""
    s = settings or RoughSettings()
    _check_settings(tool, s)
    tris = as_array(triangles)
    lo, hi, rows = _grid(tris, tool, s)
    top, floor, levels = _levels(lo, hi, s)
    s.notes.clear()
    meets = None
    if after is not None:
        if after[0].diameter <= tool.diameter:
            raise ExchangeError("Rest machining uses a smaller cutter than the pass before it.")
        stock = Stock(tris, after[0], after[1], s.step)
        field = stock.meets(tool, _own_best(tris, tool, s, stock), s.rest_min)
        meets = [stock.at(field, pts) for pts, _h in rows]
    grown = Tool(tool.kind, tool.diameter + 2 * s.allowance)
    out = []
    entries = {"ramp": 0, "helix": 0, "plunge": 0}
    above = top
    for z in levels:
        runs_here = []
        for i, (pts, h) in enumerate(rows):
            free = h <= z + 1e-9                         # the tool may sit at this level here
            if meets is not None:
                free &= meets[i] > z + s.rest_min        # and there is stock to cut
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
                runs_here.append(seg)
        room = None
        if s.entry == "helix" and runs_here:             # where the tool can go all round at this level
            circles = [_helix_circle(seg, s, tool) for seg in runs_here]
            reach = drop_cutter(tris, grown, np.concatenate(circles)) + s.allowance
            room = (reach.reshape(len(circles), PER_TURN) <= z + 1e-9).all(axis=1)
        # a run that starts a stepover from where the last one ended is reached by cutting
        # across at this level, when the tool can go that way: no lift, no new entry
        linked = [None] * len(runs_here)
        spans, where = [], []
        for n in range(1, len(runs_here)):
            a, b = runs_here[n - 1][-1, :2], runs_here[n][0, :2]
            gap = float(np.linalg.norm(b - a))
            if 1e-9 < gap <= 1.6 * s.stepover:
                k = max(2, int(math.ceil(gap / s.step)) + 1)
                spans.append(a + np.outer(np.linspace(0.0, 1.0, k), b - a))
                where.append(n)
        if spans:
            reach = drop_cutter(tris, grown, np.concatenate(spans)) + s.allowance
            at = 0
            for n, span in zip(where, spans):
                if (reach[at:at + len(span)] <= z + 1e-9).all():
                    linked[n] = np.column_stack([span[1:-1], np.full(len(span) - 2, z)])
                at += len(span)
        cuts = []
        for n, seg in enumerate(runs_here):
            if linked[n] is not None:
                cuts[-1] = np.vstack([cuts[-1], linked[n], seg])
                continue
            way = None
            if room is not None and room[n]:
                way = _helix(circles[n], z, above, s)
                entries["helix"] += way is not None
            if way is None and s.entry != "plunge":
                way = _ramp(seg, z, above, s)
                entries["ramp"] += way is not None
            entries["plunge"] += way is None
            cuts.append(seg if way is None else np.vstack([way, seg]))
        if cuts:
            out.append((z, cuts))
        above = z
    if after is not None:
        s.notes.append(f"Rest machining after a {after[0].kind} D{after[0].diameter:g} cutter: cuts only where it "
                       f"left more than {s.rest_min:g} mm.")
    said = [f"{n} by {kind}" for kind, n in entries.items() if n and kind != "plunge"]
    if entries["plunge"]:
        said.append(f"{entries['plunge']} straight down" + ("" if s.entry == "plunge" else " (no room to ramp)"))
    s.notes.append("Entries into the stock: " + (", ".join(said) or "none") + ".")
    return out


def check(triangles, tool: Tool, levels, settings: RoughSettings | None = None,
          after: tuple[Tool, RoughSettings] | None = None) -> dict:
    """{"gouge": deepest cut into the allowance-grown part (0 = none), "left": most stock
    left above it (at most a step-down where walls slope), "deepest_entry": the most stock
    under the tool's centre where any cut goes in (at most a step-down)}, on the cutting grid.
    For a rest pass (`after`) the stock is what the earlier pass left."""
    s = settings or RoughSettings()
    tris = as_array(triangles)
    stock = Stock(tris, after[0], after[1], s.step) if after is not None else None
    pts = np.concatenate([c[:, :2] for _z, cuts in levels for c in cuts])
    zs = np.concatenate([c[:, 2] for _z, cuts in levels for c in cuts])
    grown = Tool(tool.kind, tool.diameter + 2 * s.allowance)
    h = drop_cutter(tris, grown, pts) + s.allowance
    gouge = float(max(0.0, (h - zs).max()))
    lo, hi, rows = _grid(tris, tool, s)
    top = hi[2] if s.stock_top is None else s.stock_top
    floor = lo[2] if s.floor is None else s.floor
    # the stock under the tool's centre, place by place, as the cuts are made in order
    height = {}
    for p, _hh in rows:
        before = np.full(len(p), top) if stock is None else np.minimum(stock.at(stock.height, p), top)
        height.update(zip(map(tuple, np.round(p, 6)), before))
    deepest = 0.0
    for z, cuts in levels:
        for c in cuts:
            run = c[c[:, 2] <= z + 1e-9]
            keys = list(map(tuple, np.round(run[:, :2], 6)))
            deepest = max(deepest, float(height.get(keys[0], top) - z))      # stock gone down through on the way in
            for key in keys:
                if key in height:
                    height[key] = min(height[key], z)
    left = 0.0
    for p, hh in rows:
        for key, surface in zip(map(tuple, np.round(p, 6)), hh):
            left = max(left, height[key] - max(surface, floor))
    return {"gouge": gouge, "left": float(left), "deepest_entry": deepest}


def write_gcode(levels, path: str, tool: Tool, settings: RoughSettings | None = None, title: str = "") -> dict:
    """Roughing G-code (mm, absolute): each cut comes down fast to 1 mm above the stock,
    goes in at the plunge feed (ramp, helix or straight), runs at the cutting feed and
    lifts clear. The file is read back and every cutting move compared."""
    s = settings or RoughSettings()
    safe = levels[0][0] + s.stepdown + s.safe_z
    f = s.decimals

    def num(v):
        text = f"{v:.{f}f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    how = {"ramp": f"ramps in at {num(s.ramp_angle)} degrees", "helix": f"helix in at {num(s.ramp_angle)} degrees",
           "plunge": "plunges straight down: centre-cutting mill"}[s.entry]
    lines = ["%", f"(ForgeCAD 3D roughing{': ' + title if title else ''})",
             f"({tool.kind} end mill D{num(tool.diameter)}, step-down {num(s.stepdown)}, stepover {num(s.stepover)}, "
             f"allowance {num(s.allowance)})", f"(Z is the tool tip; {how})"]
    lines += [f"({note.replace('(', '[').replace(')', ']')})" for note in s.notes]
    lines += ["G21", "G90", "G17", "G94", f"S{num(s.spindle)} M3", f"G0 Z{num(safe)}"]
    meant = []
    cutting = entering = 0.0
    for level, cuts in levels:
        for c in cuts:
            x0, y0, z0 = c[0]
            near = min(safe, max(z0, level + s.stepdown) + 1.0)
            lines += [f"G0 X{num(x0)} Y{num(y0)}", f"G0 Z{num(near)}", f"G1 Z{num(z0)} F{num(s.plunge)}"]
            meant.append((x0, y0, z0))
            feed = s.plunge
            for k in range(1, len(c)):
                x, y, z = c[k]
                want = s.plunge if c[k - 1][2] > level + 1e-9 else s.feed      # still on the way in
                span = float(np.linalg.norm(c[k] - c[k - 1]))
                if want == s.plunge:
                    entering += span
                else:
                    cutting += span
                lines.append(f"G1 X{num(x)} Y{num(y)} Z{num(z)}" + (f" F{num(want)}" if want != feed else ""))
                feed = want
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
    return {"path": path, "levels": len(levels), "cuts": sum(len(c) for _z, c in levels), "length": cutting,
            "entry_length": entering, "minutes": cutting / s.feed + entering / s.plunge, "safe_z": safe}
