# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Structured modeling commands and the bus that executes them.

Every change to a document - from the GUI today, from scripts or an AI
assistant later - is a Command: a named, plain-data request. The bus
validates it, applies it, recomputes the model, records it in a log and
makes it undoable. Nothing outside this module mutates a document directly.

Undo is snapshot-based: the parametric document is small structured data, so
the bus stores the document state before each command and restores it on
undo. That makes every command reversible by construction.
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, fields
from typing import TYPE_CHECKING, Any, ClassVar

from forgecad.core.errors import CommandError, ForgeCadError
from forgecad.features.engine import RecomputeReport, ResultCache, recompute

if TYPE_CHECKING:  # pragma: no cover
    from forgecad.document.document import Document
    from forgecad.kernel.interface import GeometryKernel

log = logging.getLogger(__name__)
UNDO_LIMIT = 100


@dataclass
class Command(ABC):
    name: ClassVar[str] = ""
    label: ClassVar[str] = ""

    def validate(self, document: "Document") -> None:
        """Raise CommandError if the command cannot be applied. Must not mutate."""

    @abstractmethod
    def apply(self, document: "Document", kernel: "GeometryKernel") -> dict[str, Any]:
        """Mutate the document. Return plain-data results (e.g. new ids)."""

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.name, **asdict(self)}


_COMMANDS: dict[str, type[Command]] = {}


def register_command(cls: type[Command]) -> type[Command]:
    if not cls.name or cls.name in _COMMANDS:
        raise ValueError(f"Command name missing or already registered: {cls.name!r}")
    _COMMANDS[cls.name] = cls
    return cls


def registered_commands() -> dict[str, type[Command]]:
    return dict(_COMMANDS)


def command_from_dict(data: dict[str, Any]) -> Command:
    """Build a command from plain data, rejecting unknown names and arguments."""
    if not isinstance(data, dict) or "command" not in data:
        raise CommandError("A command must be an object with a 'command' field.")
    cls = _COMMANDS.get(data["command"])
    if cls is None:
        raise CommandError(f"Unknown command '{data['command']}'.")
    args = {k: v for k, v in data.items() if k != "command"}
    allowed = {f.name for f in fields(cls)}
    unknown = set(args) - allowed
    if unknown:
        raise CommandError(f"Command '{cls.name}' does not accept: {', '.join(sorted(unknown))}.")
    try:
        return cls(**args)
    except TypeError as exc:
        raise CommandError(f"Command '{cls.name}' is missing required arguments ({exc}).") from exc


@dataclass
class LogEntry:
    sequence: int
    timestamp: float
    command: dict[str, Any]
    status: str            # "done" | "rejected" | "failed" | "undone" | "redone"
    detail: str = ""


class CommandBus:
    def __init__(self, document: "Document", kernel: "GeometryKernel"):
        self.document = document
        self.kernel = kernel
        self.log: list[LogEntry] = []
        self._undo: list[tuple[str, dict[str, Any]]] = []
        self._redo: list[tuple[str, dict[str, Any]]] = []
        self.last_report = RecomputeReport()
        self.cache = ResultCache()

    # --- execution --------------------------------------------------------
    def execute(self, command: Command) -> dict[str, Any]:
        doc = self.document
        try:
            command.validate(doc)
        except ForgeCadError as exc:
            self._record(command.to_dict(), "rejected", str(exc))
            raise CommandError(str(exc)) from exc
        before = doc.to_dict()
        try:
            result = command.apply(doc, self.kernel)
        except Exception as exc:
            doc.load_dict(before)                      # leave the document as it was
            self.last_report = recompute(doc, self.kernel, self.cache)
            self._record(command.to_dict(), "failed", str(exc))
            if isinstance(exc, ForgeCadError):
                raise CommandError(str(exc)) from exc
            log.exception("Command %s crashed", command.name)
            raise CommandError(
                f"'{command.label or command.name}' failed unexpectedly; the document was "
                "left unchanged. Details were written to the log.") from exc
        self.last_report = recompute(doc, self.kernel, self.cache)
        self._undo.append((command.label or command.name, before))
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        doc.dirty = True
        self._record(command.to_dict(), "done", self.last_report.summary())
        return result

    def execute_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        """Entry point for scripted / AI callers: plain data in, plain data out."""
        return self.execute(command_from_dict(data))

    # --- undo / redo ------------------------------------------------------
    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo_label(self) -> str:
        return self._undo[-1][0] if self._undo else ""

    def redo_label(self) -> str:
        return self._redo[-1][0] if self._redo else ""

    def undo(self) -> None:
        self._swap(self._undo, self._redo, "undone")

    def redo(self) -> None:
        self._swap(self._redo, self._undo, "redone")

    def _swap(self, source: list, target: list, status: str) -> None:
        if not source:
            return
        label, state = source.pop()
        target.append((label, self.document.to_dict()))
        self.document.load_dict(state)
        self.document.dirty = True
        self.last_report = recompute(self.document, self.kernel, self.cache)
        self._record({"command": label}, status)

    def clear_history(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def _record(self, command: dict[str, Any], status: str, detail: str = "") -> None:
        # Keep bulky payloads (embedded geometry) out of the log.
        slim = {k: (v if not (isinstance(v, str) and len(v) > 200) else f"<{len(v)} chars>")
                for k, v in command.items()}
        entry = LogEntry(len(self.log) + 1, time.time(), slim, status, detail)
        self.log.append(entry)
        log.info("command #%d %s %s %s", entry.sequence, status, slim, detail)
