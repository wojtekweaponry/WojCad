# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Common result type for verified exports."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from forgecad.kernel.types import ShapeSignature


@dataclass
class ExportReport:
    path: str
    fmt: str                     # "STEP" | "IGES" | "STL"
    unit: str
    verified: bool = False       # True once the written file was read back and compared
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    model: ShapeSignature | None = None
    reimported: ShapeSignature | None = None
    facts: str = ""              # one-line description of what was verified

    @property
    def ok(self) -> bool:
        return self.verified and not self.problems

    def summary(self) -> str:
        name = os.path.basename(self.path)
        if self.ok:
            text = f"Exported and verified {name} ({self.fmt}): {self.facts}"
            return text + (" Notes: " + " ".join(self.warnings) if self.warnings else "")
        return f"Export of {name} ({self.fmt}) FAILED verification: " + " ".join(self.problems)
