# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""The geometry kernel interface.

Everything above this layer (features, documents, commands, exchange, UI)
depends only on this abstract class and on kernel/types.py. The OCCT
implementation lives in occt_kernel.py; tests of the upper layers use a
small analytic stand-in.

Contract for every method that returns a Shape: it either returns a shape the
kernel believes is correct, or raises KernelError. It never returns a shape it
knows to be wrong.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

import math

from forgecad.core.errors import KernelError
from forgecad.kernel.types import Plane, Pt2, Region, Shape, ShapeDiagnosis, ShapeSignature


EDGE_SELECTORS = """Edge selectors (plain data, also used by commands):
  {"select": "all"}                          every edge
  {"select": "parallel", "axis": "Z"}        straight edges parallel to X, Y or Z
  {"select": "at", "axis": "Z", "value": 10} edges lying entirely at Z = 10 (or X / Y)
  {"select": "circular"}                     circles and circular arcs (e.g. hole rims)
Selectors can be narrowed with "within": [xmin, ymin, zmin, xmax, ymax, zmax]."""


ROUND_MODES = {False: ("", "variable"), True: ("", "two_distances", "distance_angle")}


def check_round_mode(chamfer: bool, mode: str, size: float, size2: float) -> None:
    """Fillet modes: "" (constant radius `size`), "variable" (radius `size` at the edge's
    start to `size2` at its end). Chamfer modes: "" (equal distances), "two_distances"
    (`size` on the first face, `size2` on the other), "distance_angle" (`size` and an
    angle of `size2` degrees)."""
    what = "chamfer" if chamfer else "fillet"
    if mode not in ROUND_MODES[bool(chamfer)]:
        raise KernelError(f"Unknown {what} mode '{mode}'.")
    if not size > 0:
        raise KernelError("The size must be greater than zero.")
    if mode == "distance_angle":
        if not 0 < size2 < 90:
            raise KernelError("The chamfer angle must be between 0 and 90 degrees.")
    elif mode and not size2 > 0:
        raise KernelError("The second size must be greater than zero.")


# Drawing views: (direction toward the viewer, view x axis); the view's y axis is
# direction x xaxis. Third-angle naming: front looks along +Y, top down -Z, right along -X.
DRAWING_VIEWS = {
    "front": ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0)),
    "back": ((0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)),
    "top": ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    "bottom": ((0.0, 0.0, -1.0), (1.0, 0.0, 0.0)),
    "right": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "left": ((-1.0, 0.0, 0.0), (0.0, -1.0, 0.0)),
    "iso": ((1.0, -1.0, 1.0), (1.0, 1.0, 0.0)),
}


def check_edge_selector(edges: dict) -> None:
    if isinstance(edges, dict) and isinstance(edges.get("any"), list) and edges["any"]:
        for sub in edges["any"]:
            check_edge_selector(sub)
        return
    if not isinstance(edges, dict) or edges.get("select") not in ("all", "parallel", "at", "circular"):
        raise KernelError("Choose edges with a selector: all, parallel, at or circular.")
    if edges["select"] in ("parallel", "at") and edges.get("axis") not in ("X", "Y", "Z"):
        raise KernelError("The edge selector needs an axis: X, Y or Z.")
    if edges["select"] == "at":
        value = edges.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise KernelError("The 'at' edge selector needs a numeric value.")
    within = edges.get("within")
    if within is not None and (not isinstance(within, (list, tuple)) or len(within) != 6):
        raise KernelError("'within' must be [xmin, ymin, zmin, xmax, ymax, zmax].")


def edge_matches(edges: dict, kind: str, direction, bbox) -> bool:
    """Shared selector logic. kind: "line" | "circle" | "other"; direction: unit vector
    for lines; bbox: (xmin, ymin, zmin, xmax, ymax, zmax) of the edge."""
    if "any" in edges:
        return any(edge_matches(sub, kind, direction, bbox) for sub in edges["any"])
    tol = 1e-6
    within = edges.get("within")
    if within is not None and not all(within[i] - tol <= bbox[i] and bbox[i + 3] <= within[i + 3] + tol
                                      for i in range(3)):
        return False
    select = edges["select"]
    if select == "all":
        return True
    if select == "circular":
        return kind == "circle"
    axis = "XYZ".index(edges["axis"])
    if select == "parallel":
        return kind == "line" and abs(abs(direction[axis]) - 1.0) < 1e-9
    value = float(edges["value"])
    return abs(bbox[axis] - value) < tol and abs(bbox[axis + 3] - value) < tol


