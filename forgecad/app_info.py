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
