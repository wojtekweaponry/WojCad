# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Assemblies: part files placed relative to each other by mates.

An assembly (.fcasm, JSON) lists components and mates:

- a component is a part file (.fcad, .step/.stp or .stl, path relative to the
  assembly file), a name, a placement (rotation then move, 3 rows of 4
  numbers) and whether it is grounded (stays where it is);
- a mate ties a face or edge of one component to one of another, given as
  ForgeCAD face / edge rules in each part's own coordinates. Kinds:
    "mate"     two flat faces face each other, `offset` mm apart (0 = touching);
    "align"    two flat faces lie in one plane facing the same way (or `offset` apart);
    "axial"    two round faces or straight edges share a line (a pin in a hole);
    "connect"  a point (centre of a circular edge), line or flat face lies on a
               point, line or face of the other part;
    "parallel" two directions (flat faces, axes, straight edges) are parallel;
    "angle"    two directions are `offset` degrees apart;
    "turn"     a direction on the first part is one on the second turned by `offset`
               degrees about an axis of the second (signed, any number of turns:
               what gears and cranks need; the sense follows the axis's direction);
    "tangent"  a round face touches a flat or another round face from outside,
               `offset` mm clear;
    "center"   centred: the mid-plane between two faces of one part lies on the
               mid-plane between two faces of the other (or a face, axis or point
               of the first lies on it);
    "rigid"    the two parts keep their present relative position (locked).
  A mate with a distance or an angle may have limits (lowest, highest): a stop.
  Solving reports a mate past its limit; a motion study shows where it is reached.
  "Insert" (a pin or bolt into a hole) is an axial mate plus a mate of the
  shoulder face: two mates.

Placement is solved part by part, in the way the parts were put together:
grounded parts first, then each part whose mates reach parts already placed.
Couplings tie one mate's offset or angle to another's, so driving one moves both:
a gear pair (angle to angle by a ratio), rack and pinion or screw (angle to
distance) and a cam (a table of driver and follower values, interpolated).
They are applied before every solve.

Each part's turn and move are solved together (least squares from where it
was, so it moves as little as the mates allow). Every mate is then measured
again; mates that disagree are reported, not hidden.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field

import numpy as np

from forgecad.core.errors import ForgeCadError, KernelError
from forgecad.kernel.interface import GeometryKernel, check_edge_selector, check_face_selector
from forgecad.kernel.types import Shape

FORMAT = "forgecad-assembly"
VERSION = 1
TOL = 1e-6


class AssemblyError(ForgeCadError):
    pass


IDENTITY = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]


@dataclass
class Component:
    name: str
    source: str                                  # part file, relative to the assembly file
    placement: list = field(default_factory=lambda: [row[:] for row in IDENTITY])
    grounded: bool = False
    hidden: bool = False                         # left out of the view (still solved and checked)


@dataclass
class Mate:
    kind: str                                    # "mate" | "align" | "axial"
    a: str                                       # component that moves (if not yet placed)
    face_a: dict
    b: str
    face_b: dict
    offset: float = 0.0                          # mm; degrees for "angle"
    face_a2: dict | None = None                  # "center": the second face on each side
    face_b2: dict | None = None                  # "turn": the axis on b that a turns about
    relative: list | None = None                 # "rigid": placement of a in b's frame
    limits: list | None = None                   # [lowest, highest] the offset may be; None: free that side