FACE_SELECTORS = """Face selectors (plain data; the "related faces" idea as rules):
  {"select": "plane", "normal": "Z", "value": 10}   flat faces facing +/-Z lying at Z = 10
                                                     (all coplanar faces at once)
  {"select": "plane", "normal": "Z"}                 every flat face facing +/-Z
  {"select": "cylinder", "radius": 3.3}              cylindrical faces of that radius
                                                     ("radius_tol": 0.01 to allow for loose imports)
                                                     (every hole/boss of that size)
  {"select": "cylinder"}                             every cylindrical face
  {"select": "cylinder", "axis": "Z"}                cylinders whose axis is parallel to Z
  {"select": "cone", "angle": 45}                    conical faces with that half-angle (degrees),
                                                     e.g. a 90-degree countersink; "axis" works too
  {"select": "torus", "radius": 2}                   toroidal faces with that tube radius
                                                     (fillets around round edges); "axis" works too
Optional "within": [xmin, ymin, zmin, xmax, ymax, zmax] narrows any rule.
{"any": [rule, rule, ...]} matches faces matching any of the rules (multi-selection)."""


LIVE_RULES = {"coplanar": "Coplanar faces move together",
              "equal_radius": "Equal holes and bosses change together",
              "concentric": "Faces on one axis move together (stretch / move)",
              "symmetric": "Mirror-image faces follow (push/pull, dimensions)"}
# which rules mean something for which edit: offsets (push/pull) keep axes anyway, so
# "concentric" is for moves; a mirror twin of a moved face would have to move the other way
RULES_FOR = {"offset": ("coplanar", "equal_radius", "symmetric"), "move": ("coplanar", "concentric")}
_RELATION = {"coplanar": "coplanar", "equal_radius": "equal_radius", "concentric": "coaxial",
             "symmetric": "symmetric"}


def check_live_rules(rules) -> list[str]:
    if rules is None:
        return []
    if not isinstance(rules, (list, tuple)) or any(r not in LIVE_RULES for r in rules):
        raise KernelError("Live rules are: " + ", ".join(LIVE_RULES) + ".")
    return [r for r in LIVE_RULES if r in rules]


def check_face_selector(faces: dict) -> None:
    if isinstance(faces, dict) and isinstance(faces.get("any"), list) and faces["any"]:
        for sub in faces["any"]:
            check_face_selector(sub)
        return
    if not isinstance(faces, dict) or faces.get("select") not in ("plane", "cylinder", "cone", "torus"):
        raise KernelError("Choose faces with a rule: plane, cylinder, cone or torus.")
    if faces["select"] == "plane":
        n = faces.get("normal")
        vec_ok = (isinstance(n, (list, tuple)) and len(n) == 3 and all(isinstance(v, (int, float)) for v in n)
                  and math.hypot(*n) > 1e-9)
        if n not in ("X", "Y", "Z") and not vec_ok:
            raise KernelError("The plane face rule needs a normal: X, Y, Z or [x, y, z].")
    for key in ("value", "radius", "angle"):
        v = faces.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)):
            raise KernelError(f"'{key}' must be a number.")
    if faces.get("axis") not in (None, "X", "Y", "Z"):
        raise KernelError("The axis must be X, Y or Z.")
    within = faces.get("within")
    if within is not None and (not isinstance(within, (list, tuple)) or len(within) != 6):
        raise KernelError("'within' must be [xmin, ymin, zmin, xmax, ymax, zmax].")


def face_matches(faces: dict, kind: str, direction, radius: float, bbox, angle: float = 0.0) -> bool:
    """kind "plane" (direction = unit normal) | "cylinder" (direction = unit axis,
    radius) | "cone" (axis, half-angle in degrees) | "torus" (axis, tube radius) |
    "other"; bbox of the face."""
    if "any" in faces:
        return any(face_matches(sub, kind, direction, radius, bbox, angle) for sub in faces["any"])
    tol = 1e-6
    within = faces.get("within")
    if within is not None and not all(within[i] - tol <= bbox[i] and bbox[i + 3] <= within[i + 3] + tol
                                      for i in range(3)):
        return False
    if faces["select"] != kind:
        return False
    if kind == "plane":
        n = faces["normal"]
        if isinstance(n, str):
            axis = "XYZ".index(n)
            if abs(abs(direction[axis]) - 1.0) > 1e-9:
                return False
            value = faces.get("value")
            return value is None or (abs(bbox[axis] - value) < tol and abs(bbox[axis + 3] - value) < tol)
        length = math.hypot(*n)
        dot = sum(a * b for a, b in zip(direction, n)) / length
        return abs(abs(dot) - 1.0) < 1e-9
    if faces.get("radius") is not None and abs(radius - float(faces["radius"])) > float(faces.get("radius_tol", 1e-6)):
        return False
    if faces.get("angle") is not None and abs(angle - float(faces["angle"])) > 1e-6:
        return False
    if faces.get("axis") is not None:
        axis = "XYZ".index(faces["axis"])
        return abs(abs(direction[axis]) - 1.0) < 1e-9
    return True


