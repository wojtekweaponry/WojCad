# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Parametric variables and expressions."""
import pytest

from forgecad.core.errors import CommandError
from forgecad.core.expressions import ExpressionError, evaluate, evaluate_all, names_used, validate_name
from forgecad.document.persistence import load_document, save_document
from forgecad.document.session import Session


def test_expressions():
    v = {"w": 40.0, "h": 30.0}
    assert evaluate("w/2 + 3", v) == 23.0
    assert evaluate("sqrt(w**2 + h**2)", v) == 50.0
    assert evaluate("2in", {}) == pytest.approx(50.8)
    assert evaluate("1.5cm + 1e1mm", {}) == pytest.approx(25.0)
    assert evaluate("sin(30) * 2", {}) == pytest.approx(1.0)
    assert evaluate("-w % 7", v) == pytest.approx(2.0)
    assert names_used("max(w, h) * pi") == {"w", "h"}


@pytest.mark.parametrize("bad", ["", "__import__('os')", "w.real", "[1][0]", "open('x')", "'a'",
                                 "lambda: 1", "1/0", "2**1000", "unknown + 1", "True", "1 if 1 else 2"])
def test_rejected_expressions(bad):
    with pytest.raises(ExpressionError):
        evaluate(bad, {"w": 1.0})


def test_variable_table_order_and_cycles():
    assert evaluate_all({"b": "a*2", "a": "5"}) == {"a": 5.0, "b": 10.0}
    with pytest.raises(ExpressionError, match="loop"):
        evaluate_all({"a": "b+1", "b": "a+1"})
    with pytest.raises(ExpressionError):
        validate_name("sqrt")
    with pytest.raises(ExpressionError):
        validate_name("2x")


def build(fake_kernel):
    s = Session(fake_kernel)
    s.execute_dict({"command": "set_variable", "variable": "width", "expression": "40"})
    s.execute_dict({"command": "set_variable", "variable": "thick", "expression": "width / 8"})
    sid = s.execute_dict({"command": "create_sketch"})["feature_id"]
    lines = s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid,
                            "x1": 0, "y1": 0, "x2": 20, "y2": 30})["entity_ids"]
    cid = s.execute_dict({"command": "sketch_add_constraint", "sketch_id": sid, "type": "length",
                          "refs": [lines[0]], "value": 20})["constraint_id"]
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 1})["feature_id"]
    s.execute_dict({"command": "bind_parameter", "feature_id": sid, "param": f"constraint:{cid}",
                    "expression": "width"})
    s.execute_dict({"command": "bind_parameter", "feature_id": eid, "param": "distance", "expression": "thick"})
    return s, sid, eid


def vol(s, eid):
    return s.document.find(eid).result.native["volume"]


def test_variables_drive_sketch_and_feature(fake_kernel, tmp_path):
    s, sid, eid = build(fake_kernel)
    assert vol(s, eid) == pytest.approx(40 * 30 * 5)
    s.execute_dict({"command": "set_variable", "variable": "width", "expression": "60"})
    assert vol(s, eid) == pytest.approx(60 * 30 * 7.5)
    s.undo()
    assert vol(s, eid) == pytest.approx(40 * 30 * 5)
    path = str(tmp_path / "v.fcad")
    save_document(s.document, path)
    doc, _ = load_document(path)
    assert doc.variables == {"width": "40", "thick": "width / 8"}
    assert doc.bindings[eid] == {"distance": "thick"}


def test_variable_errors(fake_kernel):
    s, sid, eid = build(fake_kernel)
    with pytest.raises(CommandError, match="loop"):
        s.execute_dict({"command": "set_variable", "variable": "width", "expression": "thick * 8"})
    with pytest.raises(CommandError, match="still used"):
        s.execute_dict({"command": "delete_variable", "variable": "thick"})
    with pytest.raises(CommandError):
        s.execute_dict({"command": "bind_parameter", "feature_id": eid, "param": "bogus", "expression": "1"})
    with pytest.raises(CommandError):
        s.execute_dict({"command": "bind_parameter", "feature_id": eid, "param": "distance", "expression": "nope"})
    # A value the feature rejects fails that feature (keeping its last good shape), not the session.
    s.execute_dict({"command": "set_variable", "variable": "width", "expression": "-8"})
    assert s.document.find(eid).status.name in ("FAILED", "BLOCKED")
    s.undo()
    assert s.document.find(eid).status.name == "OK"
    s.execute_dict({"command": "bind_parameter", "feature_id": eid, "param": "distance", "expression": ""})
    assert eid not in s.document.bindings