@dataclass
class Assembly:
    components: list[Component] = field(default_factory=list)
    mates: list[Mate] = field(default_factory=list)
    path: str = ""
    explode: list = field(default_factory=list)  # steps: {"parts": [names], "move": [dx, dy, dz]}
    exploded: bool = False                       # show (and draw) the explode steps
    couplings: list = field(default_factory=list)
    # {"kind": gear | rack | screw | cam, "driver": mate index, "follower": mate index,
    #  "ratio": follower units per driver unit, "at": [driver, follower] values that go together}
    #  or, for a cam, "table": [[driver, follower]...] and "repeat": the driver's period or None

    def couple(self, kind: str, driver: int, follower: int, ratio: float | None = None, teeth=None,
               same_way: bool = False, diameter: float | None = None, lead: float | None = None,
               table=None) -> dict:
        """Tie mate `follower` to mate `driver` (indices into `mates`). gear: both are angles;
        `ratio` follower degrees per driver degree, or `teeth` (driver, follower), which turn
        opposite ways unless `same_way` (an internal gear or a belt). rack: an angle drives a
        distance by the pinion's pitch `diameter`. screw: an angle drives a distance by `lead`
        mm per turn (a negative diameter or lead runs the other way). cam: `table`
        [[driver, follower]...]; between points the follower is interpolated; a table that
        spans 360 degrees of an angle repeats every turn."""
        if kind not in COUPLINGS:
            raise AssemblyError("A coupling is one of: " + ", ".join(COUPLINGS) + ".")
        for i in (driver, follower):
            if not isinstance(i, int) or not 0 <= i < len(self.mates):
                raise AssemblyError("Choose the two mates to couple.")
        if driver == follower:
            raise AssemblyError("A coupling ties two different mates.")
        d, f = self.mates[driver], self.mates[follower]
        if any(c["follower"] == follower for c in self.couplings):
            raise AssemblyError(f"The {f.kind} mate between {f.a} and {f.b} already follows another mate.")
        seen, front = {follower}, [follower]
        while front:                                 # what the follower drives must not come back round
            nxt = [c["follower"] for c in self.couplings if c["driver"] in front]
            if driver in nxt:
                raise AssemblyError("Those mates already drive each other the other way round.")
            front = [i for i in nxt if i not in seen]
            seen.update(front)
        turning, sliding = ("angle", "turn"), ("mate", "align", "tangent", "center")
        if kind != "cam" and d.kind not in turning:
            raise AssemblyError(f"A {kind} coupling is driven by an angle or turn mate.")
        if kind == "gear" and f.kind not in turning:
            raise AssemblyError("A gear coupling drives an angle or turn mate.")
        if kind in ("rack", "screw") and f.kind not in sliding:
            raise AssemblyError(f"A {kind} coupling drives a mate with a distance: mate, align, tangent or center.")
        if kind == "cam":
            if d.kind not in turning + sliding or f.kind not in turning + sliding:
                raise AssemblyError("A cam couples mates that have a distance or an angle.")
            try:
                points = sorted([float(x), float(y)] for x, y in table)
            except (TypeError, ValueError):
                raise AssemblyError("A cam table is a list of driver and follower values.") from None
            if len(points) < 2 or not all(math.isfinite(v) for q in points for v in q):
                raise AssemblyError("A cam table needs at least two points.")
            if any(b[0] - a[0] < 1e-9 for a, b in zip(points, points[1:])):
                raise AssemblyError("Two points of the cam table have the same driver value.")
            span = points[-1][0] - points[0][0]
            repeat = 360.0 if d.kind in turning and abs(span - 360.0) < 1e-9 else None
            if repeat and abs(points[-1][1] - points[0][1]) > 1e-9:
                raise AssemblyError("A cam table over a full turn ends where it starts.")
            c = {"kind": "cam", "driver": driver, "follower": follower, "table": points, "repeat": repeat}
        else:
            if kind == "gear" and teeth is not None:
                try:
                    td, tf = (int(t) for t in teeth)
                except (TypeError, ValueError):
                    raise AssemblyError("Give the two tooth counts: driver, follower.") from None
                if td < 1 or tf < 1:
                    raise AssemblyError("A gear has at least one tooth.")
                ratio = (1.0 if same_way else -1.0) * td / tf
            elif kind == "rack" and diameter is not None:         # a negative diameter runs the rack the other way
                ratio = math.pi * float(diameter) / 360.0
            elif kind == "screw" and lead is not None:
                ratio = float(lead) / 360.0
            if ratio is None or not math.isfinite(float(ratio)) or float(ratio) == 0.0:
                raise AssemblyError({"gear": "A gear coupling needs a ratio or the two tooth counts.",
                                     "rack": "A rack coupling needs the pinion's pitch diameter.",
                                     "screw": "A screw coupling needs its lead (mm per turn)."}[kind])
            c = {"kind": kind, "driver": driver, "follower": follower, "ratio": float(ratio),
                 "at": [float(d.offset), float(f.offset)]}
        self.couplings.append(c)
        self.apply_couplings()
        return c

    def coupled_value(self, coupling: dict, value: float) -> float:
        """The follower's value for a driver value."""
        if coupling["kind"] != "cam":
            return coupling["at"][1] + coupling["ratio"] * (value - coupling["at"][0])
        pts = coupling["table"]
        if coupling.get("repeat"):
            value = pts[0][0] + (value - pts[0][0]) % coupling["repeat"]
        if value <= pts[0][0]:
            return pts[0][1]                         # before and after the table the follower dwells
        for a, b in zip(pts, pts[1:]):
            if value <= b[0]:
                return a[1] + (b[1] - a[1]) * (value - a[0]) / (b[0] - a[0])
        return pts[-1][1]

    def apply_couplings(self) -> list:
        """Set every follower from its driver (drivers first, so chains follow through);
        returns the mate indices that follow."""
        done, left = [], list(self.couplings)
        while left:
            ready = [c for c in left if not any(o["follower"] == c["driver"] for o in left)]
            if not ready:                            # a loop: refused when made, so a damaged file
                raise AssemblyError("The couplings drive each other in a circle.")
            for c in ready:
                self.mates[c["follower"]].offset = self.coupled_value(c, self.mates[c["driver"]].offset)
                done.append(c["follower"])
                left.remove(c)
        return done

    def set_limits(self, index: int, low: float | None = None, high: float | None = None) -> None:
        """How far a mate's distance or angle may go (a stop): motion studies and solving
        report where it is passed. Both None takes the limits off."""
        if not isinstance(index, int) or not 0 <= index < len(self.mates):
            raise AssemblyError("Choose the mate to limit.")
        m = self.mates[index]
        if m.kind not in LIMITABLE:
            raise AssemblyError(f"A {m.kind} mate has no distance or angle to limit.")
        for v in (low, high):
            if v is not None and not math.isfinite(float(v)):
                raise AssemblyError("A limit must be a number.")
        if low is not None and high is not None and float(low) > float(high):
            raise AssemblyError("The lowest value is above the highest.")
        m.limits = None if low is None and high is None else [None if low is None else float(low),
                                                              None if high is None else float(high)]

    def limit_problems(self) -> list[str]:
        """One sentence for every mate whose value is past a limit."""
        out = []
        for m in self.mates:
            if not m.limits:
                continue
            low, high = m.limits
            unit = "°" if m.kind in ("angle", "turn") else " mm"
            if low is not None and m.offset < low - 1e-9:
                out.append(f"The {m.kind} mate between {m.a} and {m.b} is at {m.offset:g}{unit}, below its limit "
                           f"of {low:g}{unit}.")
            elif high is not None and m.offset > high + 1e-9:
                out.append(f"The {m.kind} mate between {m.a} and {m.b} is at {m.offset:g}{unit}, above its limit "
                           f"of {high:g}{unit}.")
        return out

    def remove_mate(self, index: int) -> tuple:
        """Take a mate out with the couplings that use it; returns (mate, couplings before)
        so the caller can put them back with `restore_mate`."""
        before = [dict(c) for c in self.couplings]
        mate = self.mates.pop(index)
        kept = []
        for c in self.couplings:
            if index in (c["driver"], c["follower"]):
                continue
            c = dict(c)
            for key in ("driver", "follower"):
                if c[key] > index:
                    c[key] -= 1
            kept.append(c)
        self.couplings = kept
        return mate, before

    def restore_mate(self, index: int, mate, couplings: list) -> None:
        self.mates.insert(index, mate)
        self.couplings = couplings

    def explode_offset(self, name: str) -> list:
        """How far a component moves in the exploded view: the sum of the steps it is in."""
        total = [0.0, 0.0, 0.0]
        for step in self.explode:
            if name in step["parts"]:
                total = [t + float(m) for t, m in zip(total, step["move"])]
        return total

    def add_explode_step(self, parts: list, move) -> dict:
        names = {c.name for c in self.components}
        unknown = [p for p in parts if p not in names]
        if unknown or not parts:
            raise AssemblyError("Choose the parts to move: " + (", ".join(unknown) or "none chosen") + ".")
        move = [float(v) for v in move]
        if len(move) != 3 or not all(math.isfinite(v) for v in move) or not any(move):
            raise AssemblyError("An explode step moves the parts by a distance in X, Y and Z.")
        step = {"parts": list(parts), "move": move}
        self.explode.append(step)
        return step

    def component(self, name: str) -> Component:
        for c in self.components:
            if c.name == name:
                return c
        raise AssemblyError(f"There is no component called '{name}'.")

    def add(self, name: str, source: str, grounded: bool = False) -> Component:
        if any(c.name == name for c in self.components):
            raise AssemblyError(f"There is already a component called '{name}'.")
        comp = Component(name, source, grounded=grounded)
        self.components.append(comp)
        return comp

    def mate(self, kind: str, a: str, face_a: dict, b: str, face_b: dict, offset: float = 0.0,
             face_a2: dict | None = None, face_b2: dict | None = None, relative=None) -> Mate:
        if kind not in KINDS:
            raise AssemblyError("A mate is one of: " + ", ".join(KINDS) + ".")
        if a == b:
            raise AssemblyError("A mate ties two different components.")
        self.component(a), self.component(b)
        if kind == "rigid":
            if relative is None:
                raise AssemblyError("A rigid mate needs the parts' relative position.")
            relative = _check_placement(relative)
            face_a, face_b = {}, {}
        else:
            for rule in (face_a, face_b, face_a2, face_b2):
                if rule is not None:
                    check_reference(rule)
            if kind == "center" and face_b2 is None:
                raise AssemblyError("Centring needs two faces on the part it centres in.")
            if kind == "turn" and face_b2 is None:
                raise AssemblyError("A turn needs the axis it turns about, on the second part.")
        if not math.isfinite(float(offset)):
            raise AssemblyError("The mate offset must be a number.")
        m = Mate(kind, a, dict(face_a), b, dict(face_b), float(offset),
                 dict(face_a2) if face_a2 else None, dict(face_b2) if face_b2 else None, relative)
        self.mates.append(m)
        return m


