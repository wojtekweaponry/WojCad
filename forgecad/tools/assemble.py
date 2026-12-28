# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Solve an assembly (.fcasm), report placement and interference, optionally write STEP.

    python -m forgecad.tools.assemble jig.fcasm [out.step]
"""
from __future__ import annotations

import sys

from forgecad.core.errors import ForgeCadError


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or len(args) > 2:
        print(__doc__.strip())
        return 2
    from forgecad.assembly.model import export_step, interference, load_assembly, solve
    from forgecad.kernel.occt_kernel import OcctKernel
    kernel = OcctKernel()
    try:
        asm = load_assembly(args[0])
        result = solve(asm, kernel)
        for line in result["report"]:
            print(line)
        for line in result["problems"]:
            print("PROBLEM:", line)
        clashes = interference(kernel, result["placed"], tol=1e-3)
        for a, b, v in clashes:
            print(f"INTERFERENCE: {a} and {b} share {v:.3f} mm^3")
        if not clashes:
            print("No interference.")
        if len(args) == 2:
            report = export_step(asm, kernel, args[1])
            print(report.text() if hasattr(report, "text") else report.facts)
            if not report.ok:
                return 1
        return 1 if result["problems"] else 0
    except ForgeCadError as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
