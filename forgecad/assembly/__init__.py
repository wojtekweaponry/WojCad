# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Assemblies: parts placed relative to each other by mates (see model.py)."""
from forgecad.assembly.model import Assembly, Component, Mate, load_assembly, save_assembly, solve

__all__ = ["Assembly", "Component", "Mate", "load_assembly", "save_assembly", "solve"]