KINDS = ("mate", "align", "axial", "connect", "parallel", "angle", "turn", "tangent", "center", "rigid")
COUPLINGS = ("gear", "rack", "screw", "cam")
LIMITABLE = ("mate", "align", "angle", "turn", "tangent", "center")


def check_reference(rule: dict) -> None:
    """A face rule, or an edge rule marked "entity": "edge"."""
    try:
        if isinstance(rule, dict) and rule.get("entity") == "edge":
            check_edge_selector({k: v for k, v in rule.items() if k not in ("entity", "curve")})
        else:
            check_face_selector(rule)
    except KernelError as exc:
        raise AssemblyError(str(exc)) from None


# ---- files -------------------------------------------------------------------------------------
def save_assembly(assembly: Assembly, path: str) -> None:
    data = {"format": FORMAT, "version": VERSION,
            "components": [vars(c) for c in assembly.components],
            "mates": [vars(m) for m in assembly.mates],
            "explode": assembly.explode, "exploded": assembly.exploded, "couplings": assembly.couplings}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)
    assembly.path = path


def load_assembly(path: str) -> Assembly:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise AssemblyError(f"'{os.path.basename(path)}' could not be read as an assembly ({exc}).") from None
    if data.get("format") != FORMAT:
        raise AssemblyError(f"'{os.path.basename(path)}' is not a ForgeCAD assembly.")
    asm = Assembly(path=path)
    for c in data.get("components", []):
        comp = asm.add(c["name"], c["source"], bool(c.get("grounded", False)))
        comp.placement = _check_placement(c.get("placement", IDENTITY))
        comp.hidden = bool(c.get("hidden", False))
    for m in data.get("mates", []):
        asm.mate(m["kind"], m["a"], m.get("face_a", {}), m["b"], m.get("face_b", {}), m.get("offset", 0.0),
                 m.get("face_a2"), m.get("face_b2"), m.get("relative"))
        if m.get("limits"):
            try:
                asm.set_limits(len(asm.mates) - 1, *m["limits"])
            except (TypeError, ValueError):
                raise AssemblyError(f"'{os.path.basename(path)}' has mate limits that cannot be read.") from None
    for step in data.get("explode", []):
        asm.add_explode_step(step.get("parts", []), step.get("move", [0, 0, 0]))
    asm.exploded = bool(data.get("exploded", False)) and bool(asm.explode)
    try:
        for c in data.get("couplings", []):
            if c.get("kind") == "cam":
                asm.couple("cam", int(c["driver"]), int(c["follower"]), table=c["table"])
            else:
                made = asm.couple(c.get("kind"), int(c["driver"]), int(c["follower"]), ratio=float(c["ratio"]))
                made["at"] = [float(v) for v in c["at"]]
        asm.apply_couplings()
    except (KeyError, TypeError, ValueError) as exc:
        raise AssemblyError(f"'{os.path.basename(path)}' has a coupling that cannot be read ({exc}).") from None
    return asm