def check_revolve_input(regions: Sequence[Region], axis_point: Pt2, axis_dir: Pt2, angle_deg: float) -> None:
    """Shared validation: profile present, sensible angle, all on one side of the axis."""
    if not regions:
        raise KernelError("Nothing to revolve: the profile has no closed regions.")
    if not (isinstance(angle_deg, (int, float)) and 0.0 < angle_deg <= 360.0):
        raise KernelError("The revolve angle must be more than 0 and at most 360 degrees.")
    n = math.hypot(*axis_dir)
    if n < 1e-12:
        raise KernelError("The revolve axis has no direction.")
    d = (axis_dir[0] / n, axis_dir[1] / n)
    sides = set()
    for region in regions:
        for p in region.boundary_points():
            side = d[0] * (p[1] - axis_point[1]) - d[1] * (p[0] - axis_point[0])
            if abs(side) > 1e-7:
                sides.add(side > 0)
    if len(sides) > 1:
        raise KernelError("The profile crosses the revolve axis. It must lie entirely on one side "
                          "(touching the axis is fine).")


def revolve_volume(regions: Sequence[Region], axis_point: Pt2, unit_dir: Pt2, angle_rad: float) -> float:
    """Pappus: volume = area x distance of centroid from the axis x angle."""
    total = 0.0
    for region in regions:
        c = region.centroid
        dist = abs(unit_dir[0] * (c[1] - axis_point[1]) - unit_dir[1] * (c[0] - axis_point[0]))
        total += region.area * dist * angle_rad
    return total


