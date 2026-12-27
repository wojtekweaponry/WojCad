# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Single place for product identity. Rename the application here.

The display name can also be overridden without touching code by setting
the FORGECAD_APP_NAME environment variable.
"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = os.environ.get("FORGECAD_APP_NAME", "ForgeCAD")
ORG_NAME = APP_NAME

# Native document format.
FILE_EXTENSION = ".fcad"
FORMAT_ID = "forgecad-document"
SCHEMA_VERSION = 1


def user_data_dir() -> Path:
    """Per-user folder for logs (and, later, recovery files). Local only."""
    base = os.environ.get("APPDATA") or os.environ.get("XDG_STATE_HOME")
    root = Path(base) if base else Path.home() / ".local" / "state"
    path = root / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path

SOURCE_URL = "https://github.com/wojtekweaponry/forgecad"
LICENSE_NAME = "GNU Affero General Public License, version 3 or later (AGPL-3.0-or-later)"
LEGAL_NOTICE = (
    f"{APP_NAME} is free software: you can redistribute it and/or modify it under the terms of the "
    f"{LICENSE_NAME}.\n\nIt comes WITH NO WARRANTY, to the extent permitted by law. Check every part, "
    f"drawing and toolpath before you make it.\n\nSource code: {SOURCE_URL}"
)
