# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Recovery-slot lock backed by QLockFile (detects locks left by dead processes)."""
from __future__ import annotations

from PySide6.QtCore import QLockFile


class QtLock:
    def __init__(self, path: str):
        self._lock = QLockFile(path)
        # Never treat a lock as stale because of its age: a window may stay open
        # for days. Locks from crashed processes are still detected by process id.
        self._lock.setStaleLockTime(0)

    def try_lock(self) -> bool:
        return bool(self._lock.tryLock(0))

    def unlock(self) -> None:
        if self._lock.isLocked():
            self._lock.unlock()
