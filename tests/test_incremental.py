# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Incremental recompute: only changed features and their dependents are rebuilt."""
import pytest

from forgecad.commands.modeling import (AddCircle, AddRectangle, CreateExtrude, CreateSketch,
                                        SetFeatureParams)
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus
from forgecad.features.engine import ResultCache


def two_parts(s):
    ids = []
    for x in (0, 100):
        sid = s.execute(CreateSketch())["feature_id"]
        s.execute(AddRectangle(sketch_id=sid, x1=x, y1=0, x2=x + 10, y2=10))
        ids.append((sid, s.execute(CreateExtrude(sketch_id=sid, distance=5))["feature_id"]))
    return ids


def test_editing_one_part_does_not_rebuild_the_other(fake_kernel):
    s = Session(fake_kernel)
    (s1, e1), (s2, e2) = two_parts(s)
    fake_kernel.extrude_calls = 0
    s.execute(SetFeatureParams(feature_id=e2, params={"distance": 8}))
    assert fake_kernel.extrude_calls == 1
    assert s.report.computed == 1 and s.report.reused == 3
    s.execute(AddCircle(sketch_id=s1, cx=5, cy=5, radius=1))   # sketch and its extrude rebuild
    assert fake_kernel.extrude_calls == 2 and s.report.computed == 2


def test_undo_redo_reuse_cached_results(fake_kernel):
    s = Session(fake_kernel)
    (_, e1), _ = two_parts(s)
    s.execute(SetFeatureParams(feature_id=e1, params={"distance": 9}))
    fake_kernel.extrude_calls = 0
    s.undo()
    s.redo()
    s.undo()
    assert fake_kernel.extrude_calls == 0
    assert s.document.find(e1).signature.volume == pytest.approx(500)


def test_results_are_identical_with_and_without_cache(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    two_parts(s)
    path = str(tmp_path / "a.fcad")
    s.save(path)
    s.bus.cache.clear()
    from forgecad.features.engine import recompute
    recompute(s.document, fake_kernel)        # no cache: everything computed fresh
    fresh = {f.id: f.signature for f in s.document.features}
    reopened = Session.open(path, fake_kernel)
    assert {f.id: f.signature for f in reopened.document.features} == fresh
    assert reopened.load_warnings == []


def test_failures_are_not_cached(fake_kernel):
    s = Session(fake_kernel)
    (_, e1), _ = two_parts(s)
    fake_kernel.fail_extrude = True
    s.execute(SetFeatureParams(feature_id=e1, params={"distance": 7}))
    assert s.document.find(e1).status is FeatureStatus.FAILED
    fake_kernel.fail_extrude = False
    s.undo()
    s.redo()                                  # same parameters as the failed attempt
    assert s.document.find(e1).status is FeatureStatus.OK


def test_renaming_does_not_change_the_fingerprint(fake_kernel):
    from forgecad.features.engine import fingerprint
    s = Session(fake_kernel)
    (sid, _), _ = two_parts(s)
    f = s.document.find(sid)
    before = fingerprint(f, [])
    f.name = "Base plate sketch"
    assert fingerprint(f, []) == before
    assert fingerprint(f, ["x"]) != before


def test_cache_is_bounded():
    cache = ResultCache(capacity=2)
    for k in "abc":
        cache.put(k, k)
    assert len(cache) == 2 and cache.get("a") is None and cache.get("c") == "c"
