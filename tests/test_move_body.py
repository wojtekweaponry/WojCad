# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Move / rotate body feature (fake kernel; real kernel in test_occt_kernel.py)."""
import pytest

from forgecad.core.errors import CommandError
from forgecad.document.session import Session


def box(s):
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    return s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]


def test_move_and_rotate(fake_kernel):
    s = Session(fake_kernel)
    eid = box(s)
    mid = s.execute_dict({"command": "create_move_body", "target": eid, "dx": 5, "dz": -2,
                          "axis": "Z", "angle": 90})["feature_id"]
    f = s.document.find(mid)
    assert f.status.name == "OK"
    assert f.result.native["bbox"] == pytest.approx([-25, 0, -2, 5, 40, 8], abs=1e-9)
    assert [b.id for b in s.document.bodies()] == [mid]
    s.execute_dict({"command": "set_feature_params", "feature_id": mid, "params": {"angle": 0.0}})
    assert s.document.find(mid).result.native["bbox"] == pytest.approx([5, 0, -2, 45, 30, 8], abs=1e-9)


def test_move_errors(fake_kernel):
    s = Session(fake_kernel)
    eid = box(s)
    with pytest.raises(CommandError):
        s.execute_dict({"command": "create_move_body", "target": "nope", "dx": 1})
    with pytest.raises(Exception):
        s.execute_dict({"command": "create_move_body", "target": eid})          # nothing to do
    with pytest.raises(Exception):
        s.execute_dict({"command": "create_move_body", "target": eid, "angle": 400, "axis": "Z"})
