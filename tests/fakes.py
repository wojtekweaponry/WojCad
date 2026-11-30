"""An analytic stand-in for the geometry kernel, for tests only.

It lets the sketch, feature, document, command and exchange layers be tested
without OCCT installed. It is a test double, not a modeling kernel: it tracks
volume, area and bounding box of extrusions analytically and nothing more.
The real kernel is covered by tests/test_occt_kernel.py.
"""
from __future__ import annotations

import json
import math

from forgecad.core.errors import KernelError
from forgecad.kernel.interface import GeometryKernel
from forgecad.kernel.types import CircleLoop, Shape, ShapeSignature


def _perimeter(loop) -> float:
    if isinstance(loop, CircleLoop):
        return 2 * math.pi * loop.r
    pts = loop.points
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


def _side_faces(loop) -> int:
    return 1 if isinstance(loop, CircleLoop) else len(loop.points)


def _extent(loop):
    if isinstance(loop, CircleLoop):
        return [(loop.cx - loop.r, loop.cy - loop.r), (loop.cx + loop.r, loop.cy + loop.r)]
    return list(loop.points)


class FakeKernel(GeometryKernel):
    name = "fake"

    def __init__(self):
        self.fail_extrude = False      # make the next extrusions fail, to test failure handling
        self.corrupt_export = False    # write a wrong volume, to test export verification
        self.volume_scale = 1.0        # simulate a kernel change, to test reload verification

    def version(self) -> str:
        return "fake 1"

    def extrude(self, plane, regions, start, length) -> Shape:
        if self.fail_extrude:
            raise KernelError("Simulated kernel failure.")
        if not regions or length <= 0:
            raise KernelError("Invalid extrusion input.")
        volume = area = 0.0
        faces = 0
        corners = []
        base = plane.offset(start)
        for region in regions:
            loops = [region.outer, *region.holes]
            volume += region.area * length
            area += 2 * region.area + sum(_perimeter(l) for l in loops) * length
            faces += 2 + sum(_side_faces(l) for l in loops)
            for u, v in _extent(region.outer):
                corners += [base.to_3d(u, v), base.offset(length).to_3d(u, v)]
        bbox = [min(c[i] for c in corners) for i in range(3)] + [max(c[i] for c in corners) for i in range(3)]
        return Shape({"volume": volume * self.volume_scale, "area": area, "bbox": bbox,
                      "solids": len(regions), "faces": faces})

    def wireframe(self, plane, segments, circles):
        if not segments and not circles:
            return None
        return Shape({"volume": 0.0, "area": 0.0, "bbox": [0.0] * 6, "solids": 0, "faces": 0,
                      "edges": len(segments) + len(circles)})

    def compound(self, shapes):
        if len(shapes) == 1:
            return shapes[0]
        natives = [s.native for s in shapes]
        return Shape({
            "volume": sum(n["volume"] for n in natives), "area": sum(n["area"] for n in natives),
            "bbox": [min(n["bbox"][i] for n in natives) for i in range(3)]
                    + [max(n["bbox"][i] for n in natives) for i in range(3, 6)],
            "solids": sum(n["solids"] for n in natives), "faces": sum(n["faces"] for n in natives)})

    def check(self, shape) -> list[str]:
        return ["marked invalid"] if shape.native.get("invalid") else []

    def signature(self, shape) -> ShapeSignature:
        n = shape.native
        return ShapeSignature(n["volume"], n["area"], tuple(n["bbox"]), n["solids"], n["faces"],
                              n.get("edges", 0), 0)

    def serialize(self, shape) -> str:
        return json.dumps(shape.native)

    def deserialize(self, data: str) -> Shape:
        return Shape(json.loads(data))

    def export_step(self, shape, path, unit) -> None:
        native = dict(shape.native)
        if self.corrupt_export:
            native["volume"] *= 0.5
        marker = "CONVERSION_BASED_UNIT('INCH',#1)" if unit == "inch" else "SI_UNIT(.MILLI.,.METRE.)"
        with open(path, "w", encoding="ascii") as fh:
            fh.write(f"ISO-10303-21;\n/* fake */ {marker}\n{json.dumps(native)}\n")

    def import_step(self, path) -> Shape:
        try:
            with open(path, "r", encoding="ascii") as fh:
                return Shape(json.loads(fh.read().splitlines()[2]))
        except (OSError, IndexError, ValueError) as exc:
            raise KernelError(f"Not a readable STEP file: {path}") from exc
