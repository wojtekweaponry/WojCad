# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Structured interface for scripts and AI assistants.

The assistant never touches geometry: it can only issue the same validated,
logged, undoable commands as the user interface. This package is optional
and can be removed or disabled without affecting the rest of ForgeCAD.
"""
