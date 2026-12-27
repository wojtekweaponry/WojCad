# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Native CAD files (Solid Edge, SolidWorks, Inventor, ...) through cadmpeg.

cadmpeg (https://github.com/cadmpeg/cadmpeg, Apache-2.0) is an independent
open-source command-line converter. ForgeCAD runs it as a separate program,
when it is installed, to turn a native file into STEP, then imports that STEP
with the normal diagnosis and repair. Nothing of cadmpeg is linked into
ForgeCAD. Only geometry transfers; feature history does not.

Support in cadmpeg varies by format and is early for some (Solid Edge was at
its "geometry" level in late 2026). Check imported parts carefully.

Locating cadmpeg: the FORGECAD_CADMPEG environment variable (full path to the
executable), otherwise `cadmpeg` on the PATH, otherwise ~/.cargo/bin.
Install with Rust:  cargo install --git https://github.com/cadmpeg/cadmpeg cadmpeg
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from forgecad.core.errors import ExchangeError

NATIVE_FORMATS = {
    ".par": "Solid Edge part", ".psm": "Solid Edge sheet metal", ".asm": "Solid Edge assembly",
    ".sldprt": "SolidWorks part", ".ipt": "Inventor part", ".iam": "Inventor assembly",
    ".catpart": "CATIA V5 part", ".f3d": "Fusion 360 design", ".3dm": "Rhino model",
    ".ad_prt": "Alibre part", ".sat": "ACIS", ".sab": "ACIS (binary)", ".fcstd": "FreeCAD document",
}
TIMEOUT_S = 300


def find_cadmpeg() -> str | None:
    explicit = os.environ.get("FORGECAD_CADMPEG")
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    found = shutil.which("cadmpeg")
    if found:
        return found
    for name in ("cadmpeg.exe", "cadmpeg"):
        candidate = os.path.join(os.path.expanduser("~"), ".cargo", "bin", name)
        if os.path.isfile(candidate):
            return candidate
    return None


def convert_to_step(path: str) -> tuple[str, str]:
    """Convert a native file to a temporary STEP file. Returns (step_path, note).
    The caller deletes the temporary file."""
    name = os.path.basename(path)
    kind = NATIVE_FORMATS.get(os.path.splitext(path)[1].lower())
    if kind is None:
        raise ExchangeError(f"'{name}' is not a native CAD format ForgeCAD knows how to convert.")
    exe = find_cadmpeg()
    if exe is None:
        raise ExchangeError(
            f"'{name}' is a {kind} file. Importing it needs the free converter cadmpeg, which is not "
            "installed. Install Rust from https://rustup.rs, then run:  cargo install --git "
            "https://github.com/cadmpeg/cadmpeg cadmpeg  - or export STEP from the original program.")
    fd, out = tempfile.mkstemp(suffix=".step")
    os.close(fd)
    try:
        proc = subprocess.run([exe, "convert", path, "-o", out], capture_output=True, text=True,
                              timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        os.unlink(out)
        raise ExchangeError(f"Converting '{name}' took longer than {TIMEOUT_S} s and was stopped.") from None
    except OSError as exc:
        os.unlink(out)
        raise ExchangeError(f"cadmpeg could not be started ({exc}).") from None
    if proc.returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) == 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        if os.path.exists(out):
            os.unlink(out)
        raise ExchangeError(f"cadmpeg could not convert '{name}'" + (f": {detail[-1]}" if detail else "."))
    note = f"Converted from {kind} by cadmpeg (geometry only; feature history is not transferred)."
    losses = [ln for ln in (proc.stdout + proc.stderr).splitlines() if "loss" in ln.lower()]
    if losses:
        note += f" cadmpeg reported {len(losses)} loss line(s); check the part carefully."
    return out, note
