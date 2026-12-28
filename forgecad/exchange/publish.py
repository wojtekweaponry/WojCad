# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Export sets: write a part in several formats at once, each verified, with a
dated backup of the whole set.

    publish(session)            # uses the document's saved export-set settings
    publish(session, PublishSettings(formats=["step", "iges", "stl"]))

Every file is written under a temporary name and read back; only when it
verifies does it replace the previous file of that name, so a failed export
never destroys a good one. After the set is written, the ForgeCAD document
and every exported file are copied into `backups/<date time>/` inside the
export folder, and only the newest `keep` backups are kept.

Parasolid (.x_t) is not offered: writing it needs Siemens' licensed Parasolid
kernel or OCCT's paid exchange component. STEP is what other CAD systems
(SolidWorks, Solid Edge, NX, Fusion, Inventor) read best in its place.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field

from forgecad.app_info import FILE_EXTENSION
from forgecad.core.errors import ExchangeError

log = logging.getLogger(__name__)

# format -> (file suffix, label)
PUBLISH_FORMATS = {
    "step": (".step", "STEP (any CAD system)"),
    "iges": (".igs", "IGES (older CAD, CAM)"),
    "stl": (".stl", "STL (3D printing)"),
    "3mf": (".3mf", "3MF (3D printing, keeps parts and names)"),
    "3dm": (".3dm", "Rhino 3DM (meshes)"),
    "drawing": ("_drawing.dxf", "Drawing (DXF + printable SVG)"),
}
DEFAULT_FORMATS = ["step", "iges", "stl"]
_BACKUP_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}(_\d+)?$")


@dataclass
class PublishSettings:
    formats: list[str] = field(default_factory=lambda: list(DEFAULT_FORMATS))
    folder: str = ""            # empty: "<document name> exports" next to the document
    on_save: bool = False       # write the set again every time the document is saved
    backup: bool = True
    keep: int = 10              # backups kept (oldest removed first)
    quality: str = "fine"       # mesh accuracy for STL / 3MF / 3DM
    unit: str = ""              # empty: the document's unit

    def check(self) -> "PublishSettings":
        unknown = [f for f in self.formats if f not in PUBLISH_FORMATS]
        if unknown:
            if any(f.lower() in ("parasolid", "x_t", "x_b") for f in unknown):
                raise ExchangeError("ForgeCAD cannot write Parasolid files: that format needs Siemens' "
                                    "licensed kernel. Send STEP instead; every CAD system that reads "
                                    "Parasolid reads STEP.")
            raise ExchangeError(f"Unknown export format {', '.join(unknown)}. "
                                f"Choose from {', '.join(PUBLISH_FORMATS)}.")
        if not self.formats:
            raise ExchangeError("Choose at least one format to export.")
        if self.keep < 1:
            raise ExchangeError("Keep at least one backup.")
        if self.quality not in ("fine", "standard", "coarse"):
            raise ExchangeError("Mesh quality must be fine, standard or coarse.")
        if self.unit not in ("", "mm", "inch"):
            raise ExchangeError("Unit must be mm or inch.")
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "PublishSettings":
        data = dict(data or {})
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        if "formats" in known:
            known["formats"] = [str(f).lower() for f in known["formats"]]
        return cls(**known).check()


@dataclass
class PublishedFile:
    fmt: str
    path: str
    ok: bool
    message: str


@dataclass
class PublishResult:
    folder: str
    files: list[PublishedFile]
    backup: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.files) and all(f.ok for f in self.files)

    def summary(self) -> str:
        good = [f for f in self.files if f.ok]
        bad = [f for f in self.files if not f.ok]
        text = (f"Exported and verified {len(good)} of {len(self.files)} files in {self.folder}: "
                + ", ".join(os.path.basename(f.path) for f in good) + ".")
        for f in bad:
            text += f" {f.fmt.upper()} failed: {f.message}"
        if self.backup:
            text += f" Backup: {os.path.basename(self.backup)}."
        return text


def settings_of(document) -> PublishSettings:
    return PublishSettings.from_dict(document.properties.get("publish"))


