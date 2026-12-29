# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Working on a drawing: the part's solids, the projected views, snapping, adding
and editing annotations, undo, and the facts for the title block (weight).

Every change goes through `DraftSession.change`, which keeps an undo snapshot,
so the editor never alters the drawing behind the undo stack's back.
"""
from __future__ import annotations

import copy
import math
import os

from forgecad.core.errors import ForgeCadError, KernelError
from forgecad.drafting.model import (ORTHO, Drawing, DrawingError, Sheet, View, new_drawing, new_id,
                                     nearest_circle, nearest_point, place_views, resnap, to_paper, to_view,
                                     view_geometry)
from forgecad.kernel.interface import DRAWING_VIEWS, GeometryKernel


class DraftSession:
    def __init__(self, kernel: GeometryKernel, drawing: Drawing, shapes=None, material: str = ""):
        self.kernel = kernel
        self.drawing = drawing
        self.shapes = shapes
        self.material = material
        self.geoms: dict = {}             # view id -> ViewGeometry
        self._projections: dict = {}      # orient -> (visible, hidden)
        self._undo: list = []
        self._redo: list = []
        self.dirty = False
        self.detached = 0
        self.components: list = []        # assemblies: [(name, part file, shape, material)]
        if self.shapes is None:
            self.load_part()
        self.refresh()

    # ---- the part ------------------------------------------------------------------------
    def load_part(self) -> None:
        path = self.drawing.part_path()
        if not os.path.isfile(path):
            raise DrawingError(f"The part file '{path}' is missing.")
        self.components = []
        if path.lower().endswith(".fcasm"):
            from forgecad.assembly.model import load_assembly, solve
            asm = load_assembly(path)
            result = solve(asm, self.kernel)
            base = os.path.dirname(os.path.abspath(path))
            for comp in asm.components:
                if comp.hidden:                      # the drawing shows what the assembly shows
                    continue
                source = comp.source if os.path.isabs(comp.source) else os.path.join(base, comp.source)
                shape = result["placed"][comp.name]
                if asm.exploded:
                    dx, dy, dz = asm.explode_offset(comp.name)
                    if dx or dy or dz:
                        shape = self.kernel.transform(shape, "translate", {"dx": dx, "dy": dy, "dz": dz})
                self.components.append((comp.name, source, shape, _material_of(source)))
            if not self.components:
                raise DrawingError("Every part of the assembly is hidden: show some to draw them.")
            self.shapes = [c[2] for c in self.components]
            self.material = ""
            self._projections = {}
            return
        if path.lower().endswith(".fcad"):
            from forgecad.document.session import Session
            session = Session.open(path, self.kernel)
            bodies = session.document.valid_bodies()
            if not bodies:
                raise DrawingError(f"'{os.path.basename(path)}' has no valid body to draw.")
            self.shapes = [b.result for b in bodies]
            from forgecad.core.materials import DEFAULT_MATERIAL
            self.material = session.document.properties.get("material", DEFAULT_MATERIAL)
        else:
            from forgecad.exchange.importer import import_geometry
            shape, _report = import_geometry(self.kernel, path)
            self.shapes = [shape]
        self._projections = {}

    def projection(self, orient: str):
        if orient not in self._projections:
            from forgecad.exchange.drawing import clean
            from forgecad.drafting.curves import recognise
            visible, hidden = self.kernel.projected_view(self.shapes, orient)
            visible, hidden = clean(recognise(visible), recognise(hidden))
            self._projections[orient] = (visible, hidden)
        return self._projections[orient]

    def refresh(self, reload: bool = False) -> int:
        """Project every view again (after reloading the part if asked) and re-attach
        the annotations. Returns how many annotations are detached."""
        if reload:
            self.load_part()
        self.geoms = {}
        views = [v for s in self.drawing.sheets for v in s.views]
        for kind in ("standard", "section", "auxiliary", "detail"):   # parents before views made from them
            for v in views:
                if v.kind == kind:
                    try:
                        self.geoms[v.id] = self._geometry(v)
                    except (ForgeCadError, KeyError) as exc:
                        self.geoms[v.id] = view_geometry([], [])
                        v.ref["problem"] = str(exc)
        self.detached = resnap(self.drawing, self.geoms)
        return self.detached

    def _geometry(self, v: View):
        if v.kind == "standard":
            v.ref.pop("problem", None)
            if v.ref.get("breakouts"):
                try:
                    return self._broken_out(v)
                except KernelError as exc:           # the part changed under it: show the view whole
                    v.ref["problem"] = str(exc)
            return view_geometry(*self.projection(v.orient))
        parent = self.geoms[v.ref["parent"]]
        if v.kind == "detail":
            cx, cy = v.ref["center"]
            r = v.ref["radius"]
            g = view_geometry(parent.visible, parent.hidden)
            g.points = [p for p in g.points if math.hypot(p[0] - cx, p[1] - cy) <= r]
            g.circles = [c for c in g.circles if math.hypot(c[0] - cx, c[1] - cy) + c[2] <= r + 1e-9]
            g.hatch = parent.hatch
            g.clip = (cx, cy, r)
            g.bounds = (cx - r, cy - r, cx + r, cy + r)
            return g
        if v.kind == "auxiliary":
            key = ("aux", tuple(v.ref["toward"]), tuple(v.ref["xdir"]))
            if key not in self._projections:
                from forgecad.drafting.curves import recognise
                from forgecad.exchange.drawing import clean
                visible, hidden = self.kernel.projected_view(self.shapes, (tuple(v.ref["toward"]), tuple(v.ref["xdir"])))
                self._projections[key] = clean(recognise(visible), recognise(hidden))
            return view_geometry(*self._projections[key])
        key = ("section", v.ref["parent_orient"], tuple(v.ref["p1"]), tuple(v.ref["p2"]), bool(v.ref.get("flip")),
               tuple(tuple(p) for p in v.ref.get("path", [])))
        if key not in self._projections:
            from forgecad.drafting.curves import recognise
            from forgecad.exchange.drawing import clean
            toward, xdir, origin = self.section_plane(v.ref)
            steps = self.section_steps(v.ref, toward, xdir, origin) if v.ref.get("path") else None
            visible, hidden, loops = self.kernel.section_view(self.shapes, toward, xdir, origin, steps)
            visible, hidden = clean(recognise(visible), recognise(hidden))
            self._projections[key] = (visible, hidden, loops)
        visible, hidden, loops = self._projections[key]
        g = view_geometry(visible, hidden)
        g.hatch = loops
        return g

    def _broken_out(self, v: View):
        """A standard view with its broken-out sections cut in, the cut faces hatched."""
        cuts = [(tuple(tuple(q) for q in b["boundary"]), float(b["depth"])) for b in v.ref["breakouts"]]
        key = ("breakout", v.orient, tuple(cuts))
        if key not in self._projections:
            from forgecad.drafting.curves import recognise
            from forgecad.exchange.drawing import clean
            toward, xdir = (_v(c) for c in DRAWING_VIEWS[v.orient])
            visible, hidden, loops = self.kernel.breakout_view(self.shapes, tuple(toward), tuple(xdir),
                                                               [(list(b), d) for b, d in cuts])
            visible, hidden = clean(recognise(visible), recognise(hidden))
            self._projections[key] = (visible, hidden, loops)
        visible, hidden, loops = self._projections[key]
        g = view_geometry(visible, hidden)
        g.hatch = loops
        return g

    def part_front(self, orient: str) -> float:
        """How far along the view's line of sight (toward the viewer) the part comes: the
        depth of its nearest point, read from a view square to this one."""
        toward = _v(DRAWING_VIEWS[orient][0])
        for other in ORTHO:
            t, xd = (_v(c) for c in DRAWING_VIEWS[other])
            if abs(sum(t[i] * toward[i] for i in range(3))) > 1e-9:
                continue
            yd = _cross(t, xd)
            b = view_geometry(*self.projection(other)).bounds
            ax, ay = (sum(a[i] * toward[i] for i in range(3)) for a in (xd, yd))
            return max(x * ax + y * ay for x in (b[0], b[2]) for y in (b[1], b[3]))
        raise DrawingError("Broken-out sections go on a front, top or side view.")

    @staticmethod
    def section_plane(ref: dict):
        """(toward the viewer, view x axis, a point) of a section from its cutting line,
        drawn in an orthographic parent view. Arrows on the line point the way it is seen."""
        t, xd = (_v(c) for c in DRAWING_VIEWS[ref["parent_orient"]])
        yd = _cross(t, xd)
        p1 = [ref["p1"][0] * xd[i] + ref["p1"][1] * yd[i] for i in range(3)]
        p2 = [ref["p2"][0] * xd[i] + ref["p2"][1] * yd[i] for i in range(3)]
        L = _v([p2[i] - p1[i] for i in range(3)])
        n = _v(_cross(t, L))
        if ref.get("flip"):
            n = [-c for c in n]
        # keep the section the right way up: its y axis toward world up (Z), or toward the
        # parent's up when the section looks straight down or up
        up = [0.0, 0.0, 1.0] if abs(n[2]) < 0.9 else yd
        y = _cross(n, L)
        if sum(y[i] * up[i] for i in range(3)) < 0:
            L = [-c for c in L]
        return tuple(n), tuple(L), tuple(p1)

    @staticmethod
    def section_steps(ref: dict, toward, xdir, origin) -> list:
        """[(depth, lo, hi)] of an offset section's cutting segments (see GeometryKernel.
        section_view), from its stepped line `path` in the parent view."""
        t, xd = (_v(c) for c in DRAWING_VIEWS[ref["parent_orient"]])
        yd = _cross(t, xd)
        pts = [[p[0] * xd[i] + p[1] * yd[i] for i in range(3)] for p in ref["path"]]
        dot = lambda a, b: sum(a[i] * b[i] for i in range(3))                      # noqa: E731
        rel = [[q[i] - origin[i] for i in range(3)] for q in pts]
        cuts = []
        for a, b in zip(rel, rel[1:]):
            d = [b[i] - a[i] for i in range(3)]
            if abs(dot(d, toward)) < 1e-9 * max(1.0, math.sqrt(dot(d, d))):      # runs across: a cutting segment
                lo, hi = sorted((dot(a, xdir), dot(b, xdir)))
                cuts.append([dot(a, toward), lo, hi])
        cuts.sort(key=lambda c: c[1])
        steps = []
        for k, (depth, lo, hi) in enumerate(cuts):
            left = None if k == 0 else (cuts[k - 1][2] + lo) / 2
            right = None if k == len(cuts) - 1 else (hi + cuts[k + 1][1]) / 2
            steps.append((depth, left, right))
        return steps

    def weight_text(self) -> str:
        try:
            from forgecad.core.materials import mass_grams
            if self.components:                      # an assembly: each part at its own material
                grams = sum(mass_grams(self.kernel.signature(c[2]).volume, c[3]) for c in self.components if c[3])
            else:
                volume = sum(self.kernel.signature(s).volume for s in self.shapes)
                grams = mass_grams(volume, self.material) if self.material else 0.0
        except (ForgeCadError, KeyError, ValueError):
            return ""
        if not grams:
            return ""
        if self.drawing.style.units == "inch":
            return f"{grams / 453.59237:.3f} lb"
        return f"{grams:.1f} g" if grams < 1000 else f"{grams / 1000:.3f} kg"

    # ---- undo ----------------------------------------------------------------------------
    def _snapshot(self):
        d = self.drawing
        return copy.deepcopy((d.sheets, d.style, d.title))

    def change(self, what) -> object:
        """Run a change with an undo snapshot; restore it if the change fails."""
        before = self._snapshot()
        try:
            result = what()
        except Exception:
            self.drawing.sheets, self.drawing.style, self.drawing.title = before
            raise
        self._undo.append(before)
        self._redo.clear()
        self.dirty = True
        self.refresh()
        return result

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self.drawing.sheets, self.drawing.style, self.drawing.title = self._undo.pop()
        self.dirty = True
        self.refresh()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self.drawing.sheets, self.drawing.style, self.drawing.title = self._redo.pop()
        self.dirty = True
        self.refresh()
        return True

    # ---- sheets and views ----------------------------------------------------------------
    def generate(self, orients: list, layout: str = "separate", size: str | None = None) -> list:
        """Add views of the part: one per new sheet ("separate") or all on one sheet."""
        bad = [o for o in orients if o not in DRAWING_VIEWS]
        if bad or not orients:
            raise DrawingError("Choose views from: " + ", ".join(DRAWING_VIEWS) + ".")

        def run():
            projections = {o: self.projection(o) for o in orients}
            sheets = []
            if layout == "single":
                sheet = self.drawing.add_sheet(size)
                place_views(self.drawing, sheet, projections, list(orients))
                sheets.append(sheet)
            else:
                # one scale for the set, so the sheets read alike: the largest that fits every view
                from forgecad.drafting.model import _bounds, choose_scale, drawing_area
                probe = self.drawing.add_sheet(size)
                _x, _y, aw, ah = drawing_area(self.drawing, probe)
                self.drawing.sheets.remove(probe)
                def fit(o):
                    b = _bounds(projections[o][0] + projections[o][1])
                    return choose_scale(b[2] - b[0], b[3] - b[1], aw, ah)
                ortho = [o for o in orients if o != "iso"]
                common = min((fit(o) for o in ortho), default=None)      # the iso view gets its own
                for o in orients:
                    sheet = self.drawing.add_sheet(size)
                    place_views(self.drawing, sheet, projections, [o], common if o != "iso" else None)
                    sheet.name = f"Sheet {len(self.drawing.sheets)} – {o.capitalize()}"
                    sheets.append(sheet)
            if self.components:                      # assemblies read better without hidden lines
                for sheet in sheets:
                    for v in sheet.views:
                        v.hidden = False
            return sheets
        return self.change(run)

    def add_view(self, sheet: Sheet, orient: str, scale: float | None = None, at=None) -> View:
        if orient not in DRAWING_VIEWS:
            raise DrawingError(f"Unknown view '{orient}'.")

        def run():
            v = place_views(self.drawing, sheet, {orient: self.projection(orient)}, [orient], scale)[0]
            if at is not None:
                b = view_geometry(*self.projection(orient)).bounds
                v.origin = [at[0] - (b[0] + b[2]) / 2 * v.scale, at[1] - (b[1] + b[3]) / 2 * v.scale]
            return v
        return self.change(run)

    def add_section_view(self, sheet: Sheet, p1, p2, at, flip: bool = False, reach: float = 3.0) -> View:
        """A section from a cutting line drawn across an orthographic view (ends snap to
        geometry when near), placed at `at` on `sheet` at the parent's scale."""
        from forgecad.drafting.model import next_letter
        mid = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)     # section lines usually run past the part
        parent = self.view_at(sheet, *mid, pad=5.0) or self.view_at(sheet, *p1, pad=5.0) or \
            self.view_at(sheet, *p2, pad=5.0)
        if parent is None:
            raise DrawingError("Draw the section line across a view.")
        if parent.kind != "standard" or parent.orient not in ORTHO:
            raise DrawingError("Draw the section line on a front, top or side view.")
        ends = []
        for p in (p1, p2):
            hit = self.snap(sheet, *p, reach)
            ends.append(list(hit[1][:2]) if hit and hit[0].id == parent.id else list(to_view(parent, *p)))
        if math.hypot(ends[1][0] - ends[0][0], ends[1][1] - ends[0][1]) < 1e-6:
            raise DrawingError("The section line needs two different ends.")

        def run():
            ref = {"parent": parent.id, "parent_orient": parent.orient, "p1": ends[0], "p2": ends[1],
                   "flip": bool(flip), "letter": next_letter(self.drawing)}
            v = View(new_id(), parent.orient, parent.scale, [0.0, 0.0], hidden=False, kind="section", ref=ref)
            sheet.views.append(v)
            self.geoms[v.id] = self._geometry(v)
            b = self.geoms[v.id].bounds
            v.origin = [at[0] - (b[0] + b[2]) / 2 * v.scale, at[1] - (b[1] + b[3]) / 2 * v.scale]
            return v
        return self.change(run)

    def add_offset_section(self, sheet: Sheet, points, at, flip: bool = False, reach: float = 3.0) -> View:
        """An offset (stepped) section: a cutting line of several segments across an
        orthographic view, each segment along or square to the first (the square ones are
        the steps). Each along-segment cuts at its own depth; ends snap to geometry."""
        from forgecad.drafting.model import next_letter
        if len(points) < 4:
            raise DrawingError("An offset section needs at least three segments: cut, step, cut.")
        mid = ((points[0][0] + points[1][0]) / 2, (points[0][1] + points[1][1]) / 2)
        parent = self.view_at(sheet, *mid, pad=5.0) or self.view_at(sheet, *points[1], pad=5.0)
        if parent is None or parent.kind != "standard" or parent.orient not in ORTHO:
            raise DrawingError("Draw the section line across a front, top or side view.")
        pts = []
        for p in points:
            hit = self.snap(sheet, *p, reach)
            pts.append(list(hit[1][:2]) if hit and hit[0].id == parent.id else list(to_view(parent, *p)))
        d0 = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        n0 = math.hypot(*d0)
        if n0 < 1e-6:
            raise DrawingError("The section line needs two different ends.")
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            d = (b[0] - a[0], b[1] - a[1])
            n = math.hypot(*d)
            if n < 1e-6:
                raise DrawingError("Two points of the section line are the same.")
            cross = abs(d[0] * d0[1] - d[1] * d0[0]) / (n * n0)
            along = abs(d[0] * d0[0] + d[1] * d0[1]) / (n * n0)
            if min(cross, along) > 1e-3:
                raise DrawingError("Each part of an offset section line runs along the first part or square to it.")
            if (k % 2 == 0) != (cross < 1e-3):
                raise DrawingError("An offset section line goes cut, step, cut...: along the first part, then "
                                   "square to it, in turn.")

        def run():
            ref = {"parent": parent.id, "parent_orient": parent.orient, "p1": pts[0], "p2": pts[1],
                   "path": pts, "flip": bool(flip), "letter": next_letter(self.drawing)}
            v = View(new_id(), parent.orient, parent.scale, [0.0, 0.0], hidden=False, kind="section", ref=ref)
            sheet.views.append(v)
            self.geoms[v.id] = self._geometry(v)
            b = self.geoms[v.id].bounds
            v.origin = [at[0] - (b[0] + b[2]) / 2 * v.scale, at[1] - (b[1] + b[3]) / 2 * v.scale]
            return v
        return self.change(run)

    def add_breakout(self, sheet: Sheet, points, depth_at=None, depth: float | None = None,
                     reach: float = 3.0) -> View:
        """A broken-out section: inside the closed outline `points`, drawn on a front, top
        or side view, the part is cut away down to a depth and the cut face hatched, in
        that same view. The depth is either `depth` mm into the part from its surface
        nearest the viewer, or the level of `depth_at`, a point picked in another view
        that shows this one edge-on (a hole centre there cuts through the hole's middle)."""
        if len(points) < 3:
            raise DrawingError("A broken-out section needs an outline of at least three corners.")
        if (depth is None) == (depth_at is None):
            raise DrawingError("Give the break-out one depth: a distance, or a point in another view.")
        cx = sum(p[0] for p in points) / len(points)
        cy = sum(p[1] for p in points) / len(points)
        parent = self.view_at(sheet, cx, cy, pad=5.0) or self.view_at(sheet, *points[0], pad=5.0)
        if parent is None:
            raise DrawingError("Draw the break-out outline on a view.")
        if parent.kind != "standard" or parent.orient not in ORTHO:
            raise DrawingError("Broken-out sections go on a front, top or side view.")
        boundary = [list(to_view(parent, *p)) for p in points]
        toward = _v(DRAWING_VIEWS[parent.orient][0])
        if depth is not None:
            if not float(depth) > 0:
                raise DrawingError("The break-out depth must be greater than zero.")
            level = self.part_front(parent.orient) - float(depth)
        else:
            hit = self.snap(sheet, *depth_at, reach)
            other = hit[0] if hit else self.view_at(sheet, *depth_at, pad=5.0)
            if other is None or other.id == parent.id:
                raise DrawingError("Pick the depth in another view of the part, one that shows this view edge-on.")
            if other.kind != "standard" or other.orient not in ORTHO:
                raise DrawingError("Pick the depth in a front, top or side view.")
            t, xd = (_v(c) for c in DRAWING_VIEWS[other.orient])
            if abs(sum(t[i] * toward[i] for i in range(3))) > 1e-9:
                raise DrawingError("That view looks the same way as the break-out's view, so it shows no depth: "
                                   "pick the depth in a view square to it.")
            yd = _cross(t, xd)
            q = hit[1][:2] if hit else to_view(other, *depth_at)
            level = sum((q[0] * xd[i] + q[1] * yd[i]) * toward[i] for i in range(3))

        def run():
            parent.ref.setdefault("breakouts", []).append({"boundary": boundary, "depth": float(level)})
            self.geoms[parent.id] = self._broken_out(parent)       # refuses here, before it is kept
            return parent
        return self.change(run)

    def remove_breakouts(self, view_id: str) -> int:
        """Take the broken-out sections off a view; returns how many there were."""
        _sheet, view = self.drawing.find_view(view_id)
        count = len(view.ref.get("breakouts", []))
        if not count:
            raise DrawingError("That view has no broken-out section.")
        self.change(lambda: view.ref.pop("breakouts"))
        return count

    def add_auxiliary_view(self, sheet: Sheet, pick, at, reach: float = 3.0) -> View:
        """An auxiliary view: looking square onto a sloped face, seen edge-on as the straight
        edge picked in an orthographic view, from the side the view is placed on (drawn with
        that edge horizontal), so the face shows at its true shape and size."""
        from forgecad.drafting.model import nearest_line, next_letter
        parent = None
        for v in sheet.views:
            if v.kind == "standard" and v.orient in ORTHO:
                hit = nearest_line(self.geoms[v.id], *to_view(v, *pick), reach / v.scale)
                if hit is not None:
                    parent, line = v, hit
                    break
        if parent is None:
            raise DrawingError("Click a straight edge in a front, top or side view.")
        (x1, y1), (x2, y2) = line
        ex, ey = x2 - x1, y2 - y1
        n = math.hypot(ex, ey)
        ex, ey = ex / n, ey / n
        if abs(ex) < 1e-9 or abs(ey) < 1e-9:
            raise DrawingError("That edge is level or upright: the standard views already show that face square on.")
        t, xd = (_v(c) for c in DRAWING_VIEWS[parent.orient])
        yd = _cross(t, xd)
        side = to_view(parent, *at)
        nx, ny = -ey, ex
        if (side[0] - (x1 + x2) / 2) * nx + (side[1] - (y1 + y2) / 2) * ny < 0:
            nx, ny = -nx, -ny
        if ex < 0:
            ex, ey = -ex, -ey
        toward = tuple(nx * xd[i] + ny * yd[i] for i in range(3))
        xdir = tuple(ex * xd[i] + ey * yd[i] for i in range(3))

        def run():
            ref = {"parent": parent.id, "parent_orient": parent.orient, "edge": [list(line[0]), list(line[1])],
                   "toward": list(toward), "xdir": list(xdir), "letter": next_letter(self.drawing)}
            v = View(new_id(), parent.orient, parent.scale, [0.0, 0.0], hidden=parent.hidden, kind="auxiliary",
                     ref=ref)
            sheet.views.append(v)
            self.geoms[v.id] = self._geometry(v)
            b = self.geoms[v.id].bounds
            v.origin = [at[0] - (b[0] + b[2]) / 2 * v.scale, at[1] - (b[1] + b[3]) / 2 * v.scale]
            return v
        return self.change(run)

    def add_detail_view(self, sheet: Sheet, centre, rim, at, scale: float | None = None, reach: float = 3.0) -> View:
        """A detail: the part of a view inside a circle (centre, a point on its rim),
        enlarged (twice the parent's scale, to the next standard scale) and placed at `at`."""
        from forgecad.drafting.model import SCALES, next_letter
        parent = self.view_at(sheet, *centre, pad=0.0)
        if parent is None:
            raise DrawingError("Click the middle of the detail inside a view.")
        hit = self.snap(sheet, *centre, reach)
        c = list(hit[1][:2]) if hit and hit[0].id == parent.id else list(to_view(parent, *centre))
        rr = math.hypot(*(a - b for a, b in zip(to_view(parent, *rim), c)))
        if rr <= 1e-6:
            raise DrawingError("Click again further out for the size of the detail circle.")
        if scale is None:
            bigger = [s for s in SCALES if s >= 2 * parent.scale - 1e-9]
            scale = min(bigger) if bigger else SCALES[0]

        def run():
            ref = {"parent": parent.id, "center": c, "radius": rr, "letter": next_letter(self.drawing)}
            v = View(new_id(), parent.orient, float(scale), [at[0] - c[0] * scale, at[1] - c[1] * scale],
                     hidden=parent.hidden, kind="detail", ref=ref)
            sheet.views.append(v)
            return v
        return self.change(run)

    def add_angle(self, sheet: Sheet, pick1, pick2, at, reach: float = 3.0) -> dict:
        """Angle between two straight edges of one view; `at` picks the sector and holds the text."""
        from forgecad.drafting.model import angle_parts, nearest_line
        found = []
        for p in (pick1, pick2):
            best = None
            for v in sheet.views:
                hit = nearest_line(self.geoms[v.id], *to_view(v, *p), reach / v.scale)
                if hit is not None:
                    best = (v, hit)
                    break
            if best is None:
                raise DrawingError("Click on two straight edges.")
            found.append(best)
        (va, la), (vb, lb) = found
        if va.id != vb.id:
            raise DrawingError("Both edges must be in the same view.")
        if va.orient not in ORTHO:
            raise DrawingError("Measure angles in the front, top or side views: isometric angles are distorted.")
        ann = {"id": new_id(), "type": "angle", "view": va.id, "l1": [list(la[0]), list(la[1])],
               "l2": [list(lb[0]), list(lb[1])], "at": list(to_view(va, *at))}
        angle_parts(ann)                             # parallel lines refuse here
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    # ---- GD&T, finish, ordinates, centre lines ---------------------------------------------
    def _leader(self, sheet: Sheet, ann: dict, point, reach: float) -> None:
        hit = self.snap(sheet, *point, reach)
        view = hit[0] if hit else self.view_at(sheet, *point)
        if view is not None:
            ann["view"] = view.id
            ann["leader_view_point"] = list(hit[1][:2]) if hit else list(to_view(view, *point))
            ann["leader_free"] = hit is None
        else:
            ann["leader_paper"] = list(point)

    def add_fcf(self, sheet: Sheet, symbol: str, tolerance, at, leader=None, diameter: bool = False,
                modifier: str = "", datums=(), reach: float = 3.0) -> dict:
        """A geometric tolerance (feature control frame), with a leader to the feature if given."""
        from forgecad.drafting.model import GDT, GDT_NEEDS_DATUM
        if symbol not in GDT:
            raise DrawingError("Choose a tolerance type: " + ", ".join(GDT.values()) + ".")
        text = str(tolerance).strip()
        try:
            if float(text) <= 0:
                raise ValueError
        except ValueError:
            raise DrawingError("The tolerance is a positive number, e.g. .005 or 0.1.") from None
        datums = [str(d).strip().upper() for d in datums if str(d).strip()]
        if symbol in GDT_NEEDS_DATUM and not datums:
            raise DrawingError(f"{GDT[symbol]} is measured from a datum: name at least one (A, B, C).")
        if modifier not in ("", "M", "L"):
            raise DrawingError("The material modifier is M (maximum), L (least) or none.")
        ann = {"id": new_id(), "type": "fcf", "sheet_at": list(at), "symbol": symbol, "tol": text,
               "dia": bool(diameter), "mod": modifier, "datums": datums[:3]}
        if leader is not None:
            self._leader(sheet, ann, leader, reach)
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def add_datum(self, sheet: Sheet, target, at, letter: str = "", reach: float = 3.0) -> dict:
        """A datum feature symbol: a boxed letter on a leader ending in a filled triangle."""
        from forgecad.drafting.model import next_datum
        letter = (letter or next_datum(self.drawing)).strip().upper()
        if not letter.isalpha() or len(letter) > 2:
            raise DrawingError("A datum is named by a letter (A, B, C ...).")
        if any(a["type"] == "datum" and a.get("text") == letter for s in self.drawing.sheets for a in s.annotations):
            raise DrawingError(f"Datum {letter} is already on the drawing.")
        ann = {"id": new_id(), "type": "datum", "sheet_at": list(at), "text": letter}
        self._leader(sheet, ann, target, reach)
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def add_finish(self, sheet: Sheet, point, value: str, removal: bool = True, reach: float = 3.0) -> dict:
        """A surface finish symbol standing on the edge nearest `point` (Ra value as text)."""
        from forgecad.drafting.model import nearest_line
        best = None
        for v in sheet.views:
            q = to_view(v, *point)
            hit = nearest_line(self.geoms[v.id], *q, reach / v.scale)
            if hit is not None:
                (x1, y1), (x2, y2) = hit
                dx, dy = x2 - x1, y2 - y1
                t = max(0.0, min(1.0, ((q[0] - x1) * dx + (q[1] - y1) * dy) / (dx * dx + dy * dy)))
                best = (v, [x1 + t * dx, y1 + t * dy])
                break
        if best is None:
            raise DrawingError("Click on a straight edge for the finish symbol to stand on.")
        ann = {"id": new_id(), "type": "finish", "view": best[0].id, "point": best[1], "text": str(value).strip(),
               "removal": bool(removal)}
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def add_ordinate(self, sheet: Sheet, origin, axis: str, level: float | None = None, reach: float = 3.0) -> dict:
        """Start an ordinate group: its zero at a snapped point; `axis` x (values along the
        view's horizontal) or y. `level` is the paper height (x) or position (y) of the row of
        values; by default above (x) or left of (y) the view. Points are added with
        add_ordinate_point."""
        if axis not in ("x", "y"):
            raise DrawingError("Ordinates run along x or y.")
        hit = self.snap(sheet, *origin, reach)
        if hit is None:
            raise DrawingError("Click an end, midpoint or centre for the ordinate zero.")
        if hit[0].orient not in ORTHO:
            raise DrawingError("Ordinates go in the front, top or side views.")
        ann = {"id": new_id(), "type": "ordinate", "view": hit[0].id, "axis": axis,
               "origin": list(hit[1][:2]), "points": []}
        if level is not None:
            ann["level"] = float(level)
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def add_ordinate_point(self, ann_id: str, point, reach: float = 3.0) -> dict:
        sheet, ann = self.find(ann_id)
        hit = self.snap(sheet, *point, reach)
        if hit is None or hit[0].id != ann["view"]:
            raise DrawingError("Click an end, midpoint or centre in the same view as the ordinate zero.")
        q = list(hit[1][:2])
        axis = 0 if ann["axis"] == "x" else 1
        if any(abs(p[axis] - q[axis]) < 1e-9 for p in [ann["origin"], *ann["points"]]):
            raise DrawingError("That value is already in the group.")
        self.change(lambda: ann["points"].append(q))
        return ann

    def add_centerline(self, sheet: Sheet, pick1, pick2, reach: float = 3.0) -> dict:
        """A centre line midway between two parallel straight edges (the sides of a hole or
        shaft seen from the side)."""
        from forgecad.drafting.model import nearest_line
        found = []
        for p in (pick1, pick2):
            hit = None
            for v in sheet.views:
                h = nearest_line(self.geoms[v.id], *to_view(v, *p), reach / v.scale)
                if h is not None:
                    hit = (v, h)
                    break
            if hit is None:
                raise DrawingError("Click on two parallel straight edges.")
            found.append(hit)
        (va, la), (vb, lb) = found
        if va.id != vb.id:
            raise DrawingError("Both edges must be in the same view.")
        d1 = (la[1][0] - la[0][0], la[1][1] - la[0][1])
        d2 = (lb[1][0] - lb[0][0], lb[1][1] - lb[0][1])
        if abs(d1[0] * d2[1] - d1[1] * d2[0]) > 1e-6 * math.hypot(*d1) * math.hypot(*d2):
            raise DrawingError("A centre line goes between parallel edges.")
        if la == lb:
            raise DrawingError("Click two different edges.")
        ann = {"id": new_id(), "type": "centerline", "view": va.id, "l1": [list(la[0]), list(la[1])],
               "l2": [list(lb[0]), list(lb[1])]}
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def set_view(self, view_id: str, **changes) -> None:
        _sheet, view = self.drawing.find_view(view_id)

        def run():
            if "scale" in changes:
                s = float(changes["scale"])
                if not s > 0:
                    raise DrawingError("The scale must be greater than zero.")
                g = self.geoms[view.id]
                cx, cy = to_paper(view, (g.bounds[0] + g.bounds[2]) / 2, (g.bounds[1] + g.bounds[3]) / 2)
                view.scale = s
                view.origin = [cx - (g.bounds[0] + g.bounds[2]) / 2 * s, cy - (g.bounds[1] + g.bounds[3]) / 2 * s]
            if "move" in changes:
                dx, dy = changes["move"]
                view.origin = [view.origin[0] + dx, view.origin[1] + dy]
            for key in ("hidden", "label"):
                if key in changes:
                    setattr(view, key, changes[key])
        self.change(run)

    def delete_view(self, view_id: str) -> None:
        sheet, view = self.drawing.find_view(view_id)

        def run():
            gone = {view_id}
            for s in self.drawing.sheets:            # views made from it go with it
                for v in s.views:
                    if v.ref.get("parent") in gone:
                        gone.add(v.id)
            for s in self.drawing.sheets:
                s.views[:] = [v for v in s.views if v.id not in gone]
                s.annotations[:] = [a for a in s.annotations if a.get("view") not in gone]
        self.change(run)

    def delete_sheet(self, sheet: Sheet) -> None:
        if len(self.drawing.sheets) == 1:
            raise DrawingError("A drawing keeps at least one sheet.")
        self.change(lambda: self.drawing.sheets.remove(sheet))

    # ---- picking ------------------------------------------------------------------------
    def view_bounds_paper(self, view: View, pad: float = 0.0) -> tuple:
        b = self.geoms[view.id].bounds
        x0, y0 = to_paper(view, b[0], b[1])
        x1, y1 = to_paper(view, b[2], b[3])
        return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)

    def view_at(self, sheet: Sheet, px: float, py: float, pad: float = 5.0) -> View | None:
        for v in reversed(sheet.views):
            x0, y0, x1, y1 = self.view_bounds_paper(v, pad)
            if x0 <= px <= x1 and y0 <= py <= y1:
                return v
        return None

    def snap(self, sheet: Sheet, px: float, py: float, reach: float = 3.0):
        """(view, (x, y, kind) in view coordinates, paper point) of the nearest snap point
        within `reach` mm of paper, or None."""
        best = None
        for v in sheet.views:
            hit = nearest_point(self.geoms[v.id], *to_view(v, px, py), reach / v.scale)
            if hit is not None:
                ppt = to_paper(v, hit[0], hit[1])
                d = math.hypot(ppt[0] - px, ppt[1] - py)
                if best is None or d < best[3]:
                    best = (v, hit, ppt, d)
        return None if best is None else best[:3]

    def circle_at(self, sheet: Sheet, px: float, py: float, reach: float = 3.0):
        best = None
        for v in sheet.views:
            hit = nearest_circle(self.geoms[v.id], *to_view(v, px, py), reach / v.scale)
            if hit is not None:
                c = to_paper(v, hit[0], hit[1])
                d = abs(math.hypot(px - c[0], py - c[1]) - hit[2] * v.scale)
                if best is None or d < best[2]:
                    best = (v, hit, d)
        return None if best is None else best[:2]

    # ---- annotations ---------------------------------------------------------------------
    def add_dimension(self, sheet: Sheet, p1, p2, at, orient: str = "auto", reach: float = 3.0) -> dict:
        """Dimension between two snapped points of one orthographic view; `at` is where
        the dimension line (and text) goes. orient: auto, horizontal, vertical, aligned."""
        a, b = self.snap(sheet, *p1, reach), self.snap(sheet, *p2, reach)
        if a is None or b is None:
            raise DrawingError("Click on an end, midpoint or centre for both ends of the dimension.")
        if a[0].id != b[0].id:
            raise DrawingError("Both ends of a dimension must be in the same view.")
        view = a[0]
        if view.orient not in ORTHO:
            raise DrawingError("Dimension the front, top or side views: isometric lengths are foreshortened.")
        q1, q2 = (a[1][0], a[1][1]), (b[1][0], b[1][1])
        if math.hypot(q1[0] - q2[0], q1[1] - q2[1]) < 1e-9:
            raise DrawingError("The two ends are the same point.")
        if orient == "auto":
            (x1, y1), (x2, y2) = a[2], b[2]
            if min(x1, x2) - 1e-6 <= at[0] <= max(x1, x2) + 1e-6 and not min(y1, y2) <= at[1] <= max(y1, y2):
                orient = "horizontal"
            elif min(y1, y2) - 1e-6 <= at[1] <= max(y1, y2) + 1e-6 and not min(x1, x2) <= at[0] <= max(x1, x2):
                orient = "vertical"
            elif abs(x2 - x1) < 1e-6:
                orient = "vertical"
            elif abs(y2 - y1) < 1e-6:
                orient = "horizontal"
            else:
                orient = "aligned"
        if orient not in ("horizontal", "vertical", "aligned"):
            raise DrawingError("A dimension is horizontal, vertical or aligned.")
        from forgecad.drafting.model import edges_at
        g = self.geoms[view.id]
        ann = {"id": new_id(), "type": "linear", "view": view.id, "orient": orient,
               "p1": list(q1), "p2": list(q2), "at": list(to_view(view, *at)),
               "p1_edges": edges_at(g, *q1), "p2_edges": edges_at(g, *q2)}
        from forgecad.drafting.model import measure
        if measure(ann) < 1e-9:
            raise DrawingError(f"Those points have no {orient} distance between them.")
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def add_circle_note(self, sheet: Sheet, kind: str, pick, at, thread: str = "", reach: float = 3.0,
                        count_alike: bool = True) -> dict:
        """Radius, diameter or hole callout on the circle or arc nearest `pick`."""
        if kind not in ("radius", "diameter", "hole"):
            raise DrawingError("Choose radius, diameter or hole.")
        found = self.circle_at(sheet, *pick, reach)
        if found is None:
            raise DrawingError("Click on a circle or arc.")
        view, (cx, cy, r, full) = found
        if kind == "hole" and not full:
            raise DrawingError("A hole callout goes on a full circle (a hole seen end on).")
        ann = {"id": new_id(), "type": kind, "view": view.id, "center": [cx, cy], "r": r,
               "at": list(to_view(view, *at))}
        if kind == "hole":
            ann.update(self.hole_facts(view, cx, cy, r))
            if thread:
                ann["thread"] = thread
            if count_alike:
                same = [c for c in self.geoms[view.id].circles if c[3] and abs(c[2] - r) < 1e-6]
                ann["count"] = max(1, len(same))
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def callout_holes(self, sheet: Sheet) -> list:
        """One hole callout per hole size in each orthographic view of the sheet (holes
        seen end on), counted ("2X"), stacked in a column to the right of the view with
        leaders to the highest hole of each size; sizes already called out in that view
        are left alone."""
        from forgecad.drafting.model import label, text_height
        added = []

        def same(r1, r2):
            return abs(r1 - r2) <= 2e-3              # mm: one size, however the export rounded it

        def run():
            th = text_height(self.drawing, sheet)
            for view in sheet.views:
                if view.orient not in ORTHO:
                    continue
                g = self.geoms[view.id]
                have = [a["r"] for a in sheet.annotations
                        if a.get("view") == view.id and a["type"] in ("hole", "diameter")]
                outline = max(g.bounds[2] - g.bounds[0], g.bounds[3] - g.bounds[1])
                sizes: list = []                     # [[r, [(cx, cy, r), ...]], ...]
                for cx, cy, r, full in g.circles:
                    if not full or r >= 0.45 * outline:     # not the outline of a round part
                        continue
                    for entry in sizes:
                        if same(entry[0], r):
                            entry[1].append((cx, cy, r))
                            break
                    else:
                        sizes.append([r, [(cx, cy, r)]])
                x0, y0, x1, y1 = self.view_bounds_paper(view)
                column_y = y1
                new = []
                # smallest first: a stepped hole is called out once, at its through (smallest)
                # diameter, with its counterbores; its other circles are then passed over
                taken: list = []
                planned = []
                for r, circles in sorted(sizes, key=lambda e: e[0]):
                    if any(same(r, h) for h in have):
                        continue
                    free = [c for c in circles if not any(math.hypot(c[0] - t[0], c[1] - t[1]) < 1e-2 for t in taken)]
                    if not free:
                        continue
                    facts = self.hole_facts(view, *free[0])   # empty when not recognised: plain diameter
                    if facts.get("stages"):
                        centres = [(c[0], c[1]) for c in free]
                        taken += centres
                        # a plain callout already planned at these centres belongs to this hole
                        planned = [p for p in planned
                                   if not any(math.hypot(c[0] - t[0], c[1] - t[1]) < 1e-2 for c in p[1] for t in centres)]
                    planned.append((r, free, facts))
                for r, circles, facts in sorted(planned, key=lambda e: -max(c[1] for c in e[1])):
                    cx, cy, cr = max(circles, key=lambda c: (c[1], -c[0]))
                    ann = {"id": new_id(), "type": "hole", "view": view.id, "center": [cx, cy], "r": cr,
                           "count": len(circles), **facts}
                    pattern = _bolt_circle(circles)
                    if pattern:
                        from forgecad.drafting.model import fmt
                        ann["notes"] = list(ann.get("notes", [])) + \
                            [f"EQ SP ON Ø {fmt(self.drawing, 2 * pattern['radius'])} B.C."]
                    rows = label(self.drawing, ann)
                    width = max(len(t) for t in rows) * 0.62 * 0.75 * th
                    py = min(column_y, to_paper(view, cx, cy)[1] + 3 * th)
                    ann["at"] = list(to_view(view, x1 + 4 * th + width / 2, py))
                    column_y = py - (len(rows) + 1.2) * 1.6 * 0.75 * th
                    new.append(ann)
                sheet.annotations.extend(new)
                added.extend(new)
        self.change(run)
        return added

    def bill_of_materials(self) -> list:
        """Rows of the parts list: [{"item", "part", "qty", "material", "names"}], one per part
        file, numbered in assembly order."""
        rows: list = []
        for name, source, _shape, material in self.components:
            part = os.path.splitext(os.path.basename(source))[0]
            for r in rows:
                if r["source"] == source:
                    r["qty"] += 1
                    r["names"].append(name)
                    break
            else:
                rows.append({"item": len(rows) + 1, "part": part, "qty": 1, "material": material,
                             "source": source, "names": [name]})
        return rows

    def add_parts_list(self, sheet: Sheet, at=None) -> dict:
        """The parts list table (assemblies), above the title block unless placed."""
        if not self.components:
            raise DrawingError("A parts list needs a drawing of an assembly (.fcasm).")
        if any(a["type"] == "parts_list" for a in sheet.annotations):
            raise DrawingError("This sheet already has a parts list.")
        from forgecad.drafting.model import text_height, title_block_rect
        x, y, w, h = title_block_rect(self.drawing, sheet)
        clear = 1.4 * text_height(self.drawing, sheet)          # above the file-name line
        ann = {"id": new_id(), "type": "parts_list", "sheet_at": list(at) if at else [x, y + h + clear]}
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def balloon_parts(self, view_id: str) -> list:
        """One numbered balloon per part (matching the parts list), its leader on that part
        as seen in the view, the balloons set around the view."""
        if not self.components:
            raise DrawingError("Balloons for parts need a drawing of an assembly (.fcasm).")
        sheet, view = self.drawing.find_view(view_id)
        if view.kind != "standard":
            raise DrawingError("Balloon the parts in a front, top, side or isometric view.")
        rows = self.bill_of_materials()
        item_of = {name: r["item"] for r in rows for name in r["names"]}
        done_items = {str(a.get("text")) for a in sheet.annotations if a["type"] == "balloon" and a.get("view") == view_id}
        g = self.geoms[view.id]
        bx = (g.bounds[0] + g.bounds[2]) / 2
        by = (g.bounds[1] + g.bounds[3]) / 2
        reach = max(g.bounds[2] - g.bounds[0], g.bounds[3] - g.bounds[1]) / 2
        added = []

        def run():
            seen = set()
            for name, _source, shape, _m in self.components:
                item = item_of[name]
                if item in seen or str(item) in done_items:
                    continue
                seen.add(item)
                try:
                    visible, _hidden = self.kernel.projected_view([shape], view.orient)
                except (KernelError, ForgeCadError):
                    continue
                pts = view_geometry(visible, []).points
                if not pts:
                    continue
                # the part's own outline point nearest its middle, and a balloon out beyond it
                own = view_geometry(visible, []).bounds
                cx, cy = (own[0] + own[2]) / 2, (own[1] + own[3]) / 2
                px, py, _k = min(pts, key=lambda p: math.hypot(p[0] - cx, p[1] - cy))
                dx, dy = px - bx, py - by
                n = math.hypot(dx, dy) or 1.0
                ox, oy = bx + dx / n * (reach + 12.0 / view.scale), by + dy / n * (reach + 12.0 / view.scale)
                ann = {"id": new_id(), "type": "balloon", "sheet_at": list(to_paper(view, ox, oy)),
                       "text": str(item), "view": view.id, "leader_view_point": [px, py], "leader_free": True}
                sheet.annotations.append(ann)
                added.append(ann)
        self.change(run)
        return added

    def hole_facts(self, view: View, cx: float, cy: float, r: float) -> dict:
        """Depth, through and counterbore / countersink of the hole behind a circle,
        found on the 3D part (empty when it is not a hole, e.g. a boss end)."""
        toward, xd = (_v(c) for c in DRAWING_VIEWS[view.orient])
        yd = _cross(toward, xd)
        centre = [cx * xd[i] + cy * yd[i] for i in range(3)]
        big = 1e6
        lo = [centre[i] - (big if abs(toward[i]) > 0.5 else r + 0.5) for i in range(3)]
        hi = [centre[i] + (big if abs(toward[i]) > 0.5 else r + 0.5) for i in range(3)]
        rule = {"select": "cylinder", "radius": r, "radius_tol": 0.01, "within": lo + hi}
        for shape in self.shapes:
            try:
                found = self.kernel.find_feature(shape, rule)
            except (KernelError, ForgeCadError):
                continue
            if found.get("kind") != "hole":
                return {}
            info = found.get("info", {})
            facts = {"through": bool(info.get("through")), "depth": float(info.get("depth", 0.0) or 0.0)}
            if info.get("diameter"):
                facts["diameter"] = float(info["diameter"])     # the hole's own (through) diameter
            stages = []
            from forgecad.drafting.model import fmt
            for st in info.get("stages", []):
                if st.get("type") == "counterbore":
                    stages.append(f"⌴ Ø {fmt(self.drawing, st['diameter'])} ↧ {fmt(self.drawing, st['depth'])}")
                elif st.get("type") == "countersink":
                    ang = f" X {st['angle']:g}°" if "angle" in st else ""
                    stages.append(f"⌵ Ø {fmt(self.drawing, st['diameter'])}{ang}")
            if stages:
                facts["stages"] = stages
            return facts
        return {}

    def add_note(self, sheet: Sheet, text: str, at, leader=None, balloon: bool = False, reach: float = 3.0) -> dict:
        """A note (or numbered balloon) at `at` on paper, with an optional leader to a
        point of a view (snapped when near geometry)."""
        if not balloon and not str(text).strip():
            raise DrawingError("Type the note's text.")
        ann = {"id": new_id(), "type": "balloon" if balloon else "note", "sheet_at": list(at), "text": str(text)}
        if balloon and not str(text).strip():
            numbers = [int(a["text"]) for s in self.drawing.sheets for a in s.annotations
                       if a["type"] == "balloon" and str(a.get("text", "")).isdigit()]
            ann["text"] = str(max(numbers, default=0) + 1)
        if leader is not None:
            hit = self.snap(sheet, *leader, reach)
            view = hit[0] if hit else self.view_at(sheet, *leader)
            if view is not None:
                ann["view"] = view.id
                ann["leader_view_point"] = list(hit[1][:2]) if hit else list(to_view(view, *leader))
                ann["leader_free"] = hit is None
            else:
                ann["leader_paper"] = list(leader)
        self.change(lambda: sheet.annotations.append(ann))
        return ann

    def find(self, ann_id: str) -> tuple[Sheet, dict]:
        for s in self.drawing.sheets:
            for a in s.annotations:
                if a["id"] == ann_id:
                    return s, a
        raise DrawingError("That annotation is gone.")

    def move_annotation(self, ann_id: str, sheet_point) -> None:
        sheet, ann = self.find(ann_id)

        if ann["type"] in ("finish", "centerline"):
            raise DrawingError("This symbol stays on its edge: delete it and add it again to move it.")

        def run():
            if "sheet_at" in ann:
                ann["sheet_at"] = list(sheet_point)
            elif ann["type"] == "ordinate":     # dragging moves the row (or column) of values
                ann["level"] = float(sheet_point[1] if ann["axis"] == "x" else sheet_point[0])
            else:
                _s, view = self.drawing.find_view(ann["view"])
                ann["at"] = list(to_view(view, *sheet_point))
        self.change(run)

    def edit_fcf(self, ann_id: str, symbol: str, tolerance, diameter: bool = False, modifier: str = "",
                 datums=()) -> dict:
        """Change a geometric tolerance frame in place (same checks as adding one)."""
        from forgecad.drafting.model import GDT, GDT_NEEDS_DATUM
        sheet, ann = self.find(ann_id)
        if ann["type"] != "fcf":
            raise DrawingError("That is not a geometric tolerance frame.")
        if symbol not in GDT:
            raise DrawingError("Choose a tolerance type: " + ", ".join(GDT.values()) + ".")
        text = str(tolerance).strip()
        try:
            if float(text) <= 0:
                raise ValueError
        except ValueError:
            raise DrawingError("The tolerance is a positive number, e.g. .005 or 0.1.") from None
        datums = [str(d).strip().upper() for d in datums if str(d).strip()]
        if symbol in GDT_NEEDS_DATUM and not datums:
            raise DrawingError(f"{GDT[symbol]} is measured from a datum: name at least one (A, B, C).")
        if modifier not in ("", "M", "L"):
            raise DrawingError("The material modifier is M (maximum), L (least) or none.")
        self.change(lambda: ann.update(symbol=symbol, tol=text, dia=bool(diameter), mod=modifier,
                                       datums=datums[:3], override=None))
        return ann

    def edit_annotation(self, ann_id: str, **changes) -> None:
        sheet, ann = self.find(ann_id)
        allowed = {"text", "override", "thread", "notes", "count", "through", "depth", "removal"}
        bad = set(changes) - allowed
        if bad:
            raise DrawingError(f"Cannot change {', '.join(sorted(bad))} here.")
        self.change(lambda: ann.update(changes))

    def delete_annotation(self, ann_id: str) -> None:
        sheet, ann = self.find(ann_id)
        self.change(lambda: sheet.annotations.remove(ann))

    def set_title(self, **fields) -> None:
        t = self.drawing.title
        bad = [k for k in fields if k not in t.__dataclass_fields__]
        if bad:
            raise DrawingError(f"Unknown title block field {', '.join(bad)}.")
        self.change(lambda: [setattr(t, k, v) for k, v in fields.items()])

    def set_style(self, **fields) -> None:
        st = self.drawing.style
        if "units" in fields and fields["units"] not in ("inch", "mm"):
            raise DrawingError("Units are inch or mm.")
        if "decimals" in fields and not 0 <= int(fields["decimals"]) <= 6:
            raise DrawingError("Use 0 to 6 decimal places.")
        self.change(lambda: [setattr(st, k, v) for k, v in fields.items() if k in st.__dataclass_fields__])

    def set_sheet_size(self, sheet: Sheet, size: str) -> None:
        from forgecad.drafting.model import SHEETS
        if size not in SHEETS:
            raise DrawingError(f"Unknown sheet size '{size}'.")
        self.change(lambda: setattr(sheet, "size", size))


