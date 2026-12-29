# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyboard shortcuts you set yourself.

Every menu command (the ribbon buttons are the same commands) gets an id, its default
keys are remembered, and your own keys are kept in shortcuts.json in the user data
folder, so they last between sessions. The file holds only what you changed, and can
be exported and imported to carry your keys to another computer.

File format: {"format": "forgecad-shortcuts", "version": 1,
              "shortcuts": {"<command id>": "Ctrl+Shift+E", "<command id>": ""}}
An empty string means the command has no keys (its default was taken away).
"""

from __future__ import annotations

import json
import os

from PySide6.QtGui import QAction, QKeySequence

from forgecad.core.errors import ForgeCadError

FORMAT = "forgecad-shortcuts"


class ShortcutError(ForgeCadError):
    pass


def _clean(text: str) -> str:
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&").replace("...", "").strip()


def keys_text(seq) -> str:
    """Portable text for a key sequence ("Ctrl+Shift+E"), "" for none."""
    if isinstance(seq, str):
        seq = QKeySequence(seq)
    return seq.toString(QKeySequence.SequenceFormat.PortableText)


class ShortcutManager:
    """The commands of a window, their default keys, and the keys you set."""

    def __init__(self, path: str):
        self.path = path
        self.commands: dict[str, dict] = {}      # id -> {"action", "name", "menu", "default"}
        self.custom: dict[str, str] = {}

    # ---- collecting ----------------------------------------------------------------------
    def collect(self, window, menubar) -> None:
        """Every action in the menus, named by its attribute on `window` where it has one
        (act_fill_pattern -> "fill_pattern"), else by menu path and text."""
        names = {}
        for attr, value in vars(window).items():
            if isinstance(value, QAction):
                names.setdefault(id(value), attr[4:] if attr.startswith("act_") else attr)

        def walk(menu, path):
            for action in menu.actions():
                if action.menu() is not None:
                    walk(action.menu(), path + [_clean(action.menu().title())])
                    continue
                if action.isSeparator() or not action.text():
                    continue
                cid = names.get(id(action)) or "/".join(path + [_clean(action.text())])
                if cid in self.commands:
                    continue                     # the same command in two menus
                self.commands[cid] = {"action": action, "name": _clean(action.text()), "menu": " > ".join(path),
                                      "default": keys_text(action.shortcut())}
        for action in menubar.actions():
            if action.menu() is not None:
                walk(action.menu(), [_clean(action.menu().title())])

    # ---- keys -----------------------------------------------------------------------------
    def keys(self, cid: str) -> str:
        return self.custom.get(cid, self.commands[cid]["default"])

    def owner(self, keys: str, besides: str = "") -> str | None:
        """The command that has these keys now, other than `besides`."""
        if not keys:
            return None
        want = keys_text(keys)
        return next((c for c in self.commands if c != besides and self.keys(c) == want), None)

    def conflicts(self) -> list[tuple[str, list[str]]]:
        """[(keys, [command ids])] where two or more commands share keys (Qt then runs none)."""
        by: dict[str, list[str]] = {}
        for c in self.commands:
            k = self.keys(c)
            if k:
                by.setdefault(k, []).append(c)
        return [(k, ids) for k, ids in sorted(by.items()) if len(ids) > 1]

    def set(self, cid: str, keys: str, take: bool = False) -> str | None:
        """Give command `cid` these keys ("" for none). If another command has them, refuse
        unless `take`, which clears them from the other command; returns the command they
        were taken from."""
        if cid not in self.commands:
            raise ShortcutError(f"There is no command '{cid}'.")
        keys = keys_text(keys) if keys else ""
        if keys and QKeySequence(keys).count() > 1:
            raise ShortcutError("Use one key combination (like Ctrl+Shift+E), not a sequence of several.")
        other = self.owner(keys, besides=cid)
        if other and not take:
            raise ShortcutError(f"{keys} is already used by {self.commands[other]['name']}.")
        if other:
            self._store(other, "")
        self._store(cid, keys)
        self.apply()
        return other

    def _store(self, cid: str, keys: str) -> None:
        if keys == self.commands[cid]["default"]:
            self.custom.pop(cid, None)
        else:
            self.custom[cid] = keys

    def reset(self, cid: str | None = None) -> None:
        """Back to the default keys: one command, or all of them."""
        if cid is None:
            self.custom.clear()
        else:
            self.custom.pop(cid, None)
        self.apply()

    def apply(self) -> None:
        for cid, c in self.commands.items():
            c["action"].setShortcut(QKeySequence(self.keys(cid)))

    # ---- files ----------------------------------------------------------------------------
    def save(self, path: str | None = None) -> None:
        path = path or self.path
        data = {"format": FORMAT, "version": 1, "shortcuts": dict(sorted(self.custom.items()))}
        tmp = path + ".tmp"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, path)
        except OSError as exc:
            raise ShortcutError(f"Could not save the shortcuts to '{path}': {exc.strerror or exc}.") from None
        if self._read(path) != data["shortcuts"]:
            raise ShortcutError(f"The shortcuts file '{path}' did not read back as written.")

    def load(self, path: str | None = None, replace: bool = True) -> list[str]:
        """Read keys from a file (yours, or one exported elsewhere). Commands this version
        does not have are skipped and named in the returned list."""
        path = path or self.path
        if not os.path.exists(path):
            return []
        found = self._read(path)
        if replace:
            self.custom.clear()
        skipped = []
        for cid, keys in found.items():
            if cid not in self.commands:
                skipped.append(cid)
                continue
            self._store(cid, keys_text(keys) if keys else "")
        self.apply()
        return skipped

    @staticmethod
    def _read(path: str) -> dict:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ShortcutError(f"'{os.path.basename(path)}' is not a readable shortcuts file ({exc}).") from None
        if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("shortcuts"), dict):
            raise ShortcutError(f"'{os.path.basename(path)}' is not a ForgeCAD shortcuts file.")
        return {str(k): str(v) for k, v in data["shortcuts"].items()}
