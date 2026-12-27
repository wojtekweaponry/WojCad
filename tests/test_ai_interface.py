# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Command catalogue and scripted command runner."""
import json
import math

import pytest

from forgecad.ai.catalog import command_catalog
from forgecad.core.errors import CommandError
from forgecad.document.session import Session
from forgecad.tools.run_commands import run_script


def test_catalog_covers_every_command_with_schemas():
    cat = {c["name"]: c for c in command_catalog()}
    for name in ("create_sketch", "create_extrude", "create_hole", "create_fillet", "create_push_pull",
                 "sketch_add_constraint", "import_file"):
        assert name in cat
    ext = cat["create_extrude"]["parameters"]
    assert ext["properties"]["distance"]["type"] == "number"
    assert ext["properties"]["through_all"]["type"] == "boolean"
    assert cat["sketch_add_constraint"]["parameters"]["properties"]["refs"]["type"] == "array"
    assert cat["create_fillet"]["parameters"]["properties"]["edges"]["type"] == "object"
    json.dumps(command_catalog(), default=str)            # serialisable for an LLM tool list
    assert all(c["description"] for c in cat.values())


def test_script_builds_a_bracket(fake_kernel):
    script = [
        {"command": "create_sketch", "plane": "XY", "as": "base"},
        {"command": "sketch_add_rectangle", "sketch_id": "$base", "x1": 0, "y1": 0, "x2": 60, "y2": 40, "as": "outline"},
        {"command": "create_extrude", "sketch_id": "$base", "distance": 8, "as": "plate"},
        {"command": "create_sketch", "plane": "XY", "offset": 8, "as": "marks"},
        {"command": "sketch_add_circle", "sketch_id": "$marks", "cx": 10, "cy": 10, "radius": 1},
        {"command": "sketch_add_circle", "sketch_id": "$marks", "cx": 50, "cy": 30, "radius": 1},
        {"command": "create_hole", "sketch_id": "$marks", "target": "$plate", "size": "M5", "depth": 8},
    ]
    s = Session(fake_kernel)
    log = run_script(s, script)
    assert len(log) == 7 and s.report.ok
    body = s.document.bodies()[0]
    assert body.signature.volume == pytest.approx(60 * 40 * 8 - 2 * math.pi * 2.75 ** 2 * 8, rel=1e-9)


def test_script_stops_at_first_error(fake_kernel):
    s = Session(fake_kernel)
    with pytest.raises(CommandError):
        run_script(s, [{"command": "create_sketch", "as": "a"},
                       {"command": "create_extrude", "sketch_id": "$a", "distance": -1}])
    with pytest.raises(KeyError):
        run_script(Session(fake_kernel), [{"command": "create_extrude", "sketch_id": "$missing"}])
