# SPDX-License-Identifier: AGPL-3.0-or-later
"""The drag handle: arrows and rings placed on a picked flat face, dragged with the mouse
to move or tilt it. ForgeCAD's own design (in the spirit of the on-model handles other
CAD programs have), kept free of Qt and OCCT so the geometry and the mapping from a
mouse drag to a distance or angle are tested on their own.

Parts:
  "n"        arrow along the face's outward normal: push/pull (neighbours follow)
  "u", "v"   arrows along the face: slide the face (stretch)
  "ru", "rv" rings about the face's own axes: tilt it (stretch), offered only where that
             axis is a model axis X, Y or Z

Rays are (origin, unit direction) in model millimetres, as the viewport turns a mouse
position into a line into the screen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b, k=1.0):
    return (a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(_dot(a, a))
    return (a[0] / n, a[1] / n, a[2] / n)


def model_axis(direction) -> tuple[str, float] | None:
    """("X"|"Y"|"Z", sign) when `direction` is a model axis, else None."""
    for name, a in AXES.items():
        d = _dot(direction, a)
        if abs(abs(d) - 1.0) < 1e-9:
            return name, math.copysign(1.0, d)
    return None


def _closest_on_line(o, d, p, a):
    """Parameter t on the line p + t a closest to the ray o + s d (None when parallel)."""
    w = _sub(p, o)
    b = _dot(d, a)
    denom = 1.0 - b * b
    if denom < 1e-12:
        return None
    return (b * _dot(w, d) - _dot(w, a)) / denom


def _ray_plane(o, d, p, n):
    denom = _dot(d, n)
    if abs(denom) < 1e-12:
        return None
    s = _dot(_sub(p, o), n) / denom
    return _add(o, d, s)


@dataclass
class DragHandle:
    centre: tuple
    normal: tuple
    u: tuple
    size: float = 20.0          # arrow length, ring radius = 0.6 of it
    round_kind: str = ""        # "hole" or "round": one arrow out from the axis that changes the radius
    radius: float = 0.0

    @property
    def v(self):
        return _cross(self.normal, self.u)

    def axis(self, part: str):
        return {"n": self.normal, "u": self.u, "v": self.v, "ru": self.u, "rv": self.v}[part]

    def parts(self) -> list[str]:
        if self.round_kind:
            return ["n"]
        out = ["n", "u", "v"]
        out += [r for r in ("ru", "rv") if model_axis(self.axis(r)) is not None]
        return out

    def lines(self) -> list[tuple[str, list]]:
        """[(part, polyline points)] to draw: arrows with heads, rings as 48-gons."""
        out = []
        L = self.size
        for part in (("n",) if self.round_kind else ("n", "u", "v")):
            a = self.axis(part)
            tip = _add(self.centre, a, L if part == "n" else 0.75 * L)
            side = self.u if part == "n" else self.normal
            back = _add(tip, a, -0.15 * L)
            out.append((part, [self.centre, tip]))
            out.append((part, [_add(back, side, 0.06 * L), tip, _add(back, side, -0.06 * L)]))
        R = 0.6 * L
        for part in self.parts()[3:]:
            a = self.axis(part)
            e1 = self.normal
            e2 = _cross(a, e1)
            pts = [_add(_add(self.centre, e1, R * math.cos(2 * math.pi * k / 48)), e2, R * math.sin(2 * math.pi * k / 48))
                   for k in range(49)]
            out.append((part, pts))
        return out

    def hit(self, ray, tol: float) -> str | None:
        """The part under the ray (within `tol` mm), nearest the viewer first."""
        o, d = ray
        best = None
        for part in self.parts():
            a = self.axis(part)
            if part in ("n", "u", "v"):
                length = self.size if part == "n" else 0.75 * self.size
                t = _closest_on_line(o, d, self.centre, a)
                if t is None:
                    continue
                t = max(0.0, min(length, t))
                q = _add(self.centre, a, t)
                s = _dot(_sub(q, o), d)
                miss = math.sqrt(max(0.0, _dot(_sub(q, o), _sub(q, o)) - s * s))
            else:
                q = _ray_plane(o, d, self.centre, a)
                if q is None:
                    continue
                miss = abs(math.dist(q, self.centre) - 0.6 * self.size)
                s = _dot(_sub(q, o), d)
            if miss <= tol and (best is None or s < best[1]):
                best = (part, s)
        return best[0] if best else None

    def drag(self, part: str, start_ray, ray) -> float:
        """How far (mm) or how much (degrees) the mouse has dragged `part` from start_ray
        to ray."""
        a = self.axis(part)
        if part in ("n", "u", "v"):
            t0 = _closest_on_line(*start_ray, self.centre, a)
            t1 = _closest_on_line(*ray, self.centre, a)
            if t0 is None or t1 is None:
                return 0.0
            return t1 - t0
        p0 = _ray_plane(*start_ray, self.centre, a)
        p1 = _ray_plane(*ray, self.centre, a)
        if p0 is None or p1 is None:
            return 0.0
        r0, r1 = _sub(p0, self.centre), _sub(p1, self.centre)
        return math.degrees(math.atan2(_dot(_cross(r0, r1), a), _dot(r0, r1)))

    @staticmethod
    def snap(part: str, value: float, fine: bool = False, inch: bool = False) -> float:
        if part in ("ru", "rv"):
            step = 0.5 if fine else 5.0
        elif inch:
            step = 0.254 if fine else 0.635                  # .010 in fine, .025 in otherwise
        else:
            step = 0.01 if fine else 0.5
        return round(value / step) * step

    def command(self, part: str, value: float, body: str, faces: dict) -> dict:
        """The command that does a drag of `value` on `part`."""
        if not value:
            raise ValueError("No change.")
        if self.round_kind:
            r = self.radius + value
            if r <= 0:
                raise ValueError("The radius cannot go to zero or below.")
            if self.round_kind == "hole":
                return {"command": "edit_hole", "target": body, "face": faces, "diameter": 2 * r}
            return {"command": "resize_round", "target": body, "face": faces, "size": r}
        if part == "n":
            return {"command": "create_push_pull", "target": body, "faces": faces, "distance": value}
        if part in ("u", "v"):
            a = self.axis(part)
            return {"command": "create_stretch", "target": body, "faces": faces,
                    "dx": a[0] * value, "dy": a[1] * value, "dz": a[2] * value}
        name, sign = model_axis(self.axis(part))
        return {"command": "create_stretch", "target": body, "faces": faces, "r" + name.lower(): sign * value}

    def describe(self, part: str, value: float) -> str:
        if self.round_kind == "hole":
            return f"Hole Ø {2 * (self.radius + value):.4g} mm ({2 * value:+.4g})"
        if self.round_kind:
            return f"Round R {self.radius + value:.4g} mm ({value:+.4g})"
        what = {"n": "Push/pull", "u": "Slide", "v": "Slide", "ru": "Tilt", "rv": "Tilt"}[part]
        return f"{what} {value:+.4g}" + ("°" if part in ("ru", "rv") else " mm")
