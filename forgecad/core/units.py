# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Length units.

The model is always stored and computed in millimetres. A document's unit
controls how neutral files are written (and, from Milestone 2, how values
are shown and entered in the UI).
"""
from __future__ import annotations

from forgecad.core.errors import DocumentError

MM_PER_UNIT = {"mm": 1.0, "inch": 25.4}
DEFAULT_UNIT = "mm"


def validate_unit(unit: str) -> str:
    if unit not in MM_PER_UNIT:
        raise DocumentError(
            f"Unsupported unit '{unit}'. Supported units: {', '.join(MM_PER_UNIT)}."
        )
    return unit


def to_mm(value: float, unit: str) -> float:
    return value * MM_PER_UNIT[validate_unit(unit)]


def from_mm(value_mm: float, unit: str) -> float:
    return value_mm / MM_PER_UNIT[validate_unit(unit)]
