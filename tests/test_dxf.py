# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""DXF export/import (ezdxf). Section and face export on OCCT are in test_occt_kernel.py."""
import math

import pytest

ezdxf = pytest.importorskip("ezdxf", reason="ezdxf is not installed")

from forgecad.core.errors import CommandError, ExchangeError  # noqa: E402
from forgecad.document.session import Session  # noqa: E402
from forgecad.exchange.dxf import read_dxf, sketch_entities, write_dxf  # noqa: E402
from forgecad.sketch.profiles import extract_regions  # noqa: E402
from forgecad.sketch.sketch import Sketch  # noqa: E402


def plate_sketch():
    sk = Sketch()
    sk.add_rectangle(0, 0, 40, 30)
    sk.add_circle(20, 15, 5)
    sk.add_slot(5, 5, 15, 5, 4)
    return sk


def test_sketch_roundtrip_is_verified(tmp_path):
    sk = plate_sketch()
    report = write_dxf(sketch_entities(sk), str(tmp_path / "plate.dxf"))
    assert report["entities"] == 4 + 1 + 4
    assert "verified" in report["summary"]
    back = read_dxf(str(tmp_path / "plate.dxf"))
    assert back["unit_scale"] == 1.0 and not back["skipped"]
    imported = Sketch()
    from forgecad.exchange.dxf import add_entities_to_sketch
    add_entities_to_sketch(imported, back["entities"])
    a = sorted(r.area for r in extract_regions(sk))
    b = sorted(r.area for r in extract_regions(imported))
    assert b == pytest.approx(a, rel=1e-9)


def test_construction_geometry_is_left_out(tmp_path):
    sk = Sketch()
    sk.add_rectangle(0, 0, 10, 10)
    line = sk.add_line(-5, 5, 15, 5)
    sk.set_construction([line])
    assert len(sketch_entities(sk)) == 4
    assert len(sketch_entities(sk, include_construction=True)) == 5


def test_inch_drawing_and_polyline_bulges(tmp_path):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 1                       # inches
    msp = doc.modelspace()
    # A 2 x 1 inch slot drawn as one closed polyline with two half-circle bulges.
    msp.add_lwpolyline([(0, 0, 0, 0, 0), (2, 0, 0, 0, 1), (2, 1, 0, 0, 0), (0, 1, 0, 0, 1)],
                       format="xyseb", close=True)
    msp.add_text("ignored")
    path = str(tmp_path / "inch.dxf")
    doc.saveas(path)
    data = read_dxf(path)
    assert data["unit_scale"] == 25.4 and data["skipped"] == {"TEXT": 1}
    kinds = sorted(e[0] for e in data["entities"])
    assert kinds == ["arc", "arc", "line", "line"]
    sk = Sketch()
    from forgecad.exchange.dxf import add_entities_to_sketch
    add_entities_to_sketch(sk, data["entities"])
    (region,) = extract_regions(sk)
    r = 12.7
    assert region.area == pytest.approx(50.8 * 25.4 + math.pi * r * r, rel=1e-9)


def test_errors(tmp_path):
    with pytest.raises(ExchangeError):
        write_dxf([], str(tmp_path / "x.dxf"))
    bad = tmp_path / "bad.dxf"
    bad.write_text("not a dxf")
    with pytest.raises(ExchangeError):
        read_dxf(str(bad))


def test_import_command_and_section_export(fake_kernel, tmp_path):
    path = str(tmp_path / "plate.dxf")
    write_dxf(sketch_entities(plate_sketch()), path)
    s = Session(fake_kernel)
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    result = s.execute_dict({"command": "sketch_import_dxf", "sketch_id": sid, "path": path})
    assert len(result["entity_ids"]) == 9
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 6})["feature_id"]
    assert s.document.find(eid).status.name == "OK"
    s.undo()
    s.undo()
    assert s.document.find(sid).sketch.is_empty()
    with pytest.raises(CommandError):
        s.execute_dict({"command": "sketch_import_dxf", "sketch_id": sid, "path": str(tmp_path / "missing.dxf")})
    s.redo()
    s.redo()
    out = s.export_section_dxf(str(tmp_path / "section.dxf"), "XY", 3.0)
    assert out["entities"] == 4
    with pytest.raises(ExchangeError):
        s.export_section_dxf(str(tmp_path / "miss.dxf"), "XY", 50.0)
    assert s.export_sketch_dxf(sid, str(tmp_path / "sk.dxf"))["entities"] == 9
