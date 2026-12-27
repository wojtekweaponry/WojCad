# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Autosave and crash recovery.

Each running window owns a recovery slot: a folder entry made of
<id>.fcad (the document, in the normal file format), <id>.json (where it came
from) and <id>.lock (held for as long as the window lives). The window writes
its slot periodically while there are unsaved changes and clears it after a
successful save or a normal close.

At start-up, slots whose lock can be taken belong to a process that is gone,
i.e. one that crashed or was killed, and are offered for recovery. Slots
whose lock is held belong to another live window and are left alone.

The lock implementation is injected: the GUI uses Qt's QLockFile, which
detects locks left behind by dead processes; tests use a simple stand-in.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Protocol

from forgecad import __version__
from forgecad.core.errors import DocumentError
from forgecad.document.document import Document
from forgecad.document.persistence import write_document_file


class Lock(Protocol):
    def try_lock(self) -> bool: ...
    def unlock(self) -> None: ...


LockFactory = Callable[[str], Lock]


@dataclass
class RecoveryEntry:
    slot_id: str
    document_path: str      # the recovery copy
    original_path: str | None
    name: str
    saved_at: float

    def describe(self) -> str:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.saved_at))
        where = self.original_path or "never saved"
        return f"'{self.name}' (autosaved {when}; file: {where})"


class RecoverySlot:
    def __init__(self, folder: str, slot_id: str, lock: Lock):
        self.folder, self.slot_id, self._lock = folder, slot_id, lock
        self.last_marker: object = None

    @property
    def document_path(self) -> str:
        return os.path.join(self.folder, self.slot_id + ".fcad")

    @property
    def meta_path(self) -> str:
        return os.path.join(self.folder, self.slot_id + ".json")

    def write(self, document: Document, marker: object = None) -> None:
        """Write the recovery copy. `marker` lets callers skip writes when nothing changed."""
        write_document_file(document, self.document_path)
        meta = {"original_path": document.path, "name": document.name,
                "saved_at": time.time(), "app_version": __version__}
        tmp = self.meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
        os.replace(tmp, self.meta_path)
        self.last_marker = marker

    def clear(self) -> None:
        for path in (self.document_path, self.meta_path):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        self.last_marker = None

    def close(self) -> None:
        self.clear()
        self._lock.unlock()
        try:
            os.unlink(os.path.join(self.folder, self.slot_id + ".lock"))
        except FileNotFoundError:
            pass


class RecoveryStore:
    def __init__(self, folder: str, lock_factory: LockFactory):
        self.folder = folder
        self._lock_factory = lock_factory
        os.makedirs(folder, exist_ok=True)

    def _lock_path(self, slot_id: str) -> str:
        return os.path.join(self.folder, slot_id + ".lock")

    def open_slot(self) -> RecoverySlot:
        slot_id = uuid.uuid4().hex
        lock = self._lock_factory(self._lock_path(slot_id))
        if not lock.try_lock():
            raise DocumentError("Could not create a crash-recovery lock.")
        return RecoverySlot(self.folder, slot_id, lock)

    def orphans(self) -> list[RecoveryEntry]:
        """Recovery copies left by windows that are no longer running, newest first."""
        found = []
        for name in os.listdir(self.folder):
            if not name.endswith(".json"):
                continue
            slot_id = name[:-5]
            doc_path = os.path.join(self.folder, slot_id + ".fcad")
            lock = self._lock_factory(self._lock_path(slot_id))
            if not lock.try_lock():
                continue                    # a live window owns it
            lock.unlock()
            try:
                with open(os.path.join(self.folder, name), "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
                if not os.path.isfile(doc_path):
                    raise ValueError("missing document")
                found.append(RecoveryEntry(slot_id, doc_path, meta.get("original_path"),
                                           str(meta.get("name", "Recovered")), float(meta.get("saved_at", 0))))
            except (OSError, ValueError, TypeError):
                self.discard_id(slot_id)    # unreadable leftovers are removed
        return sorted(found, key=lambda e: e.saved_at, reverse=True)

    def discard(self, entry: RecoveryEntry) -> None:
        self.discard_id(entry.slot_id)

    def discard_id(self, slot_id: str) -> None:
        for ext in (".fcad", ".json", ".lock"):
            try:
                os.unlink(os.path.join(self.folder, slot_id + ext))
            except FileNotFoundError:
                pass

    def restore(self, entry: RecoveryEntry, kernel):
        """Open a recovery copy as an unsaved session pointing at its original file."""
        from forgecad.document.session import Session
        session = Session.open(entry.document_path, kernel)
        doc = session.document
        doc.path = entry.original_path
        doc.name = entry.name
        doc.dirty = True
        return session
