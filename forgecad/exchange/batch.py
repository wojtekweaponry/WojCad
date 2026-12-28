# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Batch export of ForgeCAD documents to STEP, IGES or STL.

Each document is opened, rebuilt from its history, and exported with the same
verification as an interactive export. A document is skipped, with a reason,
if any feature fails to rebuild, if it rebuilds differently from when it was
saved, or if the target file exists and overwriting was not requested.
One bad file never stops the batch.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Callable, Iterable

from forgecad.app_info import FILE_EXTENSION
from forgecad.core.errors import ForgeCadError
from forgecad.kernel.interface import GeometryKernel

log = logging.getLogger(__name__)
FORMAT_EXTENSIONS = {"step": ".step", "iges": ".igs", "stl": ".stl", "3mf": ".3mf", "3dm": ".3dm"}


@dataclass
class BatchItem:
    source: str
    target: str
    ok: bool
    message: str


def find_documents(folder: str, recursive: bool = False) -> list[str]:
    found = []
    if recursive:
        for root, _dirs, files in os.walk(folder):
            found += [os.path.join(root, f) for f in files if f.lower().endswith(FILE_EXTENSION)]
    else:
        found = [os.path.join(folder, f) for f in os.listdir(folder)
                 if f.lower().endswith(FILE_EXTENSION) and os.path.isfile(os.path.join(folder, f))]
    return sorted(found)


def batch_export(sources: Iterable[str], out_dir: str, kernel: GeometryKernel, fmt: str = "step",
                 unit: str | None = None, overwrite: bool = False, quality: str = "fine",
                 progress: Callable[[int, int, str], bool] | None = None) -> list[BatchItem]:
    """Export each document. `progress(done, total, name)` may return False to cancel."""
    from forgecad.document.session import Session  # local import: session imports exchange

    if fmt not in FORMAT_EXTENSIONS:
        raise ForgeCadError(f"Unknown export format '{fmt}'. Use step, iges, stl, 3mf or 3dm.")
    sources = list(sources)
    os.makedirs(out_dir, exist_ok=True)
    results: list[BatchItem] = []
    for index, source in enumerate(sources):
        name = os.path.splitext(os.path.basename(source))[0]
        target = os.path.join(out_dir, name + FORMAT_EXTENSIONS[fmt])
        if progress is not None and progress(index, len(sources), name) is False:
            break
        try:
            if os.path.exists(target) and not overwrite:
                raise ForgeCadError("the output file already exists (overwrite was not requested)")
            session = Session.open(source, kernel)
            if not session.report.ok:
                raise ForgeCadError("the model does not rebuild cleanly - " + session.report.summary())
            if session.load_warnings:
                raise ForgeCadError("the model rebuilds differently from when it was saved - "
                                    + " ".join(session.load_warnings))
            report = session.export(target, fmt=fmt, unit=unit, quality=quality)
            results.append(BatchItem(source, target, report.ok, report.summary()))
        except ForgeCadError as exc:
            results.append(BatchItem(source, target, False, f"Skipped {name}: {exc}"))
        except Exception as exc:  # never let one file stop the batch
            log.exception("Batch export failed for %s", source)
            results.append(BatchItem(source, target, False,
                                     f"Skipped {name}: unexpected internal error ({type(exc).__name__})."))
    if progress is not None:
        progress(len(sources), len(sources), "")
    return results


def summarize(results: list[BatchItem]) -> str:
    good = sum(1 for r in results if r.ok)
    lines = [f"Batch export: {good} of {len(results)} document(s) exported and verified."]
    lines += [("  OK    " if r.ok else "  FAIL  ") + r.message for r in results]
    return "\n".join(lines)
