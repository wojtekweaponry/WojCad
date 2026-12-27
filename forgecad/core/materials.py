# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Common materials and nominal densities (g/cm^3) for mass estimates.

Nominal handbook values; real stock varies by alloy, temper and supplier.
"""
from __future__ import annotations

MATERIALS: dict[str, float] = {
    "Aluminium 6061": 2.70,
    "Aluminium 7075": 2.81,
    "Steel (mild, 1018)": 7.87,
    "Stainless steel 304": 8.00,
    "Tool steel (A2)": 7.86,
    "Brass (C360)": 8.50,
    "Copper": 8.96,
    "Titanium Ti-6Al-4V": 4.43,
    "Cast iron": 7.20,
    "Acetal (Delrin)": 1.41,
    "Nylon 6/6": 1.14,
    "ABS": 1.04,
    "PLA": 1.24,
    "PETG": 1.27,
    "Polycarbonate": 1.20,
}
DEFAULT_MATERIAL = "Aluminium 6061"


def density(name: str) -> float:
    return MATERIALS.get(name, MATERIALS[DEFAULT_MATERIAL])


def mass_grams(volume_mm3: float, name: str) -> float:
    return volume_mm3 * density(name) / 1000.0
