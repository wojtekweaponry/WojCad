# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""3D raster finishing (cam/surface.py): drop-cutter against exact answers."""
import math

import numpy as np
import pytest

from forgecad.cam.surface import RasterSettings, Tool, drop_cutter, gouges, raster, read_moves, write_gcode
from forgecad.core.errors import ExchangeError


def quad(a, b, c, d):
    return [(a, b, c), (a, c, d)]


def box(x=40.0, y=30.0, z=10.0):
    t = []
    t += quad((0, 0, z), (x, 0, z), (x, y, z), (0, y, z)) + quad((0, 0, 0), (0, y, 0), (x, y, 0), (x, 0, 0))
    t += quad((0, 0, 0), (x, 0, 0), (x, 0, z), (0, 0, z)) + quad((0, y, 0), (0, y, z), (x, y, z), (x, y, 0))
    t += quad((0, 0, 0), (0, 0, z), (0, y, z), (0, y, 0)) + quad((x, 0, 0), (x, y, 0), (x, y, z), (x, 0, z))
    return np.array(t, float)


def ramp(slope_deg=30.0, length=20.0, width=20.0):
    """A plane rising along +X: z = x tan(slope), x in [0, length]."""
    h = length * math.tan(math.radians(slope_deg))
    return np.array(quad((0, 0, 0), (length, 0, h), (length, width, h), (0, width, 0)), float)


def sphere(R, n=240):
    tris = []
    th = np.linspace(0, math.pi, n // 2 + 1)
    ph = np.linspace(0, 2 * math.pi, n + 1)

    def p(t, f):
        return (R * math.sin(t) * math.cos(f), R * math.sin(t) * math.sin(f), R * math.cos(t))
    for i in range(len(th) - 1):
        for j in range(len(ph) - 1):
            a, b, c, d = p(th[i], ph[j]), p(th[i + 1], ph[j]), p(th[i + 1], ph[j + 1]), p(th[i], ph[j + 1])
            tris += [(a, b, c), (a, c, d)]
    return np.array(tris, float)


def test_ball_on_a_box_touches_top_edge_and_side():
    z = drop_cutter(box(), Tool("ball", 6.0), [(20, 15), (-2, 15), (-3, 15), (43, 20), (-4, 15)])
    assert z[0] == pytest.approx(10.0)                         # resting on the top
    assert z[1] == pytest.approx(10 + math.sqrt(5) - 3)        # rolling over the top edge, 2 mm out
    assert z[2] == pytest.approx(7.0) and z[3] == pytest.approx(7.0)   # touching the edge at the equator
    assert z[4] == -np.inf                                     # misses the part


def test_flat_mill_on_a_box_and_a_ramp():
    z = drop_cutter(box(), Tool("flat", 6.0), [(20, 15), (-2.9, 15), (-3.1, 15)])
    assert list(z[:2]) == pytest.approx([10.0, 10.0]) and z[2] == -np.inf
    # on a plane rising along +X a flat mill rests on the uphill point of its rim: z = (x + r) tan(a)
    s = math.tan(math.radians(30))
    z = drop_cutter(ramp(), Tool("flat", 6.0), [(10, 10), (5, 10)])
    assert list(z) == pytest.approx([(10 + 3) * s, (5 + 3) * s])
    zb = drop_cutter(ramp(), Tool("ball", 6.0), [(10, 10)])
    # ball centre sits r / cos(a) above the plane: tip = x tan(a) + r / cos(a) - r
    assert zb[0] == pytest.approx(10 * s + 3 / math.cos(math.radians(30)) - 3)


def test_ball_over_a_sphere_matches_the_offset_sphere():
    R, r = 20.0, 3.0
    mesh = sphere(R)
    pts = [(0, 0), (5, 3), (12, 0), (16, 9)]
    z = drop_cutter(mesh, Tool("ball", 2 * r), pts)
    exact = [math.sqrt((R + r) ** 2 - (x * x + y * y)) - r for x, y in pts]
    sag = R * (1 - math.cos(math.pi / 120))         # the mesh is inside the sphere by at most this
    assert np.all(z <= np.array(exact) + 1e-9) and np.all(np.array(exact) - z <= sag)


def test_raster_does_not_gouge_and_g_code_reads_back(tmp_path):
    mesh = np.concatenate([box(), sphere(8.0, 96) + np.array([20.0, 15.0, 10.0])])
    tool = Tool("ball", 6.0)
    settings = RasterSettings(stepover=1.0, step=0.5)
    passes = raster(mesh, tool, settings)
    assert len(passes) == math.ceil((30 + 6) / 1.0) + 1
    assert gouges(mesh, tool, passes) <= 1e-9
    top = max(p[:, 2].max() for p in passes)
    assert top == pytest.approx(18.0, abs=0.01)                     # over the sphere's top
    lowest = min(p[:, 2].min() for p in passes)
    assert lowest == pytest.approx(0.0)                             # beyond the part: down to the floor
    out = write_gcode(passes, str(tmp_path / "finish.nc"), tool, settings, "test")
    text = (tmp_path / "finish.nc").read_text()
    assert "G21" in text and "S12000 M3" in text and text.strip().endswith("%")
    assert len(read_moves(text)) == out["points"] == sum(len(p) for p in passes)
    assert out["safe_z"] == pytest.approx(top + 5.0)
    # deliberately sinking the path by 0.1 mm is caught
    sunk = [p - np.array([0, 0, 0.1]) for p in passes]
    assert gouges(mesh, tool, sunk) == pytest.approx(0.1, abs=1e-6)


def test_raster_settings_are_checked():
    with pytest.raises(ExchangeError):
        Tool("bull", 6.0)
    with pytest.raises(ExchangeError):
        raster(box(), Tool("ball", 2.0), RasterSettings(stepover=3.0))
    with pytest.raises(ExchangeError):
        raster(box(), Tool("ball", 6.0), RasterSettings(direction="Z"))
    passes = raster(box(), Tool("flat", 6.0), RasterSettings(stepover=2.0, step=1.0, direction="Y"))
    assert all(np.allclose(p[:, 0], p[0, 0]) for p in passes)       # passes run along Y