def auto_explode(assembly: Assembly, kernel: GeometryKernel, placed: dict, axis: str = "Z",
                 gap: float = 0.0) -> list:
    """Explode steps that spread the parts along an axis in the order they sit on it: the
    grounded part stays, each part beyond it moves out by the room the ones before it take
    (plus `gap`), so nothing overlaps along that axis. Replaces any steps there were."""
    i = "XYZ".index(axis.upper())
    boxes = {name: kernel.signature(shape).bbox for name, shape in placed.items()}
    ground = next((c.name for c in assembly.components if c.grounded), assembly.components[0].name)
    g0, g1 = boxes[ground][i], boxes[ground][i + 3]
    gap = gap or 0.25 * max(b[i + 3] - b[i] for b in boxes.values())
    steps = []
    for side in (1, -1):
        names = [n for n in boxes if n != ground and side * ((boxes[n][i] + boxes[n][i + 3]) / 2 -
                                                             (g0 + g1) / 2) > 0]
        names.sort(key=lambda n: side * (boxes[n][i] + boxes[n][i + 3]))
        edge = g1 if side > 0 else g0                  # where the room so far ends
        for n in names:
            lo, hi = boxes[n][i], boxes[n][i + 3]
            near = lo if side > 0 else hi
            need = side * (edge + side * gap - near)
            move = round(max(0.0, need), 6)            # bounding boxes carry tiny tolerances
            if move > 0:
                vec = [0.0, 0.0, 0.0]
                vec[i] = side * move
                steps.append({"parts": [n], "move": vec})
            edge = (hi + move) if side > 0 else (lo - move)
    assembly.explode = steps
    assembly.exploded = bool(steps)
    return steps


def _check_placement(rows) -> list:
    try:
        m = np.array(rows, dtype=float)
    except (TypeError, ValueError):
        raise AssemblyError("A placement is 3 rows of 4 numbers.") from None
    if m.shape != (3, 4) or not np.all(np.isfinite(m)):
        raise AssemblyError("A placement is 3 rows of 4 numbers.")
    r = m[:, :3]
    if np.abs(r @ r.T - np.eye(3)).max() > 1e-6 or abs(np.linalg.det(r) - 1.0) > 1e-6:
        raise AssemblyError("A placement's turn must be a pure rotation.")
    return m.tolist()


# ---- parts ------------------------------------------------------------------------------------
def load_parts(assembly: Assembly, kernel: GeometryKernel) -> dict[str, Shape]:
    """Each component's solid, in its own part coordinates."""
    base = os.path.dirname(os.path.abspath(assembly.path)) if assembly.path else os.getcwd()
    cache: dict[str, Shape] = {}
    out = {}
    for comp in assembly.components:
        path = comp.source if os.path.isabs(comp.source) else os.path.join(base, comp.source)
        if path not in cache:
            cache[path] = _read_part(kernel, path)
        out[comp.name] = cache[path]
    return out


