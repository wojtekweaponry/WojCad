# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the Claude connection keeps its settings: the API key and model, in claude.json
in the user data folder (readable by this user only), or ANTHROPIC_API_KEY."""

from __future__ import annotations

import json
import os

from forgecad.ai.client import DEFAULT_MODEL


def settings_path() -> str:
    from forgecad.app_info import user_data_dir
    return str(user_data_dir() / "claude.json")


def load(path: str | None = None) -> dict:
    path = path or settings_path()
    data = {"api_key": "", "model": DEFAULT_MODEL, "enabled": True}
    try:
        with open(path, encoding="utf-8") as fh:
            stored = json.load(fh)
        if isinstance(stored, dict):
            data.update({k: stored[k] for k in data if k in stored})
    except (OSError, ValueError):
        pass
    data["key_from_env"] = not data["api_key"] and bool(os.environ.get("ANTHROPIC_API_KEY"))
    if data["key_from_env"]:
        data["api_key"] = os.environ["ANTHROPIC_API_KEY"]
    return data


def save(values: dict, path: str | None = None) -> None:
    path = path or settings_path()
    keep = {"api_key": values.get("api_key", ""), "model": values.get("model", DEFAULT_MODEL),
            "enabled": bool(values.get("enabled", True))}
    if values.get("key_from_env"):
        keep["api_key"] = ""                   # never copy the environment's key into the file
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(keep, fh, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
