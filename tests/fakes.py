# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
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
from forgecad.kernel.types import CircleLoop, PathLoop, Shape, ShapeDiagnosis, ShapeSignature


def _perimeter(loop) -> float:
    if isinstance(loop, CircleLoop):
        return 2 * math.pi * loop.r
    if isinstance(loop, PathLoop):
        return sum(abs(s.sweep) * s.radius if s.is_arc else math.dist(s.start, s.end)
                   for s in loop.segments)
    pts = loop.points
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


def _side_faces(loop) -> int:
    if isinstance(loop, PathLoop):
        return len(loop.segments)
    return 1 if isinstance(loop, CircleLoop) else len(loop.points)


def _extent(loop):
    if isinstance(loop, CircleLoop):
        return [(loop.cx - loop.r, loop.cy - loop.r), (loop.cx + loop.r, loop.cy + loop.r)]
    if isinstance(loop, PathLoop):
        return [s.point_at(t / 64) for s in loop.segments for t in range(65)]
    return list(loop.points)


class FakeKernel(GeometryKernel):
    name = "fake"

    def __init__(self):
        self.fail_extrude = False      # make the next extrusions fail, to test failure handling
        self.corrupt_export = False    # write a wrong volume, to test export verification
        self.volume_scale = 1.0        # simulate a kernel change, to test reload verification
        self.heal_calls = 0
        self.extrude_calls = 0
        self.iges_as_surfaces = False  # IGES reads back without solids, as many readers do
        self.stl_scale = 1.0           # distort the STL, to test mesh verification
        self.stl_drop_triangle = False  # leave a hole in the STL, to test watertightness checks

    def version(self) -> str:
        return "fake 1"

    def extrude(self, plane, regions, start, length) -> Shape:
        self.extrude_calls += 1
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

    def revolve(self, plane, regions, axis_point, axis_dir, angle_deg) -> Shape:
        """Exact volume by Pappus; bounding box by rotating sampled boundary points."""
        from forgecad.kernel.interface import check_revolve_input, revolve_volume
        check_revolve_input(regions, axis_point, axis_dir, angle_deg)
        n = math.hypot(*axis_dir)
        d2 = (axis_dir[0] / n, axis_dir[1] / n)
        o = plane.to_3d(*axis_point)
        q = plane.to_3d(axis_point[0] + d2[0], axis_point[1] + d2[1])
        k = [q[i] - o[i] for i in range(3)]
        pts = []
        steps = max(4, int(angle_deg))
        for region in regions:
            for u, v in region.boundary_points():
                p = [a - b for a, b in zip(plane.to_3d(u, v), o)]
                for i in range(steps + 1):
                    t = math.radians(angle_deg) * i / steps
                    c, s_ = math.cos(t), math.sin(t)
                    kxp = [k[1] * p[2] - k[2] * p[1], k[2] * p[0] - k[0] * p[2], k[0] * p[1] - k[1] * p[0]]
                    kdp = sum(a * b for a, b in zip(k, p))
                    r = [p[j] * c + kxp[j] * s_ + k[j] * kdp * (1 - c) + o[j] for j in range(3)]
                    pts.append(r)
        bbox = [min(p[i] for p in pts) for i in range(3)] + [max(p[i] for p in pts) for i in range(3)]
        volume = revolve_volume(regions, axis_point, d2, math.radians(angle_deg))
        return Shape({"volume": volume, "area": 0.0, "bbox": bbox, "solids": len(regions),
                      "faces": 3 * len(regions)})

    def boolean(self, operation, target, tools) -> Shape:
        """Analytic stand-in: union assumes disjoint bodies, subtract and intersect
        assume the tools lie inside the target. Tests are built to match."""
        if operation not in ("union", "subtract", "intersect"):
            raise KernelError(f"Unknown Boolean operation '{operation}'.")
        a = target.native
        vols = [t.native["volume"] for t in tools]
        if operation == "union":
            merged = self.compound([target, *tools]).native
            return Shape({**merged, "solids": 1})
        def inside(tool):
            """Tool volume inside the target, assuming a uniform cross-section along its
            longest overhang (exact for prisms and cylinders cutting straight through)."""
            t = tool.native
            tb, ab = t["bbox"], a["bbox"]
            ov = [max(0.0, min(tb[i + 3], ab[i + 3]) - max(tb[i], ab[i])) for i in range(3)]
            tv = [tb[i + 3] - tb[i] for i in range(3)]
            frac = 1.0
            for o, length in zip(ov, tv):
                frac *= (o / length) if length > 0 else 1.0
            return t["volume"] * frac
        vols = [inside(t) for t in tools]
        if operation == "subtract":
            v = a["volume"] - sum(vols)
            if v <= 1e-9:
                raise KernelError("The subtract leaves no material.")
            return Shape({**a, "volume": v, "faces": a["faces"] + sum(t.native["faces"] for t in tools)})
        smallest = min([target, *tools], key=lambda t: t.native["volume"]).native
        return Shape(dict(smallest))

    def fillet(self, shape, edges, radius, chamfer=False, size2=0.0, mode=""):
        """Stand-in: removes a nominal volume per selected 'edge'; real numbers come from OCCT tests."""
        from forgecad.kernel.interface import check_edge_selector, check_round_mode
        check_edge_selector(edges)
        check_round_mode(chamfer, mode, radius, size2)
        n = dict(shape.native)
        x0, y0, z0, x1, y1, z1 = n["bbox"]
        if 2 * radius >= min(x1 - x0, y1 - y0, z1 - z0):
            raise KernelError("Fillet too large for the geometry.")
        count = 4
        n["volume"] -= count * radius * radius * 0.1
        n["faces"] += count
        return Shape(n), count

    def push_pull(self, shape, faces, distance):
        """Stand-in: supports only the top or bottom face of a box ({"plane", "Z", value})."""
        from forgecad.kernel.interface import check_face_selector
        check_face_selector(faces)
        n = dict(shape.native)
        x0, y0, z0, x1, y1, z1 = n["bbox"]
        if faces["select"] != "plane" or faces.get("normal") != "Z" or faces.get("value") not in (z0, z1):
            raise KernelError("No faces match the face selection.")
        if not distance:
            raise KernelError("The push/pull distance must be a non-zero number.")
        top = faces["value"] == z1
        n["bbox"] = [x0, y0, z0 - (0 if top else distance), x1, y1, z1 + (distance if top else 0)]
        n["volume"] += (x1 - x0) * (y1 - y0) * distance
        if n["volume"] <= 0:
            raise KernelError("The subtract leaves no material.")
        return Shape(n), 1

    def push_pull_up_to(self, shape, faces, target):
        """Stand-in: top/bottom face of a box ({"plane", "Z", value}) to a Z plane target."""
        from forgecad.kernel.interface import check_face_selector
        check_face_selector(target)
        if target.get("select") != "plane" or target.get("normal") != "Z":
            raise KernelError("The test kernel only reaches flat targets facing Z.")
        z0, z1 = shape.native["bbox"][2], shape.native["bbox"][5]
        top = faces.get("value") == z1
        distance = (target["value"] - z1) if top else (z0 - target["value"])
        if abs(distance) < 1e-9:
            raise KernelError("The target face cuts through the face being moved, or lies in its plane.")
        return self.push_pull(shape, faces, distance)

    def measure_report(self, items, body=None):
        if not items:
            raise KernelError("Select something to measure.")
        out = [{"kind": "face", "title": "Flat face", "rows": [{"label": "Area", "value": 100.0, "unit": "mm²"}]}
               for _ in items]
        summary = [{"label": "Distance", "value": 10.0, "unit": "mm"}] if len(items) == 2 else []
        return {"items": out, "summary": summary}

    def body_report(self, shape, density=None):
        rows = [{"label": "Volume", "value": shape.native["volume"], "unit": "mm³"}]
        if density is not None:
            rows.append({"label": "Mass", "value": shape.native["volume"] * density * 1e-6, "unit": "g"})
        return {"kind": "body", "title": "Body", "rows": rows}

    def helical_sweep(self, plane, regions, axis_point, axis_dir, pitch, turns, left=False, taper=0.0):
        """Stand-in: a box of the coil's volume (area x 2 pi x 10 x turns), 20 wide."""
        if not regions:
            raise KernelError("Nothing to sweep: the profile has no closed regions.")
        volume = sum(r.area for r in regions) * 2 * math.pi * 10 * turns
        h = pitch * turns
        return Shape({"volume": volume, "bbox": [-10, -10, 0, 10, 10, h], "area": 0.0, "solids": 1, "faces": 6})

    def thread_hole(self, shape, face, pitch, depth=0.0, length=0.0, left=False):
        if face.get("select") != "cylinder":
            raise KernelError("Pick the round wall of a hole.")
        native = dict(shape.native)
        native["volume"] = shape.native["volume"] - pitch * 10
        return Shape(native)

    def related_faces(self, shape, face):
        """Stand-in: a box face facing X has one parallel face (the opposite end)."""
        if face.get("select") != "plane" or face.get("normal") != "X":
            return []
        return [{"id": "parallel", "label": "Parallel", "count": 1, "faces": {"select": "plane", "normal": "X"}}]

    def symmetric_faces(self, shape, face):
        if face.get("select") != "plane" or face.get("normal") != "X":
            raise KernelError("Symmetric push/pull works on flat faces only")
        return {"select": "plane", "normal": "X"}

    def edit_cut(self, shape, face, changes):
        """Stand-in: a 20 x 10 through cut in the box; grow/length/width change its area."""
        if face.get("select") != "plane":
            raise KernelError("Pick a wall of the cut.")
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        length = 20 + 2 * changes.get("grow_length", 0.0) + 2 * changes.get("grow", 0.0)
        width = 10 + 2 * changes.get("grow_width", 0.0) + 2 * changes.get("grow", 0.0)
        depth = changes.get("depth") or (z1 - z0)
        native = dict(shape.native)
        native["volume"] = shape.native["volume"] + 200 * (z1 - z0) - length * width * depth
        return Shape(native)

    def resize_round(self, shape, face, size, chamfer=False, second=0.0, end_size=0.0):
        """Stand-in: a fillet rule on a box edge of length = box height; volume follows the
        (1 - pi/4) r^2 L (fillet) or a*b/2 L (chamfer) corner removed."""
        if face.get("select") not in ("cylinder", "plane"):
            raise KernelError("Pick a fillet or chamfer face.")
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        length = z1 - z0
        removed = (0.5 * size * (second or size) if chamfer else (1 - math.pi / 4) * size * size) * length
        native = dict(shape.native)
        native["volume"] = (x1 - x0) * (y1 - y0) * length - removed
        return Shape(native)

    def offset_contour(self, entities, distance, join="round"):
        """Stand-in: axis-aligned rectangles of four lines grow or shrink with sharp corners."""
        pts = [e[1] for e in entities if e[0] == "line"]
        if len(pts) != 4 or len(entities) != 4:
            raise KernelError("The test kernel only offsets rectangles.")
        x0, y0 = min(p[0] for p in pts) - distance, min(p[1] for p in pts) - distance
        x1, y1 = max(p[0] for p in pts) + distance, max(p[1] for p in pts) + distance
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            return []
        c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return [("line", c[i], c[(i + 1) % 4]) for i in range(4)]

    def stretch(self, shape, faces, move, band=0.0, continuity="G1"):
        """Stand-in: the box end face picked by an X plane rule moves by dx (the box gets longer)."""
        if faces.get("select") != "plane" or faces.get("normal") != "X":
            raise KernelError("The test kernel only stretches box ends facing X.")
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        dx = float(move.get("dx", 0.0))
        if faces.get("value") == x1:
            x1 += dx
        else:
            x0 += dx
        if x1 - x0 <= 0:
            raise KernelError("The stretch folds the part through itself.")
        native = dict(shape.native)
        native["bbox"] = [x0, y0, z0, x1, y1, z1]
        native["volume"] = (x1 - x0) * (y1 - y0) * (z1 - z0)
        return Shape(native)

    def edit_hole(self, shape, face, changes):
        """Stand-in: the box loses (or gains) the difference between a Ø10 through hole and the new one."""
        from forgecad.kernel.interface import check_hole_changes
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        kw = check_hole_changes(10.0, z1 - z0, True, z1 - z0, changes)
        old = math.pi * 25 * (z1 - z0)
        new = math.pi * (kw["diameter"] / 2) ** 2 * kw["depth"]
        native = dict(shape.native)
        native["volume"] = shape.native["volume"] + old - new
        return Shape(native)

    def flat_pattern(self, shape, face, k_factor):
        """Stand-in: a box seen from its top is a flat plate, no bends."""
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return {"outline": [("line", c[i], c[(i + 1) % 4]) for i in range(4)], "bends": [],
                "thickness": z1 - z0, "k_factor": k_factor, "area": (x1 - x0) * (y1 - y0), "faces": 1}

    def find_feature(self, shape, face):
        """Stand-in: any cylinder rule is a plain through hole of diameter 10."""
        if face.get("select") != "cylinder":
            raise KernelError("That face is not part of a hole or round boss ForgeCAD can recognise.")
        return {"kind": "hole", "count": 1, "faces": {"select": "cylinder"},
                "info": {"kind": "plain", "diameter": 10.0, "depth": shape.native["bbox"][5] - shape.native["bbox"][2],
                         "through": True, "bottom": "through", "tip_angle": 0.0, "stages": [], "end_stages": [],
                         "entry": (0.0, 0.0, 0.0), "direction": (0.0, 0.0, -1.0)}}

    def remove_faces(self, shape, faces):
        """Stand-in: "removes" faces by restoring a recorded pre-hole volume if present."""
        from forgecad.kernel.interface import check_face_selector
        check_face_selector(faces)
        n = dict(shape.native)
        if faces["select"] != "cylinder" or n["faces"] <= 6:
            raise KernelError("No faces match the face selection.")
        x0, y0, z0, x1, y1, z1 = n["bbox"]
        n["volume"] = (x1 - x0) * (y1 - y0) * (z1 - z0)
        n["faces"] = 6
        return Shape(n), 1

    def shell(self, shape, faces, thickness):
        """Stand-in: box shelled with its top face open."""
        from forgecad.kernel.interface import check_face_selector
        check_face_selector(faces)
        n = dict(shape.native)
        x0, y0, z0, x1, y1, z1 = n["bbox"]
        if 2 * thickness >= min(x1 - x0, y1 - y0) or thickness >= z1 - z0:
            raise KernelError("Shell too thick for the geometry.")
        n["volume"] -= (x1 - x0 - 2 * thickness) * (y1 - y0 - 2 * thickness) * (z1 - z0 - thickness)
        return Shape(n), 1

    def loft(self, sections, ruled):
        """Stand-in: prismatoid volume between the first and last profile."""
        if len(sections) < 2:
            raise KernelError("A loft needs at least two profiles.")
        (p1, l1), (p2, l2) = sections[0], sections[-1]
        h = abs(sum((b - a) * n for a, b, n in zip(p1.origin, p2.origin, p1.normal)))
        if h < 1e-9:
            raise KernelError("Loft profiles lie in the same plane.")
        a1, a2 = l1.area, l2.area
        corners = []
        for plane, loop in (sections[0], sections[-1]):
            corners += [plane.to_3d(u, v) for u, v in _extent(loop)]
        bbox = [min(c[i] for c in corners) for i in range(3)] + [max(c[i] for c in corners) for i in range(3)]
        return Shape({"volume": h / 3 * (a1 + a2 + math.sqrt(a1 * a2)), "area": 0.0, "bbox": bbox,
                      "solids": 1, "faces": 6})

    def draft(self, shape, faces, angle_deg, pull, neutral):
        """Stand-in: all four side walls of a box drafted, neutral plane at the bottom."""
        from forgecad.kernel.interface import check_face_selector
        check_face_selector(faces)
        if not 0 < abs(angle_deg) < 45:
            raise KernelError("The draft angle must be between 0 and 45 degrees.")
        n = dict(shape.native)
        x0, y0, z0, x1, y1, z1 = n["bbox"]
        h, d = z1 - z0, (z1 - z0) * math.tan(math.radians(angle_deg))
        a, b = x1 - x0, y1 - y0
        top = (a - 2 * d) * (b - 2 * d)
        mid = (a - d) * (b - d)
        n["volume"] = h / 6 * (a * b + top + 4 * mid)
        return Shape(n), 4

    def export_step_named(self, parts, path, unit, colours=None):
        merged = self.compound([s for _n, s in parts])
        self.export_step(merged, path, unit)
        colours = list(colours) if colours else [None] * len(parts)
        with open(path, "a", encoding="ascii") as fh:
            for (name, _s), colour in zip(parts, colours):
                fh.write(f"#1=PRODUCT('{name}','{name}','',(#2));\n")
                if colour is not None:
                    fh.write("/* COLOUR {} {} {} {} */\n".format(name, *colour))

    def step_appearance(self, path):
        out = []
        with open(path, encoding="ascii") as fh:
            for line in fh:
                if line.startswith("/* COLOUR "):
                    _c, _t, name, r, g, b, _e = line.split()
                    out.append((name, (float(r), float(g), float(b))))
        return out

    def sweep(self, profile_plane, region, path_plane, path):
        length = sum(abs(sg.sweep) * sg.radius if sg.is_arc else math.dist(sg.start, sg.end) for sg in path)
        pts = [path_plane.to_3d(*sg.point_at(t / 8)) for sg in path for t in range(9)]
        bbox = [min(p[i] for p in pts) for i in range(3)] + [max(p[i] for p in pts) for i in range(3)]
        return Shape({"volume": region.area * length, "area": 0.0, "bbox": bbox, "solids": 1, "faces": 3})

    def section_curves(self, shape, plane):
        """Stand-in: a box cut by a plane parallel to XY gives its XY rectangle."""
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        z = plane.origin[2]
        if plane.normal != (0.0, 0.0, 1.0) or not z0 <= z <= z1:
            raise KernelError("That plane does not cut the body.")
        c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return [("line", c[i], c[(i + 1) % 4]) for i in range(4)]

    def projected_view(self, shapes, view):
        """Stand-in: the bounding box outline of each shape seen from that side."""
        axes = {"front": (0, 2), "top": (0, 1), "right": (1, 2), "back": (0, 2), "bottom": (0, 1), "left": (1, 2)}
        if view not in axes:
            raise KernelError(f"The test kernel cannot draw the {view} view.")
        i, j = axes[view]
        out = []
        for shape in shapes:
            b = shape.native["bbox"]
            c = [(b[i], b[j]), (b[i + 3], b[j]), (b[i + 3], b[j + 3]), (b[i], b[j + 3])]
            out += [("line", c[k], c[(k + 1) % 4]) for k in range(4)]
        return out, []

    def section_view(self, shapes, toward, xdir, origin, steps=None):
        raise KernelError("The test kernel cannot draw sections.")

    def breakout_view(self, shapes, toward, xdir, cuts):
        """Stand-in: each body's box outline from that side; a cut face is the part of
        its boundary's box that lies over the body, when the depth is inside the body."""
        n, x = list(toward), list(xdir)
        y = [n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0]]
        dot = lambda a, b: sum(a[i] * b[i] for i in range(3))                     # noqa: E731
        visible, loops = [], []
        for shape in shapes:
            b = shape.native["bbox"]
            corners = [(cx, cy, cz) for cx in (b[0], b[3]) for cy in (b[1], b[4]) for cz in (b[2], b[5])]
            us, vs, ds = ([dot(c, a) for c in corners] for a in (x, y, n))
            c = [(min(us), min(vs)), (max(us), min(vs)), (max(us), max(vs)), (min(us), max(vs))]
            visible += [("line", c[k], c[(k + 1) % 4]) for k in range(4)]
            for boundary, depth in cuts:
                if len(boundary) < 3:
                    raise KernelError("The break-out area needs at least three corners that enclose some area.")
                if depth >= max(ds):
                    raise KernelError("The break-out depth is in front of the part: nothing to cut away.")
                if depth <= min(ds):
                    raise KernelError("The break-out depth is behind the part: it would cut right through. "
                                      "Pick a depth inside the part.")
                u0, u1 = max(min(us), min(q[0] for q in boundary)), min(max(us), max(q[0] for q in boundary))
                v0, v1 = max(min(vs), min(q[1] for q in boundary)), min(max(vs), max(q[1] for q in boundary))
                if u1 - u0 > 1e-9 and v1 - v0 > 1e-9 and min(ds) < depth < max(ds):
                    loops.append([(u0, v0), (u1, v0), (u1, v1), (u0, v1)])
                    visible += [("line", loops[-1][k], loops[-1][(k + 1) % 4]) for k in range(4)]
        if not loops:
            raise KernelError("The break-out cuts nothing away: draw it over the part and pick a depth inside it.")
        return visible, [], loops

    def face_profile(self, face):
        raise KernelError("Picking is not available in the test kernel.")

    def measure(self, items):
        return {"items": len(items)}

    def subshapes(self, shape, kind):
        return []

    def thread_shaft(self, shape, face, pitch, depth=0.0, length=0.0, left=False):
        if not pitch > 0:
            raise KernelError("The thread pitch must be greater than zero.")
        n = dict(shape.native)
        n["faces"] = n.get("faces", 0) + 1
        return Shape(n)

    def solids(self, shape):
        return [shape]

    def step_parts(self, path):
        return [(n, c, (0.0, 0.0, 0.0)) for n, c in self.step_appearance(path)]

    def selector_for(self, sub):
        raise KernelError("Picking is not available in the test kernel.")

    def transform(self, shape, kind, params):
        n = dict(shape.native)
        x0, y0, z0, x1, y1, z1 = n["bbox"]
        corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        if kind == "translate":
            moved = [(x + params["dx"], y + params["dy"], z + params["dz"]) for x, y, z in corners]
        elif kind == "mirror":
            i = {"YZ": 0, "XZ": 1, "XY": 2}[params["plane"]]
            off = params.get("offset", 0.0)
            moved = [tuple(2 * off - v if j == i else v for j, v in enumerate(c)) for c in corners]
        elif kind == "matrix":
            r = params["rows"]
            moved = [tuple(r[i][0] * x + r[i][1] * y + r[i][2] * z + r[i][3] for i in range(3)) for x, y, z in corners]
        elif kind == "rigid":
            moved = [(x + params["dx"], y + params["dy"], z + params["dz"]) for x, y, z in corners]
        elif kind == "scale":
            f = params["factor"]
            moved = [tuple(v * f for v in c) for c in corners]
            n["volume"] *= f ** 3
        elif kind == "rotate":
            a = math.radians(params["angle"])
            i, j = {"X": (1, 2), "Y": (2, 0), "Z": (0, 1)}[params["axis"]]
            moved = []
            for c in corners:
                c = list(c)
                c[i], c[j] = c[i] * math.cos(a) - c[j] * math.sin(a), c[i] * math.sin(a) + c[j] * math.cos(a)
                moved.append(tuple(c))
        else:
            raise KernelError(f"Unknown transform '{kind}'.")
        n["bbox"] = [min(c[k] for c in moved) for k in range(3)] + [max(c[k] for c in moved) for k in range(3)]
        return Shape(n)

    def wireframe(self, plane, segments, circles, arcs=()):
        if not segments and not circles and not arcs:
            return None
        return Shape({"volume": 0.0, "area": 0.0, "bbox": [0.0] * 6, "solids": 0, "faces": 0,
                      "edges": len(segments) + len(circles) + len(arcs)})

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

    def diagnose(self, shape) -> ShapeDiagnosis:
        n = shape.native
        return ShapeDiagnosis(valid=not n.get("invalid"), solids=n["solids"], shells=n.get("shells", 0),
                              open_shells=n.get("open_shells", 0), free_faces=n.get("free_faces", 0),
                              faces=n["faces"], max_tolerance=n.get("tolerance", 1e-7))

    def plane_cut(self, shape, plane, offset, keep):
        n = dict(shape.native)
        i = {"YZ": 0, "XZ": 1, "XY": 2}[plane]
        lo, hi = n["bbox"][i], n["bbox"][i + 3]
        if not lo < offset < hi:
            raise KernelError("The plane does not cut the body.")
        box = list(n["bbox"])
        if keep == "above":
            box[i] = offset
        else:
            box[i + 3] = offset
        n["volume"] *= (box[i + 3] - box[i]) / (hi - lo)
        n["bbox"] = box
        return Shape(n)

    def live_faces(self, shape, faces, rules):
        """Stand-in: the rule is unchanged; one face "added" per rule so tests can see them applied."""
        from forgecad.kernel.interface import check_face_selector, check_live_rules
        rules = check_live_rules(rules)
        check_face_selector(faces)
        return faces, len(rules)

    def dimension_value(self, shape, kind, faces):
        """Stand-in: the distance between two Z faces given by their "value"s; radius from the rule."""
        if kind == "distance":
            a, b = faces
            return abs(a["value"] - b["value"]), (1.0 if a["value"] > b["value"] else -1.0)
        if kind == "radius":
            return faces[0]["radius"], -1.0
        raise KernelError(f"Unknown dimension kind '{kind}'.")

    def drive_dimension(self, shape, kind, faces, value, rules=()):
        before, gain = self.dimension_value(shape, kind, faces)
        n = dict(shape.native)
        n["volume"] = n["volume"] * value / before if kind == "distance" else n["volume"]
        return Shape(n), before

    def relate_faces(self, shape, kind, face, to, value=0.0):
        if kind not in ("coplanar", "offset", "coaxial"):
            raise KernelError(f"Unknown relationship '{kind}'.")
        return shape

    def true_geometry(self, shape, tolerance=1e-3):
        n = int(shape.native.get("spline_faces", 0))
        if not n:
            return shape, {"spline_faces": 0, "faces_converted": 0, "kinds": {}}
        out = dict(shape.native)
        out["spline_faces"] = 0
        return Shape(out), {"spline_faces": n, "faces_converted": n, "kinds": {"Plane": n}, "kept_as_splines": 0}

    def edge_geometry(self, sub):
        raise KernelError("The analytic test kernel has no picked edges.")

    def mate_geometry(self, shape, faces):
        b = shape.native["bbox"]
        if faces.get("entity") == "edge":        # the fake's edges: along X at the given y, z
            y, z = faces.get("y", b[1]), faces.get("z", b[2])
            return {"kind": "line", "point": (b[0], y, z), "dir": (1.0, 0.0, 0.0), "end": (b[3], y, z)}
        if faces.get("select") == "cylinder":
            return {"kind": "axis", "point": ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, 0.0), "dir": (0.0, 0.0, 1.0),
                    "radius": faces.get("radius", 1.0)}
        n = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}[faces["normal"]]
        i = "XYZ".index(faces["normal"])
        value = faces.get("value", b[i + 3])
        sign = 1.0 if abs(value - b[i + 3]) < abs(value - b[i]) else -1.0
        point = [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2]
        point[i] = value
        return {"kind": "plane", "point": tuple(point), "normal": tuple(sign * c for c in n)}

    def common_volume(self, a, b):
        x = [max(a.native["bbox"][i], b.native["bbox"][i]) for i in range(3)]
        y = [min(a.native["bbox"][i + 3], b.native["bbox"][i + 3]) for i in range(3)]
        return max(0.0, y[0] - x[0]) * max(0.0, y[1] - x[1]) * max(0.0, y[2] - x[2])

    def count_faces(self, shape, faces):
        return 1

    def face_hint(self, shape, faces):
        return None

    def refind_face(self, shape, hint):
        raise KernelError("The analytic test kernel cannot re-find faces.")

    def holes(self, shape):
        """Holes recorded on the analytic shape under "holes" (dicts as the interface says)."""
        return [dict(h) for h in shape.native.get("holes", [])]

    def edit_hole_pattern(self, shape, face, changes):
        from forgecad.core import hole_patterns as hp
        holes = self.holes(shape)
        if not holes:
            raise KernelError("That hole is not one ForgeCAD can rebuild.")
        pattern = hp.find_patterns(holes)[0]
        moves = hp.moved_positions(holes, pattern, {k: v for k, v in changes.items() if k != "diameter"}) \
            if set(changes) - {"diameter"} else {}
        for i, m in moves.items():
            holes[i]["entry"] = tuple(a + b for a, b in zip(holes[i]["entry"], m))
        for i in pattern["holes"]:
            if "diameter" in changes:
                holes[i]["diameter"] = changes["diameter"]
        n = dict(shape.native)
        n["holes"] = holes
        return Shape(n), next(p for p in hp.find_patterns(holes) if pattern["holes"][0] in p["holes"])

    def equal_holes(self, shape, face):
        return [face, {**face, "copy": 1}]

    def mesh_to_features(self, shape, tolerance=0.01):
        """Shapes marked with "mesh_features": n get n rounds back."""
        n = dict(shape.native)
        count = int(n.pop("mesh_features", 0) or 0)
        if not count:
            return shape, [], []
        return Shape(n), ["round R1"] * count, []

    def reference_plane(self, shape, kind, params):
        from forgecad.kernel.types import Plane
        if kind == "points":
            return Plane(tuple(params["p1"]), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        base = self.face_frame(shape, params["face"])
        return base.offset(params.get("distance", 0.0)) if kind == "offset" else base

    def point_of(self, sub):
        return tuple(sub.native) if isinstance(sub.native, tuple) else (0.0, 0.0, 0.0)

    def face_frame(self, shape, face):
        from forgecad.kernel.types import Plane
        if face.get("select") != "plane":
            raise KernelError("Sketches go on flat faces.")
        normal = face["normal"]
        n = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}.get(normal, tuple(normal))
        x = (0.0, 1.0, 0.0) if abs(n[0]) > 0.9 else (1.0, 0.0, 0.0)
        value = face.get("value", 0.0)
        return Plane(tuple(v * value for v in n), x, n)

    def project_edges(self, shape, rules, plane):
        """Stand-in: a 10 x 10 square per rule."""
        out = []
        for _r in rules:
            out += [("line", (0.0, 0.0), (10.0, 0.0)), ("line", (10.0, 0.0), (10.0, 10.0)),
                    ("line", (10.0, 10.0), (0.0, 10.0)), ("line", (0.0, 10.0), (0.0, 0.0))]
        return out

    def rib(self, shape, plane, segments, thickness):
        n = dict(shape.native)
        n["volume"] += thickness * 100.0          # stand-in: a 100 mm² rib
        return Shape(n)

    def merge_faces(self, shape):
        """Shapes marked with "split_faces" lose that many faces."""
        n = dict(shape.native)
        split = int(n.pop("split_faces", 0) or 0)
        if not split:
            return shape, 0
        n["faces"] = n.get("faces", split + 1) - split
        return Shape(n), split

    def heal(self, shape, tolerance) -> Shape:
        """Fixes shapes marked "healable"; gaps up to "gap" mm close when tolerance allows."""
        self.heal_calls += 1
        n = dict(shape.native)
        if n.get("healable") and tolerance >= n.get("gap", 0.0):
            closed = n.get("shells", 0) + (1 if n.get("free_faces") else 0)
            n.update(invalid=False, solids=n["solids"] + closed, shells=0, open_shells=0, free_faces=0)
            n["volume"] = n.get("healed_volume", n["volume"])
        return Shape(n)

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

    def import_3dm(self, path):
        raise KernelError("The analytic test kernel cannot read .3dm files.")

    def import_step(self, path) -> Shape:
        try:
            with open(path, "r", encoding="ascii") as fh:
                return Shape(json.loads(fh.read().splitlines()[2]))
        except (OSError, IndexError, ValueError) as exc:
            raise KernelError(f"Not a readable STEP file: {path}") from exc

    # IGES: a real global section (so unit detection is exercised) + JSON payload.
    def export_iges(self, shape, path, unit) -> None:
        flag, name = (1, "4HINCH") if unit == "inch" else (2, "2HMM")
        native = dict(shape.native)
        if self.iges_as_surfaces:
            native["solids"], native["volume"] = 0, 0.0
        glob = (f"1H,,1H;,4Hfake,8Hpart.igs,4Hfake,3H1.0,32,38,6,308,15,4Hfake,1.0,{flag},{name},"
                "1,0.1,15H20261129.120000,0.001,1000.0,4Hnone,4Hnone,11,0;")
        lines = ["fake IGES".ljust(72) + "S      1"]
        for i in range(0, len(glob), 72):
            lines.append(glob[i:i + 72].ljust(72) + f"G{i // 72 + 1:7d}")
        lines.append("PAYLOAD " + json.dumps(native))
        with open(path, "w", encoding="ascii") as fh:
            fh.write("\n".join(lines) + "\n")

    def import_iges(self, path) -> Shape:
        try:
            with open(path, "r", encoding="ascii") as fh:
                payload = next(ln for ln in fh if ln.startswith("PAYLOAD "))
            return Shape(json.loads(payload[8:]))
        except (OSError, StopIteration, ValueError) as exc:
            raise KernelError(f"Not a readable IGES file: {path}") from exc

    def import_stl(self, path) -> Shape:
        from forgecad.core.errors import ExchangeError
        from forgecad.exchange.stl import mesh_stats, read_stl
        try:
            st = mesh_stats(read_stl(path))
        except (OSError, ExchangeError) as exc:
            raise KernelError(f"Not a readable STL file: {path}") from exc
        closed = st.open_edges == 0
        return Shape({"volume": st.volume if closed else 0.0, "area": st.area, "bbox": list(st.bbox),
                      "solids": 1 if closed else 0, "shells": 0 if closed else 1,
                      "open_shells": 0 if closed else 1, "faces": st.triangles})

    def export_stl(self, shape, path, linear_deflection, angular_deflection) -> None:
        """Writes a real binary STL of the shape's bounding box (exact only for boxes)."""
        import struct
        x0, y0, z0, x1, y1, z1 = shape.native["bbox"]
        if self.stl_scale != 1.0:
            x1 = x0 + (x1 - x0) * self.stl_scale
        c = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
             (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
        faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                 (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        if self.stl_drop_triangle:
            faces = faces[1:]
        with open(path, "wb") as fh:
            fh.write(b"\0" * 80 + struct.pack("<I", len(faces)))
            for f in faces:
                fh.write(struct.pack("<12fH", 0, 0, 0, *c[f[0]], *c[f[1]], *c[f[2]], 0))