def _read_part(kernel: GeometryKernel, path: str) -> Shape:
    if not os.path.isfile(path):
        raise AssemblyError(f"The part file '{path}' is missing.")
    if path.lower().endswith(".fcad"):
        from forgecad.document.session import Session
        session = Session.open(path, kernel)
        bodies = session.document.valid_bodies()
        if not bodies:
            raise AssemblyError(f"'{os.path.basename(path)}' has no valid body.")
        return bodies[0].result if len(bodies) == 1 else kernel.compound([b.result for b in bodies])
    from forgecad.exchange.importer import import_geometry
    shape, _report = import_geometry(kernel, path)
    return shape


# ---- solving ---------------------------------------------------------------------------------
def _apply(m: np.ndarray, p) -> np.ndarray:
    return m[:, :3] @ np.asarray(p, float) + m[:, 3]


def _turn(m: np.ndarray, d) -> np.ndarray:
    return m[:, :3] @ np.asarray(d, float)


def _rotation_between(u, v) -> np.ndarray:
    """The smallest rotation taking unit u to unit v."""
    u, v = np.asarray(u, float), np.asarray(v, float)
    c = float(np.clip(u @ v, -1.0, 1.0))
    axis = np.cross(u, v)
    s = np.linalg.norm(axis)
    if s < 1e-12:
        if c > 0:
            return np.eye(3)
        # half a turn about any axis square to u
        helper = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(u, helper)
        axis /= np.linalg.norm(axis)
        return 2 * np.outer(axis, axis) - np.eye(3)
    return _about(axis / s, math.atan2(s, c))


def _about(axis, angle) -> np.ndarray:
    k = np.asarray(axis, float)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(angle) * K + (1 - math.cos(angle)) * (K @ K)


def _world(geom: dict, m: np.ndarray) -> dict:
    out = dict(geom)
    for key in ("point", "centre", "end"):
        if key in geom:
            out[key] = _apply(m, geom[key])
    for key in ("normal", "dir", "about"):
        if key in geom:
            out[key] = _turn(m, geom[key])
    return out


def _midplane(g1: dict, g2: dict) -> dict:
    if g1["kind"] != "plane" or g2["kind"] != "plane":
        raise AssemblyError("Centring uses two flat faces on each side.")
    n1, n2 = np.asarray(g1["normal"], float), np.asarray(g2["normal"], float)
    if abs(abs(n1 @ n2) - 1) > 1e-6:
        raise AssemblyError("The two faces for centring must be parallel.")
    p1, p2 = np.asarray(g1["point"], float), np.asarray(g2["point"], float)
    mid = p1 + 0.5 * ((p2 - p1) @ n1) * n1           # halfway across, on the first face's normal
    return {"kind": "plane", "point": tuple(mid), "normal": tuple(n1)}


def _direction(g: dict):
    return np.asarray(g["normal"] if g["kind"] == "plane" else g["dir"], float)


def _as_connect(g: dict) -> str:
    if g["kind"] == "axis":
        return "point" if "centre" in g else "line"
    return g["kind"]


def _perp(d, v):
    d = d / np.linalg.norm(d)
    return v - (v @ d) * d


