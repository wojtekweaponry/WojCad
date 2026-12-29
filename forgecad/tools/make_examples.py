# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Write a folder of small example files to open and play with: a part, a drawing of it
with a broken-out section, a geared assembly for a motion study, and a pocketed part
with its roughing and rest-roughing G-code.

    python -m forgecad.tools.make_examples [FOLDER]        (default: examples)

Everything is made through the same commands the window uses, on the real kernel, and
each file is written by the code that checks it. Existing files of the same names are
replaced.
"""
from __future__ import annotations

import os
import sys

from forgecad.core.errors import ForgeCadError


def _block(kernel, path: str, w: float, d: float, h: float):
    from forgecad.document.session import Session
    s = Session(kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sid, "x1": 0.0, "y1": 0.0, "x2": w, "y2": d})
    body = s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": h})["feature_id"]
    s.save(path)
    return s, body


def plate(kernel, folder: str) -> list[str]:
    """A 60 x 30 x 10 plate with two M6 holes, and a drawing: front and top views, the
    front view broken out to the first hole's middle."""
    from forgecad.drafting.export import export_pdf
    from forgecad.drafting.model import save_drawing, to_paper
    from forgecad.drafting.session import drawing_for_part
    part = os.path.join(folder, "plate.fcad")
    s, body = _block(kernel, part, 60.0, 30.0, 10.0)
    top = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": 10.0})["feature_id"]
    for cx, cy in ((15.0, 10.0), (40.0, 20.0)):
        s.execute_dict({"command": "sketch_add_circle", "sketch_id": top, "cx": cx, "cy": cy, "radius": 1.0})
    s.execute_dict({"command": "create_hole", "sketch_id": top, "target": body, "size": "M6"})
    s.save(part)
    drawing = os.path.join(folder, "plate.fcdrw")
    ds = drawing_for_part(kernel, part, drawing, orients=("front", "top"), layout="single", size="B", units="mm")
    sheet = ds.drawing.sheets[0]
    front, top_view = sheet.views
    ds.add_breakout(sheet, [to_paper(front, x, y) for x, y in ((8, -2), (22, -2), (22, 12), (8, 12))],
                    depth_at=to_paper(top_view, 15.0, 10.0))
    sheet = ds.drawing.sheets[0]
    ds.callout_holes(sheet)
    save_drawing(ds.drawing, drawing)
    pdf = os.path.join(folder, "plate.pdf")
    export_pdf(ds, pdf)
    return [part, drawing, pdf]


def gears(kernel, folder: str) -> list[str]:
    """Two square wheels pivoting on the corners of a base, geared 40:20, and a car that a
    rack moves along the base: drive the first wheel's turn in a motion study."""
    from forgecad.assembly import Assembly, save_assembly, solve
    names = {"base": (100.0, 40.0, 10.0), "wheel1": (20.0, 20.0, 5.0), "wheel2": (20.0, 20.0, 5.0),
             "car": (10.0, 10.0, 10.0)}
    for name, size in names.items():
        _block(kernel, os.path.join(folder, name + ".fcad"), *size)
    asm = Assembly(path=os.path.join(folder, "gears.fcasm"))
    asm.add("base", "base.fcad", grounded=True)
    for name in ("wheel1", "wheel2", "car"):
        asm.add(name, name + ".fcad")

    def plane(normal, value):
        return {"select": "plane", "normal": normal, "value": value}

    def upright(x, y, h):
        return {"select": "parallel", "axis": "Z", "within": [x - 1e-3, y - 1e-3, -1, x + 1e-3, y + 1e-3, h + 1],
                "entity": "edge", "curve": "line"}
    turns = []
    for wheel, x in (("wheel1", 0.0), ("wheel2", 100.0)):
        asm.mate("mate", wheel, plane("Z", 0.0), "base", plane("Z", 10.0))
        asm.mate("axial", wheel, upright(0, 0, 5), "base", upright(x, 0, 10))
        turns.append(asm.mate("turn", wheel, plane("X", 20.0), "base", plane("X", 100.0), 0.0,
                              face_b2=upright(x, 0, 10)))
    asm.mate("mate", "car", plane("Z", 0.0), "base", plane("Z", 10.0))
    asm.mate("align", "car", plane("Y", 10.0), "base", plane("Y", 40.0))
    slide = asm.mate("align", "car", plane("X", 0.0), "base", plane("X", 0.0), -20.0)
    first, second, car = (asm.mates.index(m) for m in (*turns, slide))
    asm.couple("gear", first, second, teeth=(40, 20))
    asm.couple("rack", first, car, diameter=-20.0)
    problems = solve(asm, kernel)["problems"]
    if problems:
        raise ForgeCadError("The example assembly did not solve: " + " ".join(problems))
    save_assembly(asm, asm.path)
    return [os.path.join(folder, n + ".fcad") for n in names] + [asm.path]


def pocket(kernel, folder: str) -> list[str]:
    """A plate with a pocket and a narrow slot in its floor; roughing G-code for an 8 mm
    cutter (ramping in) and rest roughing for a 3 mm cutter after it."""
    from forgecad.cam.roughing import RoughSettings
    from forgecad.cam.surface import Tool
    part = os.path.join(folder, "pocket.fcad")
    s, body = _block(kernel, part, 40.0, 30.0, 10.0)
    for offset, box, depth in ((10.0, (5.0, 5.0, 35.0, 25.0), 6.0), (4.0, (10.0, 12.5, 30.0, 17.5), 3.0)):
        sk = s.execute_dict({"command": "create_sketch", "plane": "XY", "offset": offset})["feature_id"]
        s.execute_dict({"command": "sketch_add_rectangle", "sketch_id": sk, "x1": box[0], "y1": box[1],
                        "x2": box[2], "y2": box[3]})
        body = s.execute_dict({"command": "create_extrude", "sketch_id": sk, "distance": depth, "operation": "cut",
                               "target": body, "reversed": True})["feature_id"]
    s.save(part)
    big, first = Tool("flat", 8.0), RoughSettings(stepdown=2.0, stepover=4.0, step=0.5, allowance=0.3)
    rough = os.path.join(folder, "pocket_rough_8mm.nc")
    s.export_rough_gcode(rough, big, first)
    rest = os.path.join(folder, "pocket_rest_3mm.nc")
    s.export_rough_gcode(rest, Tool("flat", 3.0), RoughSettings(stepdown=1.0, stepover=1.5, step=0.5, allowance=0.3),
                         after=(big, RoughSettings(stepdown=2.0, stepover=4.0, step=0.5, allowance=0.3)))
    return [part, rough, rest]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 1 or (args and args[0].startswith("-")):
        print(__doc__)
        return 2
    folder = os.path.abspath(args[0] if args else "examples")
    from forgecad.kernel.occt_kernel import OcctKernel
    try:
        os.makedirs(folder, exist_ok=True)
        kernel = OcctKernel()
        for make in (plate, gears, pocket):
            for path in make(kernel, folder):
                print("Wrote " + path)
    except (ForgeCadError, OSError) as exc:
        print(f"Error: {exc}")
        return 1
    print("Open them from ForgeCAD: File > Open (parts), Drawing > Open Drawing, Assembly > Open Assembly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