def _material_of(path: str) -> str:
    """The material saved in a ForgeCAD part file ('' for other formats)."""
    if not path.lower().endswith(".fcad"):
        return ""
    try:
        from forgecad.document.persistence import load_document
        document, _saved = load_document(path)
    except ForgeCadError:
        return ""
    from forgecad.core.materials import DEFAULT_MATERIAL
    return document.properties.get("material", DEFAULT_MATERIAL)


def _v(t):
    n = math.sqrt(sum(c * c for c in t))
    return [c / n for c in t]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def drawing_for_part(kernel: GeometryKernel, part_path: str, drawing_path: str = "", units: str = "inch",
                     orients=("front", "top", "right", "iso"), layout: str = "separate", size: str = "D",
                     shapes=None, material: str = "") -> DraftSession:
    """A new drawing of a part with its views generated."""
    session = DraftSession(kernel, new_drawing(part_path, drawing_path, units), shapes, material)
    session.generate(list(orients), layout, size)
    session._undo.clear()
    return session


def _bolt_circle(circles):
    """The bolt circle (3 or more holes, equally spaced) that these view circles make, or None."""
    if len(circles) < 3:
        return None
    from forgecad.core.hole_patterns import classify
    holes = [{"diameter": 2 * c[2], "entry": (c[0], c[1], 0.0), "direction": (0.0, 0.0, 1.0), "through": True}
             for c in circles]
    p = classify(holes, list(range(len(holes))))
    return p if p["pattern"] == "circle" and p["equal"] else None