def _rows(kind: str, offset: float, P: dict, Q: dict) -> np.ndarray:
    """Residuals (all zero when the mate holds) for part geometry P against Q, both in
    assembly coordinates. Raises AssemblyError for references the kind cannot use."""
    p, q = np.asarray(P["point"], float), np.asarray(Q["point"], float)

    def need(ok, what):
        if not ok:
            raise AssemblyError(f"{kind.capitalize()} needs {what}.")
    if kind in ("mate", "align"):
        need(P["kind"] == "plane" and Q["kind"] == "plane", "two flat faces")
        nP, nQ = np.asarray(P["normal"], float), np.asarray(Q["normal"], float)
        turn = nP + nQ if kind == "mate" else nP - nQ
        return np.concatenate([turn, [nQ @ (p - q) - offset]])
    if kind == "axial":
        need(P["kind"] in ("axis", "line") and Q["kind"] in ("axis", "line"),
             "two round faces, circular edges or straight edges")
        dP, dQ = _direction(P), _direction(Q)
        return np.concatenate([np.cross(dP, dQ), _perp(dQ, p - q)])
    if kind == "parallel":
        return np.cross(_direction(P), _direction(Q))
    if kind == "angle":
        return np.array([_direction(P) @ _direction(Q) - math.cos(math.radians(offset))])
    if kind == "turn-swapped":
        return _rows("turn", offset, Q, P)
    if kind == "turn":
        k = np.asarray(Q["about"], float)
        k = k / np.linalg.norm(k)
        base, mine = _perp(k, _direction(Q)), _perp(k, _direction(P))
        need(np.linalg.norm(base) > 1e-6, "a direction on the second part that is not along the axis")
        target = _about(k, math.radians(offset)) @ (base / np.linalg.norm(base))
        # the part's direction, seen along the axis, points along the turned one (signed: a
        # full circle of values gives a full circle of positions)
        return mine - np.linalg.norm(mine) * target if np.linalg.norm(mine) > 1e-9 else mine - target
    if kind == "tangent":
        if P["kind"] == "plane" and Q["kind"] == "axis":
            P, Q, p, q = Q, P, q, p                  # the same condition, either way round
        need(P["kind"] == "axis" and "radius" in P and Q["kind"] in ("plane", "axis"),
             "a round face and a flat or round face")
        dP = _direction(P)
        if Q["kind"] == "plane":
            nQ = np.asarray(Q["normal"], float)
            return np.array([dP @ nQ, nQ @ (p - q) - (P["radius"] + offset)])
        dQ = _direction(Q)
        gap = np.linalg.norm(_perp(dQ, p - q)) - (P["radius"] + Q["radius"] + offset)
        return np.concatenate([np.cross(dP, dQ), [gap]])
    if kind == "center-swapped":
        return _rows("center", offset, Q, P)
    if kind == "center":
        need(Q["kind"] == "plane", "two flat faces on the part it centres in")
        nQ = np.asarray(Q["normal"], float)
        gap = [nQ @ (p - q) - offset]
        if P["kind"] == "plane":
            return np.concatenate([np.cross(np.asarray(P["normal"], float), nQ), gap])
        if P["kind"] in ("axis", "line") and "centre" not in P:
            return np.concatenate([[_direction(P) @ nQ], gap])
        return np.array(gap)
    if kind == "connect":
        a, b = _as_connect(P), _as_connect(Q)
        if a == "point":
            p = np.asarray(P.get("centre", P["point"]), float)
        if b == "point":
            q = np.asarray(Q.get("centre", Q["point"]), float)
        if a == "point" and b == "point":
            return p - q
        if b == "point":                             # flip so the point is on the part side
            a, b, P, Q, p, q = b, a, Q, P, q, p
        if a == "point":
            if b == "plane":
                return np.array([np.asarray(Q["normal"], float) @ (p - q)])
            return _perp(_direction(Q), p - q)
        if a == "line" and b == "line":
            return np.concatenate([np.cross(_direction(P), _direction(Q)), _perp(_direction(Q), p - q)])
        if b == "line":
            a, b, P, Q, p, q = b, a, Q, P, q, p
        if a == "line":                              # a line lying in a face
            nQ = np.asarray(Q["normal"], float)
            return np.array([_direction(P) @ nQ, nQ @ (p - q)])
        nP, nQ = np.asarray(P["normal"], float), np.asarray(Q["normal"], float)
        return np.concatenate([np.cross(nP, nQ), [nQ @ (p - q)]])       # two faces in one plane
    raise AssemblyError(f"Unknown mate '{kind}'.")


def _warm_start(placement: np.ndarray, ties: list) -> np.ndarray:
    """Turn the part so its first directional mate already points the right way."""
    R = placement[:, :3]
    for m, g, w in ties:
        if m.kind in ("mate", "align") and g["kind"] == "plane" and w["kind"] == "plane":
            target = -np.asarray(w["normal"], float) if m.kind == "mate" else np.asarray(w["normal"], float)
            R = _rotation_between(R @ np.asarray(g["normal"], float), target) @ R
            break
        if m.kind in ("axial", "parallel") and g["kind"] in ("axis", "line") and w["kind"] in ("axis", "line"):
            d, e = R @ _direction(g), _direction(w)
            R = _rotation_between(d, e if d @ e >= 0 else -e) @ R
            break
    return np.column_stack([R, placement[:, 3]])


def _flips() -> list:
    out = [np.eye(3)]
    for axis in np.eye(3):
        out += [_about(axis, math.pi), _about(axis, math.pi / 2), _about(axis, -math.pi / 2)]
    return out


def _place(placement: np.ndarray, ties: list) -> np.ndarray:
    """New placement for a part from its mates to placed parts: [(mate, part geom, world geom)].
    Least squares over the part's turn and move, starting from where it is (so it moves
    as little as the mates allow); other starting turns are tried if that start does
    not reach a placement where every mate holds."""
    start = _warm_start(placement, ties)
    # turn about the middle of the part's references, so a turn does not also swing it away
    refs = [_world(g, start)["point"] for _t, g, _w in ties]
    pivot = np.mean(np.array(refs, float), axis=0) if refs else start[:, 3]
    best, best_err = start, None
    for flip in _flips():
        R0 = start[:, :3] @ flip
        t0 = start[:, 3] + start[:, :3] @ (np.eye(3) - flip) @ (start[:, :3].T @ (pivot - start[:, 3]))

        def placement_of(x, R0=R0, t0=t0):
            w = x[:3]
            angle = float(np.linalg.norm(w))
            turn = _about(w / angle, angle) if angle > 1e-15 else np.eye(3)
            return np.column_stack([turn @ R0, turn @ (t0 - pivot) + pivot + x[3:]])

        def mates(x, placement_of=placement_of):
            m = placement_of(x)
            return np.concatenate([_rows(t.kind, t.offset, _world(g, m), w) for t, g, w in ties])

        def residuals(x):
            # a faint pull towards not moving picks the smallest move among all that satisfy the
            # mates (a part free to spin stays as it was) and costs < 1e-9 mm in the mates
            return np.concatenate([mates(x), 1e-5 * x])
        x = _levenberg_marquardt(residuals, np.zeros(6))
        err = float(np.max(np.abs(mates(x))))
        if best_err is None or err < best_err - 1e-12:
            best, best_err = placement_of(x), err
        if err < TOL:
            break
    return best


