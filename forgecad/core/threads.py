# SPDX-License-Identifier: AGPL-3.0-or-later
"""Screw thread sizes: ISO metric coarse and fine (ISO 261/262) and Unified inch UNC and
UNF (ASME B1.1). All values in millimetres; inch sizes are converted from their standard
inch figures. Tap drills are the usual shop choices (about 75 % thread) and are defaults:
check them against your tap supplier's chart before drilling.

A thread is named the way it is called out: "M8", "M8x1", "1/4-20 UNC", "#10-32 UNF".
"""

from __future__ import annotations

IN = 25.4

# name: (major diameter mm, pitch mm)
METRIC_COARSE = {
    "M1.6": (1.6, 0.35), "M2": (2.0, 0.4), "M2.5": (2.5, 0.45), "M3": (3.0, 0.5), "M3.5": (3.5, 0.6),
    "M4": (4.0, 0.7), "M5": (5.0, 0.8), "M6": (6.0, 1.0), "M8": (8.0, 1.25), "M10": (10.0, 1.5),
    "M12": (12.0, 1.75), "M14": (14.0, 2.0), "M16": (16.0, 2.0), "M18": (18.0, 2.5), "M20": (20.0, 2.5),
    "M22": (22.0, 2.5), "M24": (24.0, 3.0), "M27": (27.0, 3.0), "M30": (30.0, 3.5), "M36": (36.0, 4.0),
}
METRIC_FINE = {
    "M8x1": (8.0, 1.0), "M10x1": (10.0, 1.0), "M10x1.25": (10.0, 1.25), "M12x1.25": (12.0, 1.25),
    "M12x1.5": (12.0, 1.5), "M14x1.5": (14.0, 1.5), "M16x1.5": (16.0, 1.5), "M18x1.5": (18.0, 1.5),
    "M20x1.5": (20.0, 1.5), "M22x1.5": (22.0, 1.5), "M24x2": (24.0, 2.0), "M27x2": (27.0, 2.0),
    "M30x2": (30.0, 2.0), "M36x3": (36.0, 3.0),
}

# Unified: (major diameter in, threads per inch, tap drill in)
UNC = {
    "#2-56": (0.086, 56, 0.0700), "#4-40": (0.112, 40, 0.0890), "#5-40": (0.125, 40, 0.1015),
    "#6-32": (0.138, 32, 0.1065), "#8-32": (0.164, 32, 0.1360), "#10-24": (0.190, 24, 0.1495),
    "#12-24": (0.216, 24, 0.1770), "1/4-20": (0.250, 20, 0.2010), "5/16-18": (0.3125, 18, 0.2570),
    "3/8-16": (0.375, 16, 0.3125), "7/16-14": (0.4375, 14, 0.3680), "1/2-13": (0.500, 13, 0.4219),
    "9/16-12": (0.5625, 12, 0.4844), "5/8-11": (0.625, 11, 0.5312), "3/4-10": (0.750, 10, 0.6562),
    "7/8-9": (0.875, 9, 0.7656), "1-8": (1.000, 8, 0.8750),
}
UNF = {
    "#2-64": (0.086, 64, 0.0700), "#4-48": (0.112, 48, 0.0935), "#6-40": (0.138, 40, 0.1130),
    "#8-36": (0.164, 36, 0.1360), "#10-32": (0.190, 32, 0.1590), "#12-28": (0.216, 28, 0.1820),
    "1/4-28": (0.250, 28, 0.2130), "5/16-24": (0.3125, 24, 0.2720), "3/8-24": (0.375, 24, 0.3320),
    "7/16-20": (0.4375, 20, 0.3906), "1/2-20": (0.500, 20, 0.4531), "9/16-18": (0.5625, 18, 0.5156),
    "5/8-18": (0.625, 18, 0.5781), "3/4-16": (0.750, 16, 0.6875), "7/8-14": (0.875, 14, 0.8125),
    "1-12": (1.000, 12, 0.9219),
}


def _all() -> dict:
    out = {}
    for name, (d, p) in METRIC_COARSE.items():
        out[name] = {"name": name, "series": "metric coarse", "major": d, "pitch": p, "tap_drill": round(d - p, 3),
                     "callout": name}
    for name, (d, p) in METRIC_FINE.items():
        out[name] = {"name": name, "series": "metric fine", "major": d, "pitch": p, "tap_drill": round(d - p, 3),
                     "callout": name.replace("x", " x ")}
    for series, table in (("UNC", UNC), ("UNF", UNF)):
        for size, (d, tpi, drill) in table.items():
            name = f"{size} {series}"
            out[name] = {"name": name, "series": series, "major": d * IN, "pitch": IN / tpi, "tpi": tpi,
                         "tap_drill": drill * IN, "callout": name}
    return out


THREADS = _all()


def thread(name: str) -> dict:
    """The thread called `name` (as listed in THREADS)."""
    try:
        return THREADS[name]
    except KeyError:
        raise KeyError(f"Unknown thread '{name}'.") from None


def names(series: str | None = None) -> list[str]:
    return [n for n, t in THREADS.items() if series is None or t["series"] == series]


# thread depth as a fraction of the pitch (60° ISO / Unified form, same for both):
INTERNAL_DEPTH = 0.5413        # 5/8 of the sharp-V height H (H = 0.866 P)
EXTERNAL_DEPTH = 0.6134        # 17/24 H
