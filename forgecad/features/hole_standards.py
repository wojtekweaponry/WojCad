# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Metric hole sizes (coarse thread series).

Values are nominal figures from ISO 273 (clearance holes), ISO 261/262 (coarse
pitches; tap drill = nominal - pitch), ISO 4762 / DIN 974-1 (socket head cap
screw counterbores) and ISO 10642 (countersunk heads, 90 degrees). They are
defaults: every size is shown and editable in the Hole dialog. Check them
against your fastener supplier and shop practice before machining.
"""
from __future__ import annotations

# size: (pitch, clearance close, clearance normal, clearance loose,
#        counterbore diameter, counterbore depth, countersink diameter)
METRIC: dict[str, tuple[float, float, float, float, float, float, float]] = {
    "M2":   (0.40,  2.2,  2.4,  2.6,  4.3,  2.4,  4.4),
    "M2.5": (0.45,  2.7,  2.9,  3.1,  5.0,  2.9,  5.5),
    "M3":   (0.50,  3.2,  3.4,  3.6,  6.0,  3.4,  6.72),
    "M4":   (0.70,  4.3,  4.5,  4.8,  8.0,  4.4,  8.96),
    "M5":   (0.80,  5.3,  5.5,  5.8, 10.0,  5.4, 11.2),
    "M6":   (1.00,  6.4,  6.6,  7.0, 11.0,  6.4, 13.44),
    "M8":   (1.25,  8.4,  9.0, 10.0, 15.0,  8.6, 17.92),
    "M10":  (1.50, 10.5, 11.0, 12.0, 18.0, 10.6, 22.4),
    "M12":  (1.75, 13.0, 13.5, 14.5, 20.0, 12.6, 26.88),
    "M16":  (2.00, 17.0, 17.5, 18.5, 26.0, 16.6, 33.6),
    "M20":  (2.50, 21.0, 22.0, 24.0, 33.0, 20.6, 40.32),
    "M24":  (3.00, 25.0, 26.0, 28.0, 40.0, 24.8, 0.0),   # no ISO 10642 head above M20
}
FITS = ("close", "normal", "loose")

# Inch sizes (ASME B18.2.8 clearance holes, close / normal / loose; counterbores for
# ASME B18.3 socket head cap screws; 82° countersinks for flat heads), in inches, keyed
# by the coarse (UNC) thread whose tap drill "tapped" gives.
_IN = {
    "#4-40 UNC":  (0.116, 0.125, 0.141, 0.219, 0.112, 0.225),
    "#6-32 UNC":  (0.144, 0.156, 0.172, 0.250, 0.138, 0.279),
    "#8-32 UNC":  (0.170, 0.177, 0.194, 0.281, 0.164, 0.332),
    "#10-24 UNC": (0.196, 0.201, 0.228, 0.344, 0.190, 0.385),
    "1/4-20 UNC": (0.257, 0.266, 0.281, 0.406, 0.250, 0.507),
    "5/16-18 UNC": (0.323, 0.332, 0.344, 0.500, 0.312, 0.635),
    "3/8-16 UNC": (0.386, 0.397, 0.406, 0.594, 0.375, 0.762),
    "7/16-14 UNC": (0.453, 0.469, 0.484, 0.688, 0.438, 0.0),
    "1/2-13 UNC": (0.516, 0.531, 0.562, 0.781, 0.500, 1.007),
    "5/8-11 UNC": (0.641, 0.656, 0.688, 0.969, 0.625, 0.0),
    "3/4-10 UNC": (0.766, 0.781, 0.812, 1.156, 0.750, 0.0),
}
INCH = {k: tuple(round(v * 25.4, 3) for v in row) for k, row in _IN.items()}


def hole_defaults(size: str, purpose: str = "clearance", fit: str = "normal") -> dict:
    """Suggested diameters (mm) for a metric size.

    purpose "clearance": bolt passes through; "tapped": tap drill for a thread.
    """
    if size in INCH:
        from forgecad.core.threads import THREADS
        close, normal, loose, cb_d, cb_h, cs_d = INCH[size]
        t = THREADS[size]
        drill = {"close": close, "normal": normal, "loose": loose}[fit] if purpose == "clearance" else t["tap_drill"]
        return {"diameter": round(drill, 3), "counterbore_diameter": cb_d, "counterbore_depth": round(cb_h + 0.254, 3),
                "countersink_diameter": cs_d, "countersink_angle": 82.0, "thread_pitch": t["pitch"]}
    if size not in METRIC:
        raise KeyError(size)
    pitch, close, normal, loose, cb_d, cb_h, cs_d = METRIC[size]
    nominal = float(size[1:])
    drill = {"close": close, "normal": normal, "loose": loose}[fit] if purpose == "clearance" \
        else round(nominal - pitch, 2)
    return {"diameter": drill, "counterbore_diameter": cb_d, "counterbore_depth": cb_h,
            "countersink_diameter": cs_d, "countersink_angle": 90.0, "thread_pitch": pitch}
