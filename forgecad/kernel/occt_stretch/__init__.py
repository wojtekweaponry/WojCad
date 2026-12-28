# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) Pliable contributors (https://github.com/DesignWeaver3D/Pliable)
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
#
# Ported from Pliable, core/src/pliable/stretch/__init__.py, AGPL-3.0-or-later, commit
# 0b5429c9c7fcf253ef141e92181954dbf2c5dee2. Changes for ForgeCAD: imports of other
# Pliable modules point at ._shim. Listed in docs/THIRD_PARTY.md.
"""Stretch: moving a selected part of a solid rigidly while the faces joining it to the rest deform like rubber.

`zones.py` sorts the solid into the protected, rubber and fixed parts; `band.py` finds the direction and the local band the
change is confined to; `falloff.py` and `field.py` are the deformation itself; `fit.py` and `recognize.py` give each changed
face and edge its new geometry; `rebuild.py` puts the same faces, edges and vertices back together around it;
`shorten.py` removes the features a shortening runs over; `frame.py` reads the move, tilt, frame and pivot from the form.
"""
