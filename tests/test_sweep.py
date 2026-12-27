# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Sweep along a path (analytic kernel) and path extraction."""
import math

import pytest

from forgecad.core.errors import CommandError, ProfileError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.sketch.profiles import extract_path
from forgecad.sketch.sketch import Sketch


def run(s, **kw):
    return s.execute_dict(kw)


def bent_path(s):
    path = run(s, command="create_sketch", plane="XZ")["feature_id"]
    run(s, command="sketch_add_line", sketch_id=path, x1=0, y1=0, x2=0, y2=50, auto_constrain=False)
    run(s, command="sketch_add_line", sketch_id=path, x1=0, y1=50, x2=30, y2=50, auto_constrain=False)
    corner = s.document.find(path).sketch.find_point(0, 50)
    run(s, command="sketch_fillet_corner", sketch_id=path, point_id=corner, radius=10)
    return path


def test_extract_path_orders_open_chain():
    sk = Sketch()
    sk.add_line(10, 0, 10, 10)
    sk.add_line(0, 0, 10, 0)          # drawn out of order
    segs = extract_path(sk)
    assert len(segs) == 2 and segs[0].end == segs[1].start
    bad = Sketch()
    bad.add_line(0, 0, 10, 0)
    bad.add_line(20, 0, 30, 0)
    with pytest.raises(ProfileError):
        extract_path(bad)
    circ = Sketch()
    circ.add_circle(0, 0, 3)
    with pytest.raises(ProfileError):
        extract_path(circ)


def test_sweep_pipe_along_bent_path(fake_kernel):
    s = Session(fake_kernel)
    prof = run(s, command="create_sketch", plane="XY")["feature_id"]
    run(s, command="sketch_add_circle", sketch_id=prof, cx=0, cy=0, radius=3)
    path = bent_path(s)
    sw = run(s, command="create_sweep", profile=prof, path=path)["feature_id"]
    f = s.document.find(sw)
    length = 40 + 20 + math.pi / 2 * 10
    assert f.status is FeatureStatus.OK and f.signature.volume == pytest.approx(math.pi * 9 * length)
    with pytest.raises(CommandError):
        run(s, command="create_sweep", profile=prof, path=prof)
