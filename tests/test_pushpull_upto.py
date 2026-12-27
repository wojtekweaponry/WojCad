# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Push/pull up to a face (fake kernel; real kernel in test_occt_kernel.py)."""
import pytest

from forgecad.core.errors import CommandError
from forgecad.document.session import Session


def box(s):
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    return s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]


def test_up_to_face_on_fake(fake_kernel):
    s = Session(fake_kernel)
    eid = box(s)
    pid = s.execute_dict({"command": "create_push_pull", "target": eid,
                          "faces": {"select": "plane", "normal": "Z", "value": 10.0},
                          "distance": 0, "up_to": {"select": "plane", "normal": "Z", "value": 25.0}})["feature_id"]
    f = s.document.find(pid)
    assert f.status.name == "OK" and f.name.startswith("Push/pull to face")
    assert f.result.native["volume"] == pytest.approx(40 * 30 * 25)
    assert f.param_specs() == []                       # the distance is not used
    assert s.document.to_dict()["features"][-1]["params"]["up_to"]["value"] == 25.0


def test_zero_distance_needs_a_target(fake_kernel):
    s = Session(fake_kernel)
    eid = box(s)
    with pytest.raises(CommandError, match="cannot be zero"):
        s.execute_dict({"command": "create_push_pull", "target": eid,
                        "faces": {"select": "plane", "normal": "Z", "value": 10.0}, "distance": 0})
