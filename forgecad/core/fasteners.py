# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fastener dimensions for generating screws, bolts and nuts.

Metric: ISO 4762 socket head cap screws, ISO 4017 hex head screws, ISO 7380 button
heads, ISO 10642 countersunk (90°), ISO 4032 hex nuts. Inch: ASME B18.3 socket head and
flat head (82°) cap screws, ASME B18.2.1 hex cap screws, ASME B18.2.2 hex nuts. Nominal
values in millimetres, rounded; they model a fastener for fit-up and drawings, not for
certifying one. Check them against your supplier's data before relying on a clearance.

Each entry: head diameter (or across flats for hex), head height, hex key / socket size
(across flats), socket depth. Nuts: across flats, thickness.
"""

from __future__ import annotations

from forgecad.core.threads import THREADS

IN = 25.4

# size: (head diameter, head height, socket across flats, socket depth)
SOCKET_HEAD = {
    "M2": (3.8, 2.0, 1.5, 1.0), "M2.5": (4.5, 2.5, 2.0, 1.1), "M3": (5.5, 3.0, 2.5, 1.3),
    "M4": (7.0, 4.0, 3.0, 2.0), "M5": (8.5, 5.0, 4.0, 2.5), "M6": (10.0, 6.0, 5.0, 3.0),
    "M8": (13.0, 8.0, 6.0, 4.0), "M10": (16.0, 10.0, 8.0, 5.0), "M12": (18.0, 12.0, 10.0, 6.0),
    "M14": (21.0, 14.0, 12.0, 7.0), "M16": (24.0, 16.0, 14.0, 8.0), "M20": (30.0, 20.0, 17.0, 10.0),
    "M24": (36.0, 24.0, 19.0, 12.0),
    **{k: tuple(round(x * IN, 3) for x in v) for k, v in {
        "#2": (0.140, 0.086, 5 / 64, 0.038), "#4": (0.183, 0.112, 3 / 32, 0.051),
        "#6": (0.226, 0.138, 7 / 64, 0.064), "#8": (0.270, 0.164, 9 / 64, 0.077),
        "#10": (0.312, 0.190, 5 / 32, 0.090), "1/4": (0.375, 0.250, 3 / 16, 0.120),
        "5/16": (0.469, 0.312, 1 / 4, 0.151), "3/8": (0.562, 0.375, 5 / 16, 0.182),
        "7/16": (0.656, 0.438, 3 / 8, 0.213), "1/2": (0.750, 0.500, 3 / 8, 0.245),
        "5/8": (0.938, 0.625, 1 / 2, 0.307), "3/4": (1.125, 0.750, 5 / 8, 0.370),
        "1": (1.500, 1.000, 3 / 4, 0.495)}.items()},
}
# size: (across flats, head height)
HEX_HEAD = {
    "M3": (5.5, 2.0), "M4": (7.0, 2.8), "M5": (8.0, 3.5), "M6": (10.0, 4.0), "M8": (13.0, 5.3),
    "M10": (16.0, 6.4), "M12": (18.0, 7.5), "M14": (21.0, 8.8), "M16": (24.0, 10.0), "M20": (30.0, 12.5),
    "M24": (36.0, 15.0),
    **{k: tuple(round(x * IN, 3) for x in v) for k, v in {
        "1/4": (7 / 16, 0.163), "5/16": (1 / 2, 0.211), "3/8": (9 / 16, 0.243), "7/16": (5 / 8, 0.291),
        "1/2": (3 / 4, 0.323), "5/8": (15 / 16, 0.403), "3/4": (1.125, 0.483), "1": (1.5, 0.627)}.items()},
}
# size: (head diameter, head height, socket across flats, socket depth)
BUTTON_HEAD = {
    "M3": (5.7, 1.65, 2.0, 1.04), "M4": (7.6, 2.2, 2.5, 1.3), "M5": (9.5, 2.75, 3.0, 1.56),
    "M6": (10.5, 3.3, 4.0, 2.08), "M8": (14.0, 4.4, 5.0, 2.6), "M10": (17.5, 5.5, 6.0, 3.12),
    "M12": (21.0, 6.6, 8.0, 4.16),
}
# size: (head diameter, included angle, socket across flats, socket depth)
FLAT_HEAD = {
    "M3": (6.72, 90.0, 2.0, 1.1), "M4": (8.96, 90.0, 2.5, 1.5), "M5": (11.2, 90.0, 3.0, 1.9),
    "M6": (13.44, 90.0, 4.0, 2.2), "M8": (17.92, 90.0, 5.0, 3.0), "M10": (22.4, 90.0, 6.0, 3.6),
    "M12": (26.88, 90.0, 8.0, 4.3), "M16": (33.6, 90.0, 10.0, 4.8), "M20": (40.32, 90.0, 12.0, 5.6),
    **{k: (round(v[0] * IN, 3), 82.0, round(v[1] * IN, 3), round(v[2] * IN, 3)) for k, v in {
        "#4": (0.225, 1 / 16, 0.040), "#6": (0.279, 5 / 64, 0.050), "#8": (0.332, 3 / 32, 0.060),
        "#10": (0.385, 1 / 8, 0.070), "1/4": (0.507, 5 / 32, 0.090), "5/16": (0.635, 3 / 16, 0.110),
        "3/8": (0.762, 7 / 32, 0.130), "1/2": (1.007, 5 / 16, 0.175)}.items()},
}
# size: (across flats, thickness)
HEX_NUT = {
    "M3": (5.5, 2.4), "M4": (7.0, 3.2), "M5": (8.0, 4.7), "M6": (10.0, 5.2), "M8": (13.0, 6.8),
    "M10": (16.0, 8.4), "M12": (18.0, 10.8), "M16": (24.0, 14.8), "M20": (30.0, 18.0), "M24": (36.0, 21.5),
    **{k: tuple(round(x * IN, 3) for x in v) for k, v in {
        "#4": (1 / 4, 3 / 32), "#6": (5 / 16, 7 / 64), "#8": (11 / 32, 1 / 8), "#10": (3 / 8, 1 / 8),
        "1/4": (7 / 16, 7 / 32), "5/16": (1 / 2, 17 / 64), "3/8": (9 / 16, 21 / 64), "7/16": (11 / 16, 3 / 8),
        "1/2": (3 / 4, 7 / 16), "5/8": (15 / 16, 35 / 64), "3/4": (1.125, 41 / 64), "1": (1.5, 55 / 64)}.items()},
}

KINDS = {"socket_head": ("Socket head cap screw", SOCKET_HEAD), "hex_head": ("Hex head screw / bolt", HEX_HEAD),
         "button_head": ("Button head screw", BUTTON_HEAD), "flat_head": ("Flat (countersunk) head screw", FLAT_HEAD),
         "hex_nut": ("Hex nut", HEX_NUT)}


def size_of(thread_name: str) -> str:
    """The head-table size for a thread: "M8x1" -> "M8", "1/4-20 UNC" -> "1/4"."""
    if thread_name.startswith("M"):
        return thread_name.split("x")[0]
    return thread_name.split("-")[0]


def threads_for(kind: str) -> list[str]:
    """The threads a fastener kind comes in (those whose size is in its table)."""
    table = KINDS[kind][1]
    return [n for n in THREADS if size_of(n) in table]


def spec(kind: str, thread_name: str, length: float = 0.0) -> dict:
    """Everything needed to model a fastener: thread, head, socket, default thread length."""
    if kind not in KINDS:
        raise KeyError(f"Unknown fastener '{kind}'.")
    t = THREADS[thread_name]
    size = size_of(thread_name)
    table = KINDS[kind][1]
    if size not in table:
        raise KeyError(f"No {KINDS[kind][0].lower()} dimensions for {thread_name}.")
    row = table[size]
    out = {"kind": kind, "thread": thread_name, "major": t["major"], "pitch": t["pitch"], "size": size,
           "length": float(length), "callout": f"{t['callout']} x {length:g}" if length else t["callout"]}
    if kind in ("socket_head", "button_head"):
        out.update(head_d=row[0], head_h=row[1], socket=row[2], socket_depth=row[3])
    elif kind == "flat_head":
        out.update(head_d=row[0], angle=row[1], socket=row[2], socket_depth=row[3])
    elif kind == "hex_head":
        out.update(across=row[0], head_h=row[1])
    else:
        out.update(across=row[0], thickness=row[1])
    # thread length: ISO 4762 / 4017 b = 2d + 6 (L <= 125); inch 2D + 1/4 in; shorter screws fully threaded
    if kind != "hex_nut" and length:
        b = 2 * t["major"] + (6.0 if thread_name.startswith("M") else 6.35)
        out["thread_length"] = length if length <= b + 2 * t["pitch"] else b
    return out
