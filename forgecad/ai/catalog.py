# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Machine-readable catalogue of modeling commands.

`command_catalog()` returns one entry per registered command with its name,
description and JSON-Schema parameters, derived from the command dataclasses.
It can be handed to a language model as tool definitions; the model's tool
calls are then executed with `Session.execute_dict`, which validates them.
"""
from __future__ import annotations

import dataclasses
import inspect
import typing
from typing import Any

import forgecad.commands  # noqa: F401  (registers commands)
from forgecad.commands.base import registered_commands

_SCALARS = {float: "number", int: "integer", bool: "boolean", str: "string", dict: "object"}


def _schema_for(annotation: Any) -> dict:
    if isinstance(annotation, str):
        annotation = {"float": float, "int": int, "bool": bool, "str": str, "dict": dict,
                      "list[str]": list[str], "float | None": typing.Optional[float],
                      "dict[str, Any]": dict}.get(annotation.replace(" ", "").replace("|None", " | None")
                                                  .replace(" | None", " | None"), annotation)
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if annotation in _SCALARS:
        return {"type": _SCALARS[annotation]}
    if origin is list:
        return {"type": "array", "items": _schema_for(args[0]) if args else {}}
    if origin is dict:
        return {"type": "object"}
    if origin in (typing.Union, getattr(__import__("types"), "UnionType", object)):
        inner = [a for a in args if a is not type(None)]
        schema = _schema_for(inner[0]) if inner else {}
        return {**schema, "nullable": True}
    return {}


def command_catalog() -> list[dict]:
    out = []
    for name, cls in sorted(registered_commands().items()):
        hints = typing.get_type_hints(cls)
        props, required = {}, []
        for f in dataclasses.fields(cls):
            schema = _schema_for(hints.get(f.name, f.type))
            if f.default is not dataclasses.MISSING:
                schema["default"] = f.default
            elif f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
                schema["default"] = f.default_factory()          # type: ignore[misc]
            else:
                required.append(f.name)
            props[f.name] = schema
        doc = inspect.getdoc(cls) or cls.label or name
        out.append({"name": name, "description": doc.split("\n\n")[0].replace("\n", " "),
                    "parameters": {"type": "object", "properties": props, "required": required,
                                   "additionalProperties": False}})
    return out
