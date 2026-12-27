# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Shell, loft, materials (analytic kernel); exact values on OCCT in test_occt_kernel.py."""
import pytest

from forgecad.core.errors import CommandError
from forgecad.core.materials import MATERIALS, mass_grams
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus


def run(s, **kw):
    return s.execute_dict(kw)


def box(s):
    sid = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=sid, x1=0, y1=0, x2=40, y2=30)
    return run(s, command="create_extrude", sketch_id=sid, distance=10)["feature_id"]


def test_shell(fake_kernel):
    s = Session(fake_kernel)
    base = box(s)
    sh = run(s, command="create_shell", target=base, thickness=2,
             faces={"select": "plane", "normal": "Z", "value": 10})["feature_id"]
    assert s.document.find(sh).signature.volume == pytest.approx(12000 - 36 * 26 * 8)
    run(s, command="set_feature_params", feature_id=sh, params={"thickness": 50})
    assert s.document.find(sh).status is FeatureStatus.FAILED
    with pytest.raises(CommandError):
        run(s, command="create_shell", target="f99", thickness=1)


def test_loft_square_to_square(fake_kernel):
    s = Session(fake_kernel)
    a = run(s, command="create_sketch")["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=a, x1=-10, y1=-10, x2=10, y2=10)
    b = run(s, command="create_sketch", offset=10)["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=b, x1=-5, y1=-5, x2=5, y2=5)
    lid = run(s, command="create_loft", sketches=[a, b], ruled=True)["feature_id"]
    assert s.document.find(lid).signature.volume == pytest.approx(10 / 3 * (400 + 100 + 200))
    c = run(s, command="create_sketch", offset=20)["feature_id"]
    run(s, command="sketch_add_rectangle", sketch_id=c, x1=-5, y1=-5, x2=5, y2=5)
    run(s, command="sketch_add_circle", sketch_id=c, cx=0, cy=0, radius=1)
    bad = run(s, command="create_loft", sketches=[b, c])["feature_id"]
    assert s.document.find(bad).status is FeatureStatus.FAILED and "without holes" in s.document.find(bad).message
    for args in ({"sketches": [a]}, {"sketches": [a, "f99"]}, {"sketches": [a, b], "operation": "cut"}):
        with pytest.raises(CommandError):
            run(s, command="create_loft", **args)


def test_materials_and_mass(fake_kernel):
    assert mass_grams(1000.0, "Aluminium 6061") == pytest.approx(2.70)
    assert mass_grams(1000.0, "Unknown alloy") == pytest.approx(2.70)
    assert all(0.5 < d < 25 for d in MATERIALS.values())
    s = Session(fake_kernel)
    run(s, command="set_material", material="Stainless steel 304")
    assert s.document.properties["material"] == "Stainless steel 304"
    s.undo()
    assert "material" not in s.document.properties
    with pytest.raises(CommandError):
        run(s, command="set_material", material="Unobtainium")


def test_draft_side_walls(fake_kernel):
    import math
    s = Session(fake_kernel)
    base = box(s)
    walls = {"any": [{"select": "plane", "normal": "X"}, {"select": "plane", "normal": "Y"}]}
    did = run(s, command="create_draft", target=base, faces=walls, angle=5, pull="Z", neutral=0)["feature_id"]
    d = 10 * math.tan(math.radians(5))
    assert s.document.find(did).signature.volume == pytest.approx(
        10 / 6 * (1200 + (40 - 2 * d) * (30 - 2 * d) + 4 * (40 - d) * (30 - d)))
    for bad in ({"angle": 0}, {"angle": 60}, {"pull": "W"}):
        with pytest.raises(CommandError):
            run(s, command="create_draft", **{"target": did, "faces": walls, "angle": 5, "pull": "Z", **bad})


def test_step_export_keeps_body_names(fake_kernel, tmp_path):
    s = Session(fake_kernel)
    box(s)
    other = run(s, command="create_sketch", offset=50)["feature_id"]
    run(s, command="sketch_add_circle", sketch_id=other, cx=0, cy=0, radius=5)
    run(s, command="create_extrude", sketch_id=other, distance=5)
    report = s.export(str(tmp_path / "two.step"))
    assert report.ok and "body names kept" in report.summary()
    text = (tmp_path / "two.step").read_text()
    assert "'Extrude1'" in text and "'Extrude2'" in text
