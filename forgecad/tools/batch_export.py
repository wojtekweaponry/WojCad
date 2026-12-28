# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Command-line batch export.

    python -m forgecad.tools.batch_export SOURCE_FOLDER OUTPUT_FOLDER
        [--format step|iges|stl|3mf|3dm] [--unit mm|inch] [--recursive] [--overwrite]
        [--quality fine|standard|coarse]

Exit code 0 when every document exported and verified, 1 otherwise.
"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecad.tools.batch_export", description=__doc__.splitlines()[0])
    parser.add_argument("source")
    parser.add_argument("output")
    parser.add_argument("--format", default="step", choices=["step", "iges", "stl", "3mf", "3dm"])
    parser.add_argument("--unit", choices=["mm", "inch"], help="default: each document's own unit")
    parser.add_argument("--quality", default="fine", choices=["fine", "standard", "coarse"])
    parser.add_argument("--recursive", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)

    from forgecad.exchange.batch import batch_export, find_documents, summarize
    from forgecad.kernel.occt_kernel import OcctKernel

    sources = find_documents(args.source, args.recursive)
    if not sources:
        print(f"No ForgeCAD documents found in {args.source}.")
        return 1

    def progress(done: int, total: int, name: str) -> bool:
        if name:
            print(f"[{done + 1}/{total}] {name}", flush=True)
        return True

    results = batch_export(sources, args.output, OcctKernel(), args.format, args.unit,
                           args.overwrite, args.quality, progress)
    print(summarize(results))
    return 0 if results and all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
