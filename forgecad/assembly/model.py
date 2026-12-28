# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Assemblies: part files placed relative to each other by mates.

An assembly (.fcasm, JSON) lists components and mates:

- a component is a part file (.fcad, .step/.stp or .stl, path relative to the
  assembly file), a name, a placement (rotation then move, 3 rows of 4
  numbers) and whether it is grounded (stays where it is);
- a mate ties a face of one component to a face of another, faces given as
  ForgeCAD face rules in each part's own coordinates:
    "mate"  two flat faces face each other, `offset` mm apart (0 = touching);
    "align" two flat faces lie in one plane facing the same way (or `offset` apart);
    "axial" two round faces share an axis (a pin in a hole, a bolt in a bore).

Placement is solved part by part, in the way the parts were put together:
grounded parts first, then each part whose mates reach parts already placed.
For each, the first mate's direction turns the part into line, a second
direction (if not parallel) turns it about that line, and the moves the mates
ask for are solved together, keeping the part as close as possible to where it
was. Every mate is then checked; mates that disagree are reported, not hidden.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field

import numpy as np

from forgecad.core.errors import ForgeCadError, KernelError
from forgecad.kernel.interface import GeometryKernel, check_face_selector
from forgecad.kernel.types import Shape

FORMAT = "forgecad-assembly"
VERSION = 1
TOL = 1e-7


class AssemblyError(ForgeCadError):
    pass


IDENTITY = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]


@dataclass
class Component:
    name: str
    source: str                                  # part file, relative to the assembly file
    placement: list = field(default_factory=lambda: [row[:] for row in IDENTITY])
    grounded: bool = False


@dataclass
class Mate:
    kind: str                                    # "mate" | "align" | "axial"
    a: str                                       # component that moves (if not yet placed)
    face_a: dict
    b: str
    face_b: dict
    offset: float = 0.0


@dataclass
class Assembly:
    components: list[Component] = field(default_factory=list)
    mates: list[Mate] = field(default_factory=list)
    path: str = ""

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

    def mate(self, kind: str, a: str, face_a: dict, b: str, face_b: dict, offset: float = 0.0) -> Mate:
        if kind not in ("mate", "align", "axial"):
            raise AssemblyError("A mate is mate (faces touching), align (faces in line) or axial (shared axis).")
        if a == b:
            raise AssemblyError("A mate ties two different components.")
        self.component(a), self.component(b)
        for rule in (face_a, face_b):
            try:
                check_face_selector(rule)
            except KernelError as exc:
                raise AssemblyError(str(exc)) from None
        if not math.isfinite(float(offset)):
            raise AssemblyError("The mate offset must be a number.")
        m = Mate(kind, a, dict(face_a), b, dict(face_b), float(offset))
        self.mates.append(m)
        return m


# ---- files -------------------------------------------------------------------------------------
def save_assembly(assembly: Assembly, path: str) -> None:
    data = {"format": FORMAT, "version": VERSION,
            "components": [vars(c) for c in assembly.components],
            "mates": [vars(m) for m in assembly.mates]}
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
    for m in data.get("mates", []):
        asm.mate(m["kind"], m["a"], m["face_a"], m["b"], m["face_b"], m.get("offset", 0.0))
    return asm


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
    out["point"] = _apply(m, geom["point"])
    key = "normal" if geom["kind"] == "plane" else "dir"
    out[key] = _turn(m, geom[key])
    return out


def _directions(mate: Mate, part: dict, other: dict, R: np.ndarray) -> tuple:
    """(direction on the part, where it must point) for a mate."""
    if mate.kind == "axial":
        dp, dq = np.asarray(part["dir"], float), np.asarray(other["dir"], float)
        return dp, (dq if (R @ dp) @ dq >= 0 else -dq)
    dp, nq = np.asarray(part["normal"], float), np.asarray(other["normal"], float)
    return dp, (-nq if mate.kind == "mate" else nq)


def _check_kinds(mate: Mate, part: dict, other: dict) -> None:
    want = "axis" if mate.kind == "axial" else "plane"
    if part["kind"] != want or other["kind"] != want:
        raise AssemblyError(f"A {mate.kind} mate between {mate.a} and {mate.b} needs "
                            + ("two round faces." if want == "axis" else "two flat faces."))