class GeometryKernel(ABC):
    name: str = "abstract"

    @abstractmethod
    def version(self) -> str: ...

    # --- construction -----------------------------------------------------
    @abstractmethod
    def extrude(self, plane: Plane, regions: Sequence[Region], start: float, length: float) -> Shape:
        """Sweep the regions along the plane normal.

        The profile is placed at `start` (signed offset along the normal) and
        swept `length` (> 0) in the +normal direction. Must verify the result.
        """

    @abstractmethod
    def rib(self, shape: Shape, plane: Plane, segments: Sequence, thickness: float) -> Shape:
        """A rib: the open chain of `segments` (sketch coordinates on `plane`) is grown
        in its plane until it meets the body, `thickness` thick and centred on the
        plane, and joined to the body. Verified: the volume added equals the thickness
        times the area the rib adds to the body's section in the plane."""

    @abstractmethod
    def revolve(self, plane: Plane, regions: Sequence[Region], axis_point: Pt2, axis_dir: Pt2,
                angle_deg: float) -> Shape:
        """Revolve the regions about an axis lying in the sketch plane (sketch
        coordinates), counter-clockwise about axis_dir by angle_deg (0 < a <= 360).
        The regions must lie on one side of the axis. Must verify the result."""

    @abstractmethod
    def boolean(self, operation: str, target: Shape, tools: Sequence[Shape]) -> Shape:
        """operation: "union" | "subtract" | "intersect". Must verify the result."""

    @abstractmethod
    def fillet(self, shape: Shape, edges: dict, radius: float, chamfer: bool = False,
               size2: float = 0.0, mode: str = "") -> tuple[Shape, int]:
        """Round (or chamfer, with `radius` as the chamfer distance) the edges chosen
        by `edges` (see EDGE_SELECTORS); `mode` and `size2` as in check_round_mode.
        Returns the shape and the number of edges."""

    @abstractmethod
    def push_pull(self, shape: Shape, faces: dict, distance: float) -> tuple[Shape, int]:
        """Move the selected faces along their outward normals by `distance`
        (positive adds material, negative removes it). Flat faces move as prisms;
        curved faces (cylinders, cones...) are offset along the surface, so a hole
        wall pulled by +1 makes the hole 1 mm smaller in radius. Returns (shape, face count)."""

    @abstractmethod
    def push_pull_up_to(self, shape: Shape, faces: dict, target: dict) -> tuple[Shape, int]:
        """Move the selected flat faces along their normals until they end on the
        `target` face (one face, flat or curved). A target ahead of the faces adds
        material; a flat target behind them (inside the body) removes it."""

    @abstractmethod
    def remove_faces(self, shape: Shape, faces: dict) -> tuple[Shape, int]:
        """Remove the selected faces and heal the gap (deletes holes, bosses,
        fillets...). Returns (shape, face count)."""

    @abstractmethod
    def shell(self, shape: Shape, faces: dict, thickness: float) -> tuple[Shape, int]:
        """Hollow a solid inward to wall `thickness`, leaving the selected faces open."""

    @abstractmethod
    def loft(self, sections: Sequence[tuple[Plane, "Loop"]], ruled: bool) -> Shape:
        """Solid through closed profiles in order (at least two)."""

    @abstractmethod
    def subshapes(self, shape: Shape, kind: str) -> list[Shape]:
        """The faces ("face") or edges ("edge") of a shape, in a stable order."""

    @abstractmethod
    def measure_report(self, items: Sequence[Shape], body: Shape | None = None) -> dict:
        """Rows describing picked faces, edges or points (what each is, its sizes, the
        hole it belongs to when `body` is given), totals for several items, and
        distance / angle / centre distance for two: {"items": [...], "summary": [...]}."""

    @abstractmethod
    def body_report(self, shape: Shape, density: float | None = None) -> dict:
        """Volume, surface area, centre of mass, size and mass (density in kg/m^3) of a body."""

    @abstractmethod
    def helical_sweep(self, plane: Plane, regions: Sequence[Region], axis_point: tuple, axis_dir: tuple,
                      pitch: float, turns: float, left: bool = False, taper: float = 0.0) -> Shape:
        """Wind each region (lying in a plane through the axis) along a helix about the
        axis: a coil, spring or thread form. Volume checked against Pappus for helices.
        `taper` (degrees, -60..60): a conical helix whose radius grows (or, negative,
        shrinks) along the axis: conical springs, tapered threads."""

    @abstractmethod
    def thread_hole(self, shape: Shape, face: dict, pitch: float, depth: float = 0.0, length: float = 0.0,
                    left: bool = False) -> Shape:
        """Cut a modeled thread (helical groove) into the bore of the round hole that the
        one face matched by `face` belongs to. depth 0 = ISO depth for the pitch, length
        0 = the whole bore."""

    @abstractmethod
    def thread_shaft(self, shape: Shape, face: dict, pitch: float, depth: float = 0.0, length: float = 0.0,
                     left: bool = False) -> Shape:
        """Cut a modeled external thread into the round shaft (boss, pin, screw shank) whose
        outside face is matched by `face`, starting at its free end. depth 0 = ISO external
        depth for the pitch, length 0 = the whole shaft."""

    @abstractmethod
    def related_faces(self, shape: Shape, face: dict) -> list[dict]:
        """Faces related to the one face matched by `face`: [{"id": "coplanar" |
        "parallel" | "equal_radius" | "coaxial" | "symmetric", "label", "count",
        "faces": face rule for the picked face together with the related ones}]."""

    @abstractmethod
    def live_faces(self, shape: Shape, faces: dict, rules: Sequence[str]) -> tuple[dict, int]:
        """Live rules: the face rule `faces` widened by the faces that must move with
        the ones it matches, now, on this shape. "coplanar": faces in the same plane
        (same outward side); "equal_radius": cylinders of the same radius and kind (hole
        or boss); "concentric": cylinders and cones on the same axis; "symmetric": the
        mirror image across the part's middle. Returns (rule, number of faces added);
        the rule is `faces` itself when nothing is added."""

    @abstractmethod
    def dimension_value(self, shape: Shape, kind: str, faces: Sequence[dict]) -> tuple[float, float]:
        """A dimension on the solid and how it responds to push/pull of its first face:
        (current value, change per mm of push/pull). kind "distance": two parallel
        flat faces (the first moves); "radius": one cylindrical face (a hole's radius
        falls as its wall is pulled in)."""

    @abstractmethod
    def drive_dimension(self, shape: Shape, kind: str, faces: Sequence[dict], value: float,
                        rules: Sequence[str] = ()) -> tuple[Shape, float]:
        """Push/pull the first face of the dimension (with live `rules`) until the
        dimension reads `value`; the result is measured again and refused unless it
        does. Returns (shape, value before)."""

    @abstractmethod
    def relate_faces(self, shape: Shape, kind: str, face: dict, to: dict, value: float = 0.0) -> Shape:
        """Make `face` keep a relationship with `to` (both rules on `shape`); `face` moves:
        "coplanar": a flat face moved into the plane of another facing the same way;
        "offset":   a flat face held `value` mm from a parallel one;
        "coaxial":  a hole moved so its axis is the axis of another round face.
        Checked afterwards; raises when the relationship cannot be made."""

    @abstractmethod
    def mate_geometry(self, shape: Shape, faces: dict) -> dict:
        """What an assembly mate holds on to: {"kind": "plane", "point", "normal"
        (out of the material)} or {"kind": "axis", "point", "dir", "radius"}.
        An edge rule (marked "entity": "edge", optionally "curve": "line"/"circle")
        gives {"kind": "line", "point", "dir", "end"} for a straight edge or
        {"kind": "axis", "point", "dir", "radius", "centre"} for a circular one."""

    @abstractmethod
    def true_geometry(self, shape: Shape, tolerance: float = 1e-3) -> tuple[Shape, dict]:
        """Spline faces and edges that are really planes, cylinders, cones, spheres,
        tori, lines or circles (as many IGES files store them) rebuilt as such:
        (shape, report with spline_faces, faces_converted, kinds, kept_as_splines).
        The shape comes back unchanged when nothing converts or the result cannot be
        vouched for (valid, same volume)."""

    @abstractmethod
    def edge_geometry(self, sub: Shape) -> dict:
        """A picked edge in its own position: {"kind": "line", "point", "end", "dir"}
        or {"kind": "circle", "centre", "normal", "radius"}; raises for other curves."""

    @abstractmethod
    def common_volume(self, a: Shape, b: Shape) -> float:
        """Volume two solids share (0 when they only touch): interference."""

    @abstractmethod
    def count_faces(self, shape: Shape, faces: dict) -> int:
        """How many faces of the shape the face rule matches."""

    @abstractmethod
    def face_hint(self, shape: Shape, faces: dict) -> dict | None:
        """What the first face the rule matches is like (kind, outward direction or
        axis, radius, centre, area), to find it again after an earlier change moved
        it; None when nothing matches."""

    @abstractmethod
    def refind_face(self, shape: Shape, hint: dict) -> dict:
        """A face rule for the face most like `hint` (same kind, direction and size,
        nearest centre). Raises when no face is like it."""

    @abstractmethod
    def equal_holes(self, shape: Shape, face: dict) -> list[dict]:
        """One face rule per hole whose wall has the same radius as the hole wall matched
        by `face` (that hole first), for editing them all alike."""

    @abstractmethod
    def holes(self, shape: Shape) -> list[dict]:
        """Every hole the body has (stepped holes once): "diameter", "entry" (on the axis at
        the opening), "direction" (into the material), "depth", "through", "kind", "face"
        (a rule for its main wall). See core/hole_patterns.py for grouping them."""

    @abstractmethod
    def edit_hole_pattern(self, shape: Shape, face: dict, changes: dict) -> tuple[Shape, dict]:
        """Respace or resize, in one rebuild, every hole of the pattern that the hole wall
        matched by `face` belongs to. changes: "radius" (bolt circle) and "rotate"
        (degrees), or "spacing" / "spacing2" (row, grid), and/or "diameter". Returns the
        shape and the pattern as found afterwards (checked against the changes)."""

    @abstractmethod
    def symmetric_faces(self, shape: Shape, face: dict) -> dict:
        """Face rule for the picked flat face (or two opposite faces) and its mirror
        counterpart across the nearest origin plane, for symmetric push/pull."""

    @abstractmethod
    def edit_cut(self, shape: Shape, face: dict, changes: dict) -> Shape:
        """Rebuild the straight-walled cut (square pocket, slot...) that the one face
        matched by `face` belongs to: "dx", "dy", "dz" move it, "grow" grows (or
        shrinks) every wall, "grow_length" / "grow_width" lengthen it at both ends
        along its longer / shorter side, "depth" sets a blind depth (0 keeps it, the
        whole thickness or more means through)."""

    @abstractmethod
    def resize_round(self, shape: Shape, face: dict, size: float, chamfer: bool = False,
                     second: float = 0.0, end_size: float = 0.0) -> Shape:
        """Resize the fillet (a whole chain of tangent fillets of one radius) or chamfer
        that the one face matched by `face` belongs to: new radius / leg `size`
        (0 = sharp edge), a chamfer's `second` leg (0 = same), a fillet's `end_size`
        for a variable radius (0 = constant)."""

    @abstractmethod
    def offset_contour(self, entities: list, distance: float, join: str = "round") -> list:
        """Offset one closed 2D contour (lines, arcs, circles as in exchange/dxf.py):
        positive distance grows the region it encloses, negative shrinks it. Joins
        "round" or "sharp". Returns the new contour(s) as 2D entities (several if a
        shrink splits it; empty if it vanishes)."""

    @abstractmethod
    def stretch(self, shape: Shape, faces: dict, move: dict, band: float = 0.0, continuity: str = "G1") -> Shape:
        """Move the selected faces as one rigid piece (move: dx, dy, dz in mm, then
        rx, ry, rz tilts in degrees about the selection's centre) while the faces
        joining them to the rest deform over a band beside them (`band` mm, 0 =
        automatic). Holes and other features beyond the band keep their place."""

    @abstractmethod
    def edit_hole(self, shape: Shape, face: dict, changes: dict) -> Shape:
        """Rebuild the hole that the one face matched by `face` belongs to, with
        `changes`: "diameter", "depth" (blind), "through" (bool), "head" ("none",
        {"type": "counterbore", "diameter", "depth"} or {"type": "countersink",
        "diameter", "angle"}). Missing keys keep the hole's current values."""

    @abstractmethod
    def flat_pattern(self, shape: Shape, face: dict, k_factor: float) -> dict:
        """Flat pattern of a bent sheet part, seen from the side of the one face
        matched by `face`: {"outline": 2D curves, "bends": [{"line", "angle",
        "inner_radius", "direction": "UP"|"DOWN", "allowance"}], "thickness",
        "k_factor", "area"}. Bends are unrolled at R_inner + K x T. Raises
        KernelError for parts that are not constant-thickness bent sheet."""

    @abstractmethod
    def find_feature(self, shape: Shape, face: dict) -> dict:
        """The hole or round boss that the one face matched by `face` belongs to:
        {"kind": "hole"|"boss", "faces": face rule for all of its faces, "count": n,
        "info": {...}} where a hole's info gives diameter, depth, through, bottom,
        kind (plain/counterbore/countersink), stages, entry point and direction.
        Raises KernelError when the face is not part of one (pockets, slots and
        partial rounds are deliberately not reported)."""

    @abstractmethod
    def selector_for(self, sub: Shape) -> tuple[str, dict]:
        """Turn one picked face or edge into ("face"|"edge", exact selector). The
        selector picks exactly that item and can be widened (drop "within")."""

    @abstractmethod
    def measure(self, items: Sequence[Shape]) -> dict:
        """Facts about picked items: one face (area, radius/normal), one edge (length,
        radius), or two items (minimum distance, angle between flat faces/lines)."""

    @abstractmethod
    def draft(self, shape: Shape, faces: dict, angle_deg: float, pull: str, neutral: float) -> tuple[Shape, int]:
        """Tilt the selected faces by angle_deg about a neutral plane (pull axis X/Y/Z at
        coordinate `neutral`). Positive angles make the part narrower along +pull."""

    @abstractmethod
    def export_step_named(self, parts: Sequence[tuple[str, Shape]], path: str, unit: str,
                          colours: Sequence | None = None) -> None:
        """STEP export keeping each body's name (XDE) and, where given, its colour
        (r, g, b in 0..1; None for none)."""

    @abstractmethod
    def step_appearance(self, path: str) -> list[tuple[str, tuple | None]]:
        """(name, colour or None) of each body in a STEP file, read through XDE."""

    @abstractmethod
    def step_parts(self, path: str) -> list[tuple[str, tuple | None, tuple]]:
        """(name, colour or None, bounding-box centre) of each solid in a STEP file, parts of
        assemblies included (placed), for importing them as separate bodies."""

    @abstractmethod
    def solids(self, shape: Shape) -> list[Shape]:
        """The separate solids of a shape (one for a single solid)."""

    @abstractmethod
    def sweep(self, profile_plane: Plane, region: Region, path_plane: Plane, path: Sequence) -> Shape:
        """Sweep a closed profile along a chain of segments (Seg) lying in path_plane."""

    @abstractmethod
    def section_curves(self, shape: Shape, plane: Plane) -> list[tuple]:
        """2D curves (see exchange/dxf.py tuples) where `plane` cuts the shape,
        in the plane's own coordinates."""

    @abstractmethod
    def projected_view(self, shapes: list[Shape], view: str) -> tuple[list[tuple], list[tuple]]:
        """Hidden-line projection of the shapes for a drawing view ("front", "top",
        "right", "iso"): (visible curves, hidden curves) as 2D tuples in the view plane.
        Front looks along +Y, top along -Z, right along -X (third-angle layout)."""

    @abstractmethod
    def section_view(self, shapes: list[Shape], toward, xdir, origin, steps=None) -> tuple[list, list, list]:
        """Section: cut by the plane through `origin` facing `toward` (toward the viewer),
        keep what is behind it and project that with view x axis `xdir`:
        (visible, hidden, loops), loops being the cut faces' outlines (2D polygons) to
        hatch. `projected_view` also takes a (toward, xdir) pair for any direction.
        steps (an offset section): [(depth, lo, hi)], each a cutting plane `depth` mm along
        `toward` from origin that applies between lo and hi along xdir (None = no limit)."""

    @abstractmethod
    def breakout_view(self, shapes: list[Shape], toward, xdir, cuts) -> tuple[list, list, list]:
        """A view (toward the viewer, view x axis) with broken-out sections. cuts:
        [(boundary, depth)], boundary a closed 2D polygon in the view's coordinates and
        depth the cutting plane's distance along `toward` from the origin; inside each
        boundary the material in front of that plane is cut away. Returns (visible,
        hidden, loops), loops being the cut faces' outlines to hatch. Raises when a
        cut removes nothing."""

    @abstractmethod
    def face_frame(self, shape: Shape, face: dict) -> Plane:
        """A sketch plane on the one flat face matched by `face` (any slope): origin at
        its centre, normal pointing out of the part, X along its longest straight edge."""

    @abstractmethod
    def reference_plane(self, shape: Shape | None, kind: str, params: dict) -> Plane:
        """A construction plane:
        "offset"  {face, distance}: parallel to a flat face, `distance` out from it;
        "angle"   {edge, face, angle}: through a straight edge, turned `angle` degrees
                  from the flat face the edge lies on;
        "tangent" {face, angle}: touching a cylinder along the line `angle` degrees
                  round it (0 = toward +X, or +Y for an X axis);
        "mid"     {face, face2}: halfway between two parallel flat faces;
        "points"  {p1, p2, p3}: through three points (mm).
        Faces and edges are rules on `shape`."""

    @abstractmethod
    def point_of(self, sub: Shape) -> tuple[float, float, float]:
        """Coordinates of a picked vertex (or the middle of an edge or face)."""

    @abstractmethod
    def project_edges(self, shape: Shape, rules: Sequence[dict], plane: Plane) -> list[tuple]:
        """Edges of the body projected onto `plane` as 2D curves ("line", "arc",
        "circle", "poly"), from rules {"face": face rule} (its boundary) or
        {"edge": edge rule}. Circles become circles or arcs when they lie square to
        the view, otherwise polylines."""

    @abstractmethod
    def face_profile(self, face: Shape) -> tuple[Plane, list[tuple]]:
        """Outline of a flat face as 2D curves, seen from outside the part."""

    @abstractmethod
    def transform(self, shape: Shape, kind: str, params: dict) -> Shape:
        """kind "translate" {dx, dy, dz} | "rotate" {axis: X/Y/Z, angle deg} |
        "mirror" {plane: XY/XZ/YZ, offset along its normal (default 0)} |
        "scale" {factor}, all about the origin; "rigid" {point, axis, angle deg, dx, dy, dz}:
        turn about the axis through the point, then move; "matrix" {rows: 3 rows of
        4 numbers, rotation then translation}."""

    @abstractmethod
    def plane_cut(self, shape: Shape, plane: str, offset: float, keep: str) -> Shape:
        """Cut with plane XY/XZ/YZ moved `offset` along its normal; keep "above" or "below"."""

    @abstractmethod
    def wireframe(self, plane: Plane, segments: Sequence[tuple[Pt2, Pt2]],
                  circles: Sequence[tuple[float, float, float]],
                  arcs: Sequence[tuple[Pt2, Pt2, Pt2]] = ()) -> Shape | None:
        """Display geometry for a sketch (not a solid). None if there is nothing.
        Arcs are (centre, start, end), counter-clockwise."""

    @abstractmethod
    def compound(self, shapes: Sequence[Shape]) -> Shape: ...

    # --- interrogation ----------------------------------------------------
    @abstractmethod
    def check(self, shape: Shape) -> list[str]:
        """Return a list of validity problems; empty means valid."""

    @abstractmethod
    def signature(self, shape: Shape) -> ShapeSignature: ...

    @abstractmethod
    def diagnose(self, shape: Shape) -> ShapeDiagnosis: ...

    @abstractmethod
    def heal(self, shape: Shape, tolerance: float) -> Shape:
        """Repair imported geometry: fix defects, sew loose faces within `tolerance`
        (mm), and turn closed shells into solids. May return the shape unchanged."""

    @abstractmethod
    def mesh_to_features(self, shape: Shape, tolerance: float = 0.01) -> tuple[Shape, list[str], list[str]]:
        """Rebuild the facet strips of a mesh-made solid (STL) as true cylindrical holes,
        bosses and rounds. Returns (shape, rebuilt, left as facets); each rebuild keeps
        the solid valid and its volume within the faceting error."""

    @abstractmethod
    def merge_faces(self, shape: Shape) -> tuple[Shape, int]:
        """Join faces that lie on one surface but are split (typical of imported STEP and of
        parts fused from pieces). Returns the new shape and how many faces went away; the
        shape is returned unchanged with 0 when nothing could be joined. Volume and area
        must be unchanged."""

    # --- persistence and exchange ----------------------------------------
    @abstractmethod
    def serialize(self, shape: Shape) -> str:
        """Lossless text form of a shape (used for imported, non-parametric bodies)."""

    @abstractmethod
    def deserialize(self, data: str) -> Shape: ...

    @abstractmethod
    def export_step(self, shape: Shape, path: str, unit: str) -> None: ...

    @abstractmethod
    def import_3dm(self, path: str) -> tuple[Shape, str]:
        """Read the surfaces and solids of a Rhino .3dm file (exact NURBS) in mm, with a
        note on the file's unit and anything skipped."""

    @abstractmethod
    def import_step(self, path: str) -> Shape:
        """Read a STEP file; the returned shape is in millimetres."""

    @abstractmethod
    def export_iges(self, shape: Shape, path: str, unit: str) -> None: ...

    @abstractmethod
    def import_iges(self, path: str) -> Shape:
        """Read an IGES file; the returned shape is in millimetres."""

    @abstractmethod
    def import_stl(self, path: str) -> Shape:
        """Read an STL mesh (mm) as B-rep: triangles sewn into shells/solids, with
        coplanar triangles merged into planar faces. Curved areas stay faceted."""

    @abstractmethod
    def export_stl(self, shape: Shape, path: str, linear_deflection: float,
                   angular_deflection: float) -> None:
        """Triangulate and write a binary STL in millimetres."""


