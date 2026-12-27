# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Headless end-to-end check of Milestone 1 against the real OCCT kernel.

    python scripts/verify_milestone1.py [output-folder]

Performs steps 3-11 of the milestone without the GUI and prints PASS/FAIL for
each. Steps 1, 2 and 7 (launch, viewport, display) need a screen: see README.
Exit code 0 means every step passed.
"""
from __future__ import annotations

import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

results: list[bool] = []


def step(label: str, passed: bool, detail: str = "") -> None:
    results.append(bool(passed))
    print(f"[{'PASS' if passed else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))


def main() -> int:
    try:
        from forgecad.kernel.occt_kernel import OcctKernel
    except ImportError as exc:
        print(f"OCCT bindings are not installed ({exc}). Run: pip install -r requirements.txt")
        return 2
    from forgecad.document.session import Session
    from forgecad.features.base import FeatureStatus
    from forgecad.kernel.types import compare_signatures

    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="forgecad-m1-")
    os.makedirs(out, exist_ok=True)
    kernel = OcctKernel()
    print(f"Kernel: {kernel.version()}   Output folder: {out}\n")
    expected = (40 * 30 - math.pi * 5**2) * 10

    s = Session(kernel)
    step("3. New document", s.document.features == [])
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    step("4. Sketch on the XY plane", s.document.find(sid).status is FeatureStatus.OK)
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0, "y1": 0, "x2": 40, "y2": 30})
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": sid, "cx": 20, "cy": 15, "radius": 5})
    sk = s.document.find(sid).sketch
    step("5. Rectangle 40 x 30 and circle R5", len(sk.lines) == 4 and len(sk.circles) == 1)
    eid = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 10})["feature_id"]
    body = s.document.find(eid)
    ok = body.status is FeatureStatus.OK and kernel.check(body.result) == []
    volume = body.signature.volume if body.signature else float("nan")
    step("6. Extrude 10 mm into a valid solid", ok and abs(volume - expected) < 1e-6 * expected,
         f"volume {volume:.6f} mm^3, expected {expected:.6f}; {body.message}")

    doc_path = os.path.join(out, "milestone1.fcad")
    s.save(doc_path)
    step("8. Save native document", os.path.getsize(doc_path) > 0, doc_path)
    reopened = Session.open(doc_path, kernel)
    same = compare_signatures(body.signature, reopened.document.find(eid).signature, strict_topology=True)
    step("9. Reopen and rebuild from history",
         reopened.report.ok and not reopened.load_warnings and same == ([], []),
         "; ".join(reopened.load_warnings + same[0]))

    step_path = os.path.join(out, "milestone1.step")
    report = reopened.export_step(step_path)
    step("10. Export STEP (reopened and compared)", report.ok, report.summary())
    fresh = Session(kernel)
    iid = fresh.execute_dict({"command": "import_step", "path": step_path})["feature_id"]
    imported = fresh.document.find(iid)
    problems, notes = compare_signatures(body.signature, imported.signature)
    step("11. Import STEP and verify geometry",
         imported.status is FeatureStatus.OK and not problems,
         "; ".join(problems) or f"volume {imported.signature.volume:.6f} mm^3. " + " ".join(notes))

    print(f"\n{sum(results)}/{len(results)} steps passed.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