def _place(placement: np.ndarray, ties: list) -> np.ndarray:
    """New placement for a part from its mates to placed parts: [(mate, part geom, world geom)]."""
    R = placement[:, :3].copy()
    t = placement[:, 3].copy()
    # flat-face mates fix which way round the part goes; an axis can be either way,
    # so it is lined up after them
    ties = sorted(ties, key=lambda tie: tie[0].kind == "axial")
    pairs = [_directions(m, g, w, R) for m, g, w in ties]
    dp1, dq1 = pairs[0]
    R = _rotation_between(R @ dp1, dq1) @ R
    for k, (dp2, dq2) in enumerate(pairs[1:], start=1):
        if ties[k][0].kind == "axial":
            dq2 = dq2 if (R @ dp2) @ dq2 >= 0 else -dq2       # the axis either way round
        a = R @ dp2
        a_perp = a - (a @ dq1) * dq1
        b_perp = dq2 - (dq2 @ dq1) * dq1
        if np.linalg.norm(a_perp) < 1e-9 or np.linalg.norm(b_perp) < 1e-9:
            continue
        a_perp /= np.linalg.norm(a_perp)
        b_perp /= np.linalg.norm(b_perp)
        angle = math.atan2(np.cross(a_perp, b_perp) @ dq1, float(np.clip(a_perp @ b_perp, -1, 1)))
        R = _about(dq1, angle) @ R
        break
    rows, rhs = [], []
    for mate, g, w in ties:
        if mate.kind == "axial":
            a = np.asarray(w["dir"], float)
            P = np.eye(3) - np.outer(a, a)
            rows += list(P)
            rhs += list(P @ (np.asarray(w["point"], float) - R @ np.asarray(g["point"], float)))
        else:
            n = np.asarray(w["normal"], float)
            rows.append(n)
            rhs.append(mate.offset + n @ (np.asarray(w["point"], float) - R @ np.asarray(g["point"], float)))
    A, b = np.array(rows), np.array(rhs)
    t = t + np.linalg.pinv(A) @ (b - A @ t)          # the smallest move that satisfies them
    return np.column_stack([R, t])


def _residual(mate: Mate, part: dict, other: dict) -> float:
    if mate.kind == "axial":
        a, b = np.asarray(part["dir"], float), np.asarray(other["dir"], float)
        off = np.asarray(part["point"], float) - np.asarray(other["point"], float)
        return max(1 - abs(a @ b), float(np.linalg.norm(off - (off @ b) * b)))
    n = np.asarray(other["normal"], float)
    facing = -(np.asarray(part["normal"], float) @ n) if mate.kind == "mate" else part["normal"] @ n
    gap = n @ (np.asarray(part["point"], float) - np.asarray(other["point"], float)) - mate.offset
    return max(1 - float(facing), abs(float(gap)))


def solve(assembly: Assembly, kernel: GeometryKernel, parts: dict[str, Shape] | None = None) -> dict:
    """Place every component. Returns {"placed": {name: Shape in assembly coordinates},
    "unplaced": [names with no route to a grounded part], "report": [lines]}."""
    if not assembly.components:
        raise AssemblyError("The assembly has no components.")
    parts = parts or load_parts(assembly, kernel)
    if not any(c.grounded for c in assembly.components):
        assembly.components[0].grounded = True          # the first part holds still
    geom: dict = {}

    def g(name, rule):
        key = (name, json.dumps(rule, sort_keys=True))
        if key not in geom:
            geom[key] = kernel.mate_geometry(parts[name], rule)
        return geom[key]

    placement = {c.name: np.array(c.placement, float) for c in assembly.components}
    placed = {c.name for c in assembly.components if c.grounded}
    report = [f"{c.name}: grounded" for c in assembly.components if c.grounded]
    progress = True
    while progress:
        progress = False
        for comp in assembly.components:
            if comp.name in placed:
                continue
            ties = []
            for m in assembly.mates:
                if m.a == comp.name and m.b in placed:
                    mine, theirs = g(m.a, m.face_a), g(m.b, m.face_b)
                    ties.append((m, mine, _world(theirs, placement[m.b])))
                elif m.b == comp.name and m.a in placed:
                    flipped = Mate(m.kind, m.b, m.face_b, m.a, m.face_a, m.offset)
                    ties.append((flipped, g(m.b, m.face_b), _world(g(m.a, m.face_a), placement[m.a])))
            if not ties:
                continue
            for m, mine, theirs in ties:
                _check_kinds(m, mine, theirs)
            placement[comp.name] = _place(placement[comp.name], ties)
            placed.add(comp.name)
            progress = True
            report.append(f"{comp.name}: placed by {len(ties)} mate{'s' if len(ties) != 1 else ''}")
    # check every mate between placed parts
    problems = []
    for m in assembly.mates:
        if m.a in placed and m.b in placed:
            err = _residual(m, _world(g(m.a, m.face_a), placement[m.a]), _world(g(m.b, m.face_b), placement[m.b]))
            if err > TOL:
                problems.append(f"The {m.kind} mate between {m.a} and {m.b} cannot also hold (off by {err:.4g}).")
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
