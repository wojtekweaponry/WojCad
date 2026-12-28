# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Make a drawing of a part from the command line: its views, one per sheet (or all
on one), with every hole called out, as a PDF (and optionally DXF and a .fcdrw
drawing file to keep editing in the window).

    python -m forgecad.tools.make_drawing PART OUT.pdf [--views front,top,right,iso]
        [--layout separate|single] [--size D] [--units inch|mm] [--no-holes] [--dxf] [--keep]
"""
from __future__ import annotations

import argparse
import os
import sys

from forgecad.core.errors import ForgeCadError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecad.tools.make_drawing", description=__doc__.splitlines()[0])
    parser.add_argument("part")
    parser.add_argument("pdf")
    parser.add_argument("--views", default="front,top,right,iso")
    parser.add_argument("--layout", default="separate", choices=["separate", "single"])
    parser.add_argument("--size", default="D")
    parser.add_argument("--units", default="inch", choices=["inch", "mm"])
    parser.add_argument("--no-holes", action="store_true", help="do not call out the holes")
    parser.add_argument("--dxf", action="store_true", help="also write one DXF per sheet")
    parser.add_argument("--keep", action="store_true", help="also save the .fcdrw drawing next to the PDF")
    parser.add_argument("--material", default="", help="for the weight in the title block, e.g. 'Aluminium 6061'")
    args = parser.parse_args(argv)
    from forgecad.drafting.export import export_dxf, export_pdf
    from forgecad.drafting.model import save_drawing
    from forgecad.drafting.session import drawing_for_part
    from forgecad.kernel.occt_kernel import OcctKernel
    try:
        drawing_path = os.path.splitext(args.pdf)[0] + ".fcdrw"
        ds = drawing_for_part(OcctKernel(), args.part, drawing_path, args.units,
                              [v.strip() for v in args.views.split(",") if v.strip()], args.layout, args.size)
        if args.material:
            from forgecad.core.materials import MATERIALS
            if args.material not in MATERIALS:
                print("Unknown material. Choose from: " + ", ".join(MATERIALS))
                return 2
            ds.material = args.material
            ds.drawing.title.material = args.material
        if not args.no_holes:
            n = sum(len(ds.callout_holes(sheet)) for sheet in ds.drawing.sheets)
            print(f"Called out {n} hole size(s).")
        print(export_pdf(ds, args.pdf)["summary"])
        if args.dxf:
            print(export_dxf(ds, os.path.splitext(args.pdf)[0] + ".dxf")["summary"])
        if args.keep:
            save_drawing(ds.drawing, drawing_path)
            print(f"Saved {drawing_path}")
        return 0
    except ForgeCadError as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
