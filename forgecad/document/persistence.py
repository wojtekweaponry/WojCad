# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Native .fcad file format.

A .fcad file is UTF-8 JSON holding the parametric history (features, sketches,
parameters), document settings, and a `verification` block with the measured
signature of every computed feature at save time. On open the model is
recomputed from the history and compared against those signatures, so a
change in the kernel or in ForgeCAD that alters geometry is detected instead
of going unnoticed.

Saving is atomic: the data is written to a temporary file in the same folder
and then swapped in, so a crash mid-save cannot destroy the previous file.
"""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any

from forgecad import __version__
from forgecad.app_info import FORMAT_ID, SCHEMA_VERSION
from forgecad.core.errors import DocumentError
from forgecad.document.document import Document
from forgecad.kernel.types import ShapeSignature


def save_document(document: Document, path: str) -> None:
    write_document_file(document, path)
    document.path, document.dirty = path, False
    document.name = os.path.splitext(os.path.basename(path))[0]


def write_document_file(document: Document, path: str) -> None:
    """Write a document atomically without changing its path, name or dirty flag."""
    payload: dict[str, Any] = {
        "format": FORMAT_ID,
        "schema_version": SCHEMA_VERSION,
        "app_version": __version__,
        "document": document.to_dict(),
        "verification": {f.id: f.signature.to_dict() for f in document.features
                         if f.signature is not None and not f.result_is_stale},
    }
    folder = os.path.dirname(os.path.abspath(path))
    try:
        fd, tmp = tempfile.mkstemp(prefix=".fcad-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except OSError as exc:
        raise DocumentError(f"Could not save '{path}': {exc.strerror or exc}.") from exc


def load_document(path: str) -> tuple[Document, dict[str, ShapeSignature]]:
    """Read a .fcad file. Returns the (not yet computed) document and saved signatures."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError as exc:
        raise DocumentError(f"Could not open '{path}': {exc.strerror or exc}.") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DocumentError(f"'{os.path.basename(path)}' is not a readable ForgeCAD document.") from exc
    if not isinstance(payload, dict) or payload.get("format") != FORMAT_ID:
        raise DocumentError(f"'{os.path.basename(path)}' is not a ForgeCAD document.")
    version = payload.get("schema_version")
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise DocumentError(
            f"'{os.path.basename(path)}' was saved by a newer version of the application "
            f"(format {version}); this version reads up to format {SCHEMA_VERSION}.")
    document = Document()
    if not isinstance(payload.get("document"), dict):
        raise DocumentError("The document file has no model data.")
    document.load_dict(payload["document"])
    document.path, document.dirty = path, False
    document.name = os.path.splitext(os.path.basename(path))[0]
    try:
        saved = {str(fid): ShapeSignature.from_dict(sig)
                 for fid, sig in dict(payload.get("verification", {})).items()}
    except (KeyError, TypeError, ValueError):
        saved = {}
    return document, saved