def check_hole_changes(diameter: float, depth: float, through: bool, pass_length: float, changes: dict) -> dict:
    """Validate hole edits against the hole's current values; returns the keyword
    changes for the rebuild (diameter, depth, through, stages, end_stages)."""
    if not isinstance(changes, dict):
        raise KernelError("Hole changes must be given as named values.")
    unknown = set(changes) - {"diameter", "depth", "through", "head"}
    if unknown:
        raise KernelError(f"Unknown hole change(s): {', '.join(sorted(unknown))}.")
    d = float(changes.get("diameter") or diameter)
    if not math.isfinite(d) or d <= 0:
        raise KernelError("The hole diameter must be a positive number.")
    thru = bool(changes["through"]) if changes.get("through") is not None else through
    if thru:
        length = pass_length if not through else depth
    else:
        length = float(changes.get("depth") or (depth if not through else 0.0))
        if not math.isfinite(length) or length <= 0:
            raise KernelError("Give the depth of the blind hole.")
        if length >= pass_length - 1e-3:
            raise KernelError(f"A blind hole must stop short of the far side ({pass_length:.3f} mm away).")
    kw = {"diameter": d, "depth": length, "through": thru}
    head = changes.get("head")
    if head is not None:
        if head == "none":
            kw["stages"] = []
        elif isinstance(head, dict) and head.get("type") == "counterbore":
            hd, hdepth = float(head.get("diameter", 0)), float(head.get("depth", 0))
            if hd <= d + 1e-3:
                raise KernelError("The counterbore must be wider than the hole.")
            if not 0 < hdepth < length - 1e-3:
                raise KernelError("The counterbore depth must be more than 0 and less than the hole's depth.")
            kw["stages"] = [{"type": "counterbore", "diameter": hd, "depth": hdepth}]
        elif isinstance(head, dict) and head.get("type") == "countersink":
            hd, angle = float(head.get("diameter", 0)), float(head.get("angle", 90))
            if hd <= d + 1e-3:
                raise KernelError("The countersink must be wider than the hole.")
            if not 1 <= angle <= 179:
                raise KernelError("The countersink angle must be between 1 and 179 degrees.")
            height = (hd - d) / 2 / math.tan(math.radians(angle) / 2)
            if height >= length - 1e-3:
                raise KernelError("The countersink would be deeper than the hole.")
            kw["stages"] = [{"type": "countersink", "diameter": hd, "angle": angle, "depth": height}]
        else:
            raise KernelError('The hole head must be "none", a counterbore or a countersink.')
    return kw

