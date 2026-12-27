# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""SolveSpace fallback solver (py-slvs). Every answer is checked against ForgeCAD's own equations."""
import math

import pytest

pytest.importorskip("py_slvs", reason="py-slvs is not installed")

from forgecad.sketch import constraints as cs  # noqa: E402
from forgecad.sketch import slvs_backend  # noqa: E402
from forgecad.sketch.sketch import Sketch  # noqa: E402


def residual(sk):
    system = cs._System(sk, sk.constraints_list())
    f, _ = system.rows(system.m.x0)
    return float((f ** 2).sum()) ** 0.5


def jiggle(sk, amount=0.7):
    for i, p in enumerate(sk.points.values()):
        p.x += amount * math.sin(i + 1)
        p.y += amount * math.cos(2 * i + 1)
    for c in sk.circles.values():
        c.radius *= 1.07


def bracket():
    """A sketch using most constraint types, built (and solved) with ForgeCAD's solver."""
    sk = Sketch()
    l1, l2, l3, l4 = sk.add_rectangle(0, 0, 60, 40)
    sk.add_constraint("coincident", [sk.lines[l1].p1, cs.ORIGIN])
    sk.add_constraint("length", [l1], 60)
    sk.add_constraint("vertical_distance", [sk.lines[l2].p1, sk.lines[l2].p2], 40)
    hole = sk.add_circle(15, 20, 5)
    sk.add_constraint("radius", [hole], 5)
    sk.add_constraint("horizontal_distance", [cs.ORIGIN, sk.circles[hole].center], 15)
    sk.add_constraint("distance", [sk.lines[l1].p1, sk.circles[hole].center], math.hypot(15, 20))
    hole2 = sk.add_circle(45, 20, 4)
    sk.add_constraint("equal_radius", [hole, hole2])
    sk.add_constraint("horizontal_distance", [sk.circles[hole].center, sk.circles[hole2].center], 30)
    sk.add_constraint("vertical_distance", [sk.circles[hole].center, sk.circles[hole2].center], 0)
    boss = sk.add_circle(30, 60, 10)
    sk.add_constraint("tangent", [l3, boss])
    sk.add_constraint("diameter", [boss], 20)
    sk.add_constraint("horizontal_distance", [cs.ORIGIN, sk.circles[boss].center], 30)
    rib = sk.add_line(10, 5, 50, 35)
    sk.add_constraint("angle", [l1, rib], 30)
    sk.add_constraint("point_on_line", [sk.lines[rib].p1, l1])
    return sk


def test_slvs_solves_a_jiggled_sketch_and_forgecad_confirms_it():
    sk = bracket()
    assert residual(sk) < 1e-7
    jiggle(sk)
    assert residual(sk) > 1e-3
    assert slvs_backend.solve(sk)
    assert residual(sk) < 1e-7


@pytest.mark.parametrize("ctype", ["parallel", "perpendicular", "equal_length", "symmetric", "midpoint",
                                   "concentric", "point_on_circle", "fix"])
def test_more_types(ctype):
    sk = Sketch()
    a = sk.add_line(0, 0, 10, 1)
    b = sk.add_line(3, 5, 12, 9)
    c1 = sk.add_circle(20, 20, 5)
    c2 = sk.add_circle(22, 21, 3)
    refs = {"parallel": [a, b], "perpendicular": [a, b], "equal_length": [a, b],
            "symmetric": [sk.lines[b].p1, sk.lines[b].p2, a], "midpoint": [sk.lines[b].p1, a],
            "concentric": [c1, c2], "point_on_circle": [sk.lines[b].p2, c1], "fix": [sk.lines[a].p1]}[ctype]
    sk.add_constraint(ctype, refs)
    jiggle(sk, 0.3)
    assert slvs_backend.solve(sk)
    assert residual(sk) < 1e-7


def test_wrong_or_impossible_answers_leave_the_sketch_alone():
    sk = Sketch()
    ln = sk.add_line(0, 0, 10, 0)
    sk.constraints["x1"] = cs.Constraint("x1", "length", (ln,), 10.0)
    sk.constraints["x2"] = cs.Constraint("x2", "length", (ln,), 20.0)       # contradiction
    before = [(p.x, p.y) for p in sk.points.values()]
    assert not slvs_backend.solve(sk)
    assert [(p.x, p.y) for p in sk.points.values()] == before


def test_fallback_runs_only_when_the_builtin_solver_fails(monkeypatch):
    sk = bracket()
    jiggle(sk)
    monkeypatch.setattr(cs._System, "solve", lambda self: (self.m.x0, False, 1.0))
    assert cs.solve_sketch(sk) and residual(sk) < 1e-7
    jiggle(sk)
    monkeypatch.setenv("FORGECAD_SOLVER", "builtin")
    assert not cs.solve_sketch(sk)