def _levenberg_marquardt(f, x: np.ndarray, iterations: int = 200) -> np.ndarray:
    """Least squares for a handful of unknowns (numpy only): damped Gauss-Newton with a
    central-difference Jacobian. Stops when a step no longer improves the fit."""
    r = f(x)
    cost = float(r @ r)
    lam = 1e-3
    for _ in range(iterations):
        h = 1e-7
        J = np.empty((r.size, x.size))
        for i in range(x.size):
            e = np.zeros_like(x)
            e[i] = h
            J[:, i] = (f(x + e) - f(x - e)) / (2 * h)
        g = J.T @ r
        A = J.T @ J
        improved = False
        while lam < 1e12:
            step = np.linalg.solve(A + lam * np.diag(np.maximum(np.diag(A), 1e-12)), -g)
            r_new = f(x + step)
            c_new = float(r_new @ r_new)
            if c_new < cost:
                x, r, lam, improved = x + step, r_new, max(lam / 10, 1e-12), True
                done = cost - c_new <= 1e-30 + 1e-15 * cost or float(np.max(np.abs(step))) < 1e-14
                cost = c_new
                break
            lam *= 10
        if not improved or done:
            break
    return x


class _CenterOn:
    """A centring mate seen from the part that holds the two faces (its mid-plane moves
    onto the other part's reference): the rows are those of "center" with sides swapped."""

    def __init__(self, mate: Mate):
        self.kind, self.offset, self.mate = "center-swapped", mate.offset, mate


def _residual(mate: Mate, part: dict, other: dict) -> float:
    return float(np.max(np.abs(_rows(mate.kind, mate.offset, part, other))))


def solve(assembly: Assembly, kernel: GeometryKernel, parts: dict[str, Shape] | None = None) -> dict:
    """Place every component. Returns {"placed": {name: Shape in assembly coordinates},
    "unplaced": [names with no route to a grounded part], "report": [lines]}."""
    if not assembly.components:
        raise AssemblyError("The assembly has no components.")
    parts = parts or load_parts(assembly, kernel)
    assembly.apply_couplings()
    if not any(c.grounded for c in assembly.components):
        assembly.components[0].grounded = True          # the first part holds still
    geom: dict = {}

    def g(name, rule):
        key = (name, json.dumps(rule, sort_keys=True))
        if key not in geom:
            geom[key] = kernel.mate_geometry(parts[name], rule)
        return geom[key]

    placement = {c.name: np.array(c.placement, float) for c in assembly.components}

    def side(name, first, second):
        one = g(name, first)
        return _midplane(one, g(name, second)) if second else one

    def ends(m):
        """(part geometry, its component, other geometry, its component) in part terms."""
        if m.kind == "turn":
            other = dict(g(m.b, m.face_b))
            other["about"] = tuple(_direction(g(m.b, m.face_b2)))
            return g(m.a, m.face_a), other
        return side(m.a, m.face_a, m.face_a2), side(m.b, m.face_b, m.face_b2)

    def compose(outer, inner):
        o, i = np.array(outer, float), np.array(inner, float)
        return np.column_stack([o[:, :3] @ i[:, :3], o[:, :3] @ i[:, 3] + o[:, 3]])

    placed = {c.name for c in assembly.components if c.grounded}
    report = [f"{c.name}: grounded" for c in assembly.components if c.grounded]
    progress = True
    while progress:
        progress = False
        for comp in assembly.components:
            if comp.name in placed:
                continue
            locked = next((m for m in assembly.mates if m.kind == "rigid" and
                           ((m.a == comp.name and m.b in placed) or (m.b == comp.name and m.a in placed))), None)
            if locked is not None:
                rel = np.array(locked.relative, float)
                if locked.a == comp.name:
                    placement[comp.name] = compose(placement[locked.b], rel)
                else:                                # b = a's placement composed with rel inverted
                    inv = np.column_stack([rel[:, :3].T, -rel[:, :3].T @ rel[:, 3]])
                    placement[comp.name] = compose(placement[locked.a], inv)
                placed.add(comp.name)
                progress = True
                report.append(f"{comp.name}: locked to {locked.b if locked.a == comp.name else locked.a}")
                continue
            ties = []
            for m in assembly.mates:
                if m.kind == "rigid":
                    continue
                if m.a == comp.name and m.b in placed:
                    mine, theirs = ends(m)
                    ties.append((m, mine, _world(theirs, placement[m.b])))
                elif m.b == comp.name and m.a in placed and m.kind != "center":
                    flipped = Mate("turn-swapped" if m.kind == "turn" else m.kind, m.b, m.face_b, m.a, m.face_a,
                                   m.offset)
                    theirs, mine = ends(m)
                    ties.append((flipped, mine, _world(theirs, placement[m.a])))
                elif m.b == comp.name and m.a in placed:
                    # centring is one-sided: here the part holding the two faces moves, so
                    # its mid-plane is the moving side and a's reference the fixed one
                    a_side, b_side = ends(m)
                    ties.append(("center-b", m, b_side, _world(a_side, placement[m.a])))
            if not ties:
                continue
            plain = [t for t in ties if t[0] != "center-b"]
            for m, mine, theirs in plain:
                _rows(m.kind, m.offset, _world(mine, placement[comp.name]), theirs)   # wrong kinds raise here
            moved = [t for t in ties if t[0] == "center-b"]
            if moved:
                # b moves: express "a's reference lies on b's mid-plane" with b's mid-plane as the part side
                extra = [(_CenterOn(t[1]), t[2], t[3]) for t in moved]
                placement[comp.name] = _place(placement[comp.name], plain + extra)
            else:
                placement[comp.name] = _place(placement[comp.name], plain)
            placed.add(comp.name)
            progress = True
            report.append(f"{comp.name}: placed by {len(ties)} mate{'s' if len(ties) != 1 else ''}")
    # check every mate between placed parts
    problems = []
    for m in assembly.mates:
        if m.a in placed and m.b in placed:
            if m.kind == "rigid":
                want = compose(placement[m.b], m.relative)
                err = float(np.max(np.abs(want - placement[m.a])))
            else:
                mine, theirs = ends(m)
                err = _residual(m, _world(mine, placement[m.a]), _world(theirs, placement[m.b]))
            if err > TOL * 10:
                problems.append(f"The {m.kind} mate between {m.a} and {m.b} cannot also hold (off by {err:.4g}).")
    problems += assembly.limit_problems()
    for comp in assembly.components:
        comp.placement = placement[comp.name].tolist()
    shapes = {c.name: kernel.transform(parts[c.name], "matrix", {"rows": c.placement})
              if not np.allclose(placement[c.name], np.array(IDENTITY)) else parts[c.name]
              for c in assembly.components}
    unplaced = [c.name for c in assembly.components if c.name not in placed]
    if unplaced:
        report.append("Not tied to anything placed (left where they are): " + ", ".join(unplaced) + ".")
    return {"placed": shapes, "unplaced": unplaced, "problems": problems, "report": report}


