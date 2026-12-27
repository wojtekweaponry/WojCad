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


def hole_defaults(size: str, purpose: str = "clearance", fit: str = "normal") -> dict:
    """Suggested diameters (mm) for a metric size.

    purpose "clearance": bolt passes through; "tapped": tap drill for a thread.
    """
    if size not in METRIC:
        raise KeyError(size)
    pitch, close, normal, loose, cb_d, cb_h, cs_d = METRIC[size]
    nominal = float(size[1:])
    drill = {"close": close, "normal": normal, "loose": loose}[fit] if purpose == "clearance" \
        else round(nominal - pitch, 2)
    return {"diameter": drill, "counterbore_diameter": cb_d, "counterbore_depth": cb_h,
            "countersink_diameter": cs_d, "countersink_angle": 90.0, "thread_pitch": pitch}
