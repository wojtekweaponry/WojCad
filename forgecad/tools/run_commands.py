# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Build a part from a JSON list of commands (scripted or AI-generated).

    python -m forgecad.tools.run_commands script.json OUTPUT.fcad [--step OUT.step]
    python -m forgecad.tools.run_commands --catalog > commands.json

The script is a JSON array of objects like
    {"command": "create_sketch", "plane": "XY", "as": "base_sketch"}
An optional "as" names the result; later commands can refer to it as
"$base_sketch" in any string argument (or list of strings). Each command is
validated exactly as in the application; the run stops at the first error,
reports it, and writes nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any


def _resolve(value: Any, names: dict[str, str]) -> Any:
    if isinstance(value, str) and value.startswith("$"):
        if value[1:] not in names:
            raise KeyError(f"unknown reference {value}")
        return names[value[1:]]
    if isinstance(value, list):
        return [_resolve(v, names) for v in value]
    if isinstance(value, dict):
        return {k: _resolve(v, names) for k, v in value.items()}
    return value


def run_script(session, script: list[dict]) -> list[str]:
    """Execute commands; returns log lines. Raises ForgeCadError/KeyError on the first failure."""
    from forgecad.core.errors import CommandError
    names: dict[str, str] = {}
    log = []
    for index, step in enumerate(script, 1):
        if not isinstance(step, dict):
            raise CommandError(f"Step {index} is not an object.")
        step = dict(step)
        alias = step.pop("as", None)
        resolved = _resolve(step, names)
        result = session.execute_dict(resolved)
        if alias:
            names[alias] = result.get("feature_id") or (result.get("entity_ids") or [None])[0] \
                or result.get("constraint_id")
            if result.get("entity_ids"):
                for i, eid in enumerate(result["entity_ids"]):
                    names[f"{alias}[{i}]"] = eid
        log.append(f"{index}: {step.get('command')} -> {result}")
    return log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecad.tools.run_commands")
    parser.add_argument("script", nargs="?")
    parser.add_argument("output", nargs="?")
    parser.add_argument("--step", help="also export verified STEP")
    parser.add_argument("--catalog", action="store_true", help="print the command catalogue as JSON")
    args = parser.parse_args(argv)
    if args.catalog:
        from forgecad.ai.catalog import command_catalog
        print(json.dumps(command_catalog(), indent=1, default=str))
        return 0
    if not args.script or not args.output:
        parser.error("script and output are required")
    from forgecad.core.errors import ForgeCadError
    from forgecad.document.session import Session
    from forgecad.kernel.occt_kernel import OcctKernel
    with open(args.script, encoding="utf-8") as fh:
        script = json.load(fh)
    session = Session(OcctKernel())
    try:
        for line in run_script(session, script):
            print(line)
    except (ForgeCadError, KeyError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    if not session.report.ok:
        print(session.report.summary(), file=sys.stderr)
        return 1
    session.save(args.output)
    print(f"Saved {args.output}")
    if args.step:
        report = session.export(args.step)
        print(report.summary())
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