def part_face(kernel: GeometryKernel, part: Shape, placement, placed: Shape, rule: dict) -> dict:
    """A face picked on a placed component (rule in assembly coordinates) as a rule on
    the part in its own coordinates, so the mate still finds it after the part moves."""
    m = np.array(placement, float)
    if np.allclose(m, np.array(IDENTITY)):
        return dict(rule)
    hint = kernel.face_hint(placed, rule)
    if hint is None:
        raise AssemblyError("That face could not be found on the part.")
    R, t = m[:, :3], m[:, 3]
    local = dict(hint)
    for key in ("normal", "axis"):
        if key in hint:
            local[key] = (R.T @ np.array(hint[key], float)).tolist()
    local["centre"] = (R.T @ (np.array(hint["centre"], float) - t)).tolist()
    try:
        return kernel.refind_face(part, local)
    except KernelError as exc:
        raise AssemblyError(f"That face could not be found on the part file: {exc}") from None


def part_edge(placement, edge: dict) -> dict:
    """An edge picked on a placed component (kernel.edge_geometry, assembly coordinates)
    as an edge rule on the part in its own coordinates."""
    m = np.array(placement, float)
    R, t = m[:, :3], m[:, 3]
    back = lambda p: R.T @ (np.asarray(p, float) - t)           # noqa: E731
    if edge["kind"] == "line":
        a, b = back(edge["point"]), back(edge["end"])
        lo, hi = np.minimum(a, b), np.maximum(a, b)
    else:
        c, n = back(edge["centre"]), R.T @ np.asarray(edge["normal"], float)
        reach = float(edge["radius"]) * np.sqrt(np.clip(1 - n * n, 0.0, 1.0))
        lo, hi = c - reach, c + reach
    margin = 1e-3
    return {"select": "all", "within": [*(lo - margin).tolist(), *(hi + margin).tolist()],
            "entity": "edge", "curve": edge["kind"] if edge["kind"] == "line" else "circle"}


def relative_placement(a_placement, b_placement) -> list:
    """Where component a sits in b's frame (for a rigid lock)."""
    a, b = np.array(a_placement, float), np.array(b_placement, float)
    Rb, tb = b[:, :3], b[:, 3]
    return np.column_stack([Rb.T @ a[:, :3], Rb.T @ (a[:, 3] - tb)]).tolist()


def interference(kernel: GeometryKernel, shapes: dict[str, Shape], tol: float = 1e-6) -> list[tuple[str, str, float]]:
    """Pairs of components that overlap, with the volume they share."""
    names = list(shapes)
    out = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            v = kernel.common_volume(shapes[a], shapes[b])
            if v > tol:
                out.append((a, b, v))
    return out


def export_step(assembly: Assembly, kernel: GeometryKernel, path: str, unit: str = "mm"):
    """Solve and write the placed parts to one STEP file (each named), verified."""
    from forgecad.exchange.step import export_step as write
    result = solve(assembly, kernel)
    if result["problems"]:
        raise AssemblyError(" ".join(result["problems"]))
    names = list(result["placed"])
    return write(kernel, [result["placed"][n] for n in names], path, unit, names)
