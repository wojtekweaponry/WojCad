# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Exception hierarchy.

Every error that is safe to show to the user derives from ForgeCadError and
carries a plain-language message. Anything else is treated as a bug: it is
logged with a traceback and the user sees a generic message.
"""
from __future__ import annotations


class ForgeCadError(Exception):
    """Base class for expected, user-presentable errors."""


class KernelError(ForgeCadError):
    """The geometry kernel could not build, check or exchange a shape."""


class ProfileError(ForgeCadError):
    """A sketch does not describe a usable closed profile."""

    def __init__(self, message: str, entity_ids: tuple[str, ...] = ()):
        super().__init__(message)
        self.entity_ids = tuple(entity_ids)


class FeatureError(ForgeCadError):
    """A feature has invalid parameters or cannot be computed."""


class CommandError(ForgeCadError):
    """A modeling command was rejected or failed."""


class DocumentError(ForgeCadError):
    """A document could not be read, written or kept consistent."""


class ExchangeError(ForgeCadError):
    """A neutral-format import or export failed."""
