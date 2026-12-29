# SPDX-License-Identifier: AGPL-3.0-or-later
"""Motion studies: drive one mate's offset or angle through a range (mates coupled to it
by gears, racks, screws or cams follow), solve the assembly at
each step (each step starts from the last, so the parts move continuously) and check where
parts collide. Answers "how far can this slide / turn before it hits something?"."""

from __future__ import annotations

import copy

import numpy as np

from forgecad.assembly.model import Assembly, AssemblyError, interference, load_parts, solve
from forgecad.kernel.interface import GeometryKernel

DRIVABLE = {"mate", "align", "axial", "angle", "turn", "connect", "tangent"}
TURNING = ("angle", "turn")


def drivable_mates(assembly: Assembly) -> list[int]:
    return [i for i, m in enumerate(assembly.mates) if m.kind in DRIVABLE]


def sweep(assembly: Assembly, kernel: GeometryKernel, mate_index: int, start: float, end: float, steps: int,
          parts: dict | None = None, tol: float = 1e-3, keep_frames: bool = False) -> dict:
    """Step mate `mate_index` from `start` to `end` in `steps` equal steps (both ends
    included). Returns {"values", "clashes" (per step: [(a, b, shared mm^3)]), "problems"
    (per step), "clear" (ranges with no clash), "first_clash", "summary", "frames" (placed
    shapes per step, if asked), "followers" ({mate index: its value at each step})}. The assembly is left as it was."""
    if not 0 <= mate_index < len(assembly.mates):
        raise AssemblyError("Choose a mate to drive.")
    mate = assembly.mates[mate_index]
    if mate.kind not in DRIVABLE:
        raise AssemblyError(f"A {mate.kind} mate has no offset or angle to drive.")
    if not isinstance(steps, int) or not 1 <= steps <= 500:
        raise AssemblyError("Use between 1 and 500 steps.")
    if start == end:
        raise AssemblyError("The start and end values are the same.")
    lead = next((c for c in assembly.couplings if c["follower"] == mate_index), None)
    if lead is not None:
        d = assembly.mates[lead["driver"]]
        raise AssemblyError(f"That mate follows the {d.kind} mate between {d.a} and {d.b} through a "
                            f"{lead['kind']} coupling: drive that one instead.")
    parts = parts or load_parts(assembly, kernel)
    assembly.apply_couplings()
    saved_offsets = [m.offset for m in assembly.mates]
    saved_places = {c.name: copy.deepcopy(c.placement) for c in assembly.components}
    values = [float(v) for v in np.linspace(start, end, steps + 1)]
    clashes, problems, frames, followers = [], [], [], {}
    try:
        for v in values:
            mate.offset = v
            for i in assembly.apply_couplings():
                followers.setdefault(i, []).append(assembly.mates[i].offset)
            result = solve(assembly, kernel, parts)
            clashes.append(interference(kernel, result["placed"], tol))
            problems.append(list(result["problems"]))
            if keep_frames:
                frames.append(result["placed"])
    finally:
        for m, value in zip(assembly.mates, saved_offsets):
            m.offset = value
        for c in assembly.components:
            c.placement = saved_places[c.name]
    unit = "°" if mate.kind in TURNING else " mm"
    clear, run = [], None
    for v, c, p in zip(values, clashes, problems):
        ok = not c and not p
        if ok and run is None:
            run = [v, v]
        elif ok:
            run[1] = v
        elif run is not None:
            clear.append(tuple(run))
            run = None
    if run is not None:
        clear.append(tuple(run))
    first = next((v for v, c in zip(values, clashes) if c), None)
    stuck = next((v for v, p in zip(values, problems) if p), None)
    lines = [f"Drove the {mate.kind} mate between {mate.a} and {mate.b} from {start:g} to {end:g}{unit} "
             f"in {steps} steps."]
    for i, seen in followers.items():
        f = assembly.mates[i]
        lines.append(f"The {f.kind} mate between {f.a} and {f.b} followed from {seen[0]:g} to {seen[-1]:g}"
                     f"{'°' if f.kind in TURNING else ' mm'}.")
    if first is None and stuck is None:
        lines.append("No collisions and every mate held all the way.")
    else:
        if first is not None:
            worst = max((c for cs in clashes for c in cs), key=lambda c: c[2])
            lines.append(f"First collision at {first:g}{unit}: {worst[0]} and {worst[1]} (worst overlap "
                         f"{worst[2]:.3g} mm³).")
        if stuck is not None:
            lines.append(f"From {stuck:g}{unit} the mates cannot all hold: "
                         f"{next(p for p in problems if p)[0]}")
        lines.append("Clear: " + (", ".join(f"{a:g} to {b:g}{unit}" for a, b in clear) if clear else "nowhere") + ".")
    return {"values": values, "clashes": clashes, "problems": problems, "clear": clear, "first_clash": first,
            "summary": " ".join(lines), "frames": frames, "followers": followers}