def default_folder(document) -> str:
    if not document.path:
        raise ExchangeError("Save the document first, or choose a folder for the export set.")
    base = os.path.splitext(document.path)[0]
    return base + " exports"


def _base_name(document) -> str:
    name = os.path.splitext(os.path.basename(document.path))[0] if document.path else document.name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "part"


def publish(session, settings: PublishSettings | None = None) -> PublishResult:
    """Write every chosen format, verified, then back the set up."""
    document = session.document
    settings = (settings or settings_of(document)).check()
    folder = os.path.abspath(settings.folder or default_folder(document))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise ExchangeError(f"Could not create the export folder '{folder}': {exc.strerror or exc}.") from exc
    name = _base_name(document)
    files: list[PublishedFile] = []
    for fmt in dict.fromkeys(settings.formats):          # each once, in the order chosen
        final = os.path.join(folder, name + PUBLISH_FORMATS[fmt][0])
        files.append(_write_one(session, fmt, final, settings))
    result = PublishResult(folder, files)
    if settings.backup and any(f.ok for f in files):
        result.backup = _backup(document, folder, name, [f for f in files if f.ok], settings.keep)
    return result


def _temp_path(final: str) -> str:
    folder, base = os.path.split(final)
    return os.path.join(folder, ".~" + base)       # same suffix, so the writer picks the right format


def _companions(fmt: str, path: str) -> list[str]:
    return [os.path.splitext(path)[0] + ".svg"] if fmt == "drawing" else []


def _write_one(session, fmt: str, final: str, settings: PublishSettings) -> PublishedFile:
    temp = _temp_path(final)
    try:
        if fmt == "drawing":
            message = session.export_drawing(temp)["summary"]
            ok = True
        else:
            report = session.export(temp, fmt=fmt, unit=settings.unit or None, quality=settings.quality)
            ok, message = report.ok, report.summary()
        if not ok:
            return PublishedFile(fmt, final, False, message + " The previous file was left as it was.")
        for t, f in zip([temp] + _companions(fmt, temp), [final] + _companions(fmt, final)):
            os.replace(t, f)
        return PublishedFile(fmt, final, True, message.replace(os.path.basename(temp), os.path.basename(final)))
    except ExchangeError as exc:
        return PublishedFile(fmt, final, False, str(exc))
    except Exception as exc:            # one format failing never stops the others
        log.exception("Export set: %s failed", fmt)
        return PublishedFile(fmt, final, False, f"unexpected error ({type(exc).__name__}); see the log.")
    finally:
        for t in [temp] + _companions(fmt, temp):
            if os.path.exists(t):
                try:
                    os.remove(t)
                except OSError:
                    pass


def _backup(document, folder: str, name: str, files: list[PublishedFile], keep: int) -> str:
    from forgecad.document.persistence import write_document_file
    root = os.path.join(folder, "backups")
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    target, n = os.path.join(root, stamp), 1
    while os.path.exists(target):
        n += 1
        target = os.path.join(root, f"{stamp}_{n}")
    try:
        os.makedirs(target)
        write_document_file(document, os.path.join(target, name + FILE_EXTENSION))
        for f in files:
            for path in [f.path] + _companions(f.fmt, f.path):
                if os.path.exists(path):
                    shutil.copy2(path, target)
    except OSError as exc:
        raise ExchangeError(f"The files were exported, but the backup to '{target}' failed: "
                            f"{exc.strerror or exc}.") from exc
    _prune(root, keep)
    return target


def _prune(root: str, keep: int) -> None:
    """Remove the oldest backups beyond `keep`. Only folders ForgeCAD named are touched."""
    ours = sorted(d for d in os.listdir(root)
                  if _BACKUP_NAME.match(d) and os.path.isdir(os.path.join(root, d)))
    for old in ours[:-keep] if len(ours) > keep else []:
        shutil.rmtree(os.path.join(root, old), ignore_errors=True)


def list_backups(folder: str) -> list[str]:
    root = os.path.join(folder, "backups")
    if not os.path.isdir(root):
        return []
    return sorted((os.path.join(root, d) for d in os.listdir(root) if _BACKUP_NAME.match(d)), reverse=True)
