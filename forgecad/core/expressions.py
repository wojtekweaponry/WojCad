# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Safe arithmetic expressions for parametric variables.

Expressions such as ``width / 2 + 3`` or ``sqrt(a**2 + b**2)`` are parsed with
Python's `ast` module and evaluated by walking an explicit whitelist of node
types. Nothing is ever passed to eval(): no attribute access, calls only to the
math functions listed below, no subscripts, no comprehensions.
Units: plain numbers are millimetres for lengths and degrees for angles; the
suffixes ``mm``, ``cm``, ``m``, ``in`` (inches) and ``deg`` are accepted, e.g.
``2in`` or ``1.5 * 1in``.
"""
from __future__ import annotations

import ast
import math
import re
from typing import Callable, Mapping

from forgecad.core.errors import ForgeCadError


class ExpressionError(ForgeCadError):
    pass


NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

FUNCTIONS: dict[str, Callable[..., float]] = {
    "sqrt": math.sqrt, "abs": abs, "min": min, "max": max, "round": round,
    "floor": math.floor, "ceil": math.ceil, "hypot": math.hypot,
    # Trigonometry in degrees, as everywhere else in the application.
    "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)),
    "tan": lambda d: math.tan(math.radians(d)),
    "asin": lambda v: math.degrees(math.asin(v)), "acos": lambda v: math.degrees(math.acos(v)),
    "atan": lambda v: math.degrees(math.atan(v)), "atan2": lambda y, x: math.degrees(math.atan2(y, x)),
}
CONSTANTS = {"pi": math.pi}
_UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "deg": 1.0}
_UNIT_RE = re.compile(r"(?<![A-Za-z_0-9.])(\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*(mm|cm|m|in|deg)\b")
RESERVED = set(FUNCTIONS) | set(CONSTANTS) | set(_UNITS)

_BINOPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
           ast.Div: lambda a, b: a / b, ast.Pow: lambda a, b: a ** b, ast.Mod: lambda a, b: a % b}


def validate_name(name: str) -> None:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ExpressionError(f"'{name}' is not a valid variable name: use letters, digits and _, "
                              "starting with a letter.")
    if name in RESERVED:
        raise ExpressionError(f"'{name}' is a built-in name; choose another variable name.")


def _expand_units(text: str) -> str:
    def repl(m: re.Match) -> str:
        number = m.group(0)[: m.start(2) - m.start(0)].strip()
        return f"({number}*{_UNITS[m.group(2)]!r})"
    return _UNIT_RE.sub(repl, text)


def parse(text: str) -> ast.Expression:
    if not isinstance(text, str) or not text.strip():
        raise ExpressionError("The expression is empty.")
    if len(text) > 500:
        raise ExpressionError("The expression is too long.")
    try:
        tree = ast.parse(_expand_units(text.strip()), mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"'{text}' is not a valid expression.") from exc
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load,
                                 ast.Call, ast.USub, ast.UAdd, *_BINOPS)):
            raise ExpressionError(f"'{text}' uses something not allowed in an expression.")
        if isinstance(node, ast.Constant) and (isinstance(node.value, bool)
                                               or not isinstance(node.value, (int, float))):
            raise ExpressionError(f"'{text}' may only contain numbers.")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS or node.keywords:
                raise ExpressionError(f"'{text}' calls a function that is not available.")
    return tree


def names_used(text: str) -> set[str]:
    tree = parse(text)
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - calls - set(CONSTANTS)


def evaluate(text: str, values: Mapping[str, float]) -> float:
    tree = parse(text)

    def ev(node) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in CONSTANTS:
                return CONSTANTS[node.id]
            if node.id not in values:
                raise ExpressionError(f"Unknown variable '{node.id}'.")
            return float(values[node.id])
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(b) > 64:
                raise ExpressionError("Exponent too large.")
            return _BINOPS[type(node.op)](a, b)
        if isinstance(node, ast.Call):
            return float(FUNCTIONS[node.func.id](*[ev(a) for a in node.args]))
        raise ExpressionError("Unsupported expression.")   # pragma: no cover (parse() filters)

    try:
        result = ev(tree)
    except ExpressionError:
        raise
    except (ArithmeticError, ValueError, TypeError) as exc:
        raise ExpressionError(f"'{text}' cannot be evaluated ({exc}).") from exc
    if not isinstance(result, float) or not math.isfinite(result):
        raise ExpressionError(f"'{text}' does not give a finite number.")
    return result


def evaluate_all(variables: Mapping[str, str]) -> dict[str, float]:
    """Evaluate a table of variables that may refer to each other (any order).
    Raises ExpressionError naming the variable at fault, including cycles."""
    values: dict[str, float] = {}
    state: dict[str, int] = {}     # 1 = visiting, 2 = done

    def visit(name: str, chain: list[str]) -> float:
        if state.get(name) == 2:
            return values[name]
        if state.get(name) == 1:
            raise ExpressionError("Variables refer to each other in a loop: " + " -> ".join(chain + [name]) + ".")
        if name not in variables:
            raise ExpressionError(f"Unknown variable '{name}'" + (f" (used by '{chain[-1]}')." if chain else "."))
        state[name] = 1
        try:
            for dep in names_used(variables[name]):
                visit(dep, chain + [name])
            values[name] = evaluate(variables[name], values)
        except ExpressionError as exc:
            if str(exc).startswith(("Variables refer", f"'{name}':")) or chain:
                raise
            raise ExpressionError(f"'{name}': {exc}") from exc
        state[name] = 2
        return values[name]

    for name in variables:
        visit(name, [])
    return values


_TRAILING_UNIT = re.compile(r'^(?P<body>.*?)\s*(?P<unit>mm|cm|m|in|inch|inches|"|deg|°)\s*$', re.IGNORECASE)
_TRAILING_FACTOR = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "inch": 25.4, "inches": 25.4, '"': 25.4,
                    "deg": 1.0, "°": 1.0}


def parse_length(text: str, values: Mapping[str, float] | None = None) -> float:
    """A typed length in mm. A unit at the end applies to the whole entry, so
    ``3/8in``, ``3/8"`` and ``1 1/2 in`` mean 3/8 and 1.5 inches; units inside an
    expression apply to their own number (``10 + 2in``). Variables may be used."""
    text = text.strip()
    if not text:
        raise ExpressionError("Type a number, such as 12.5, 1/2in or 3/8\".")
    m = _TRAILING_UNIT.match(text)
    # a unit after a plain number or fraction (3/8in, 1 1/2") covers all of it; in a sum
    # (10 + 2in) each unit covers its own number
    if m and re.fullmatch(r"[\d.\s/]+", m.group("body").strip() or "x"):
        body = m.group("body").strip()
        mixed = re.fullmatch(r"(\d+)\s+(\d+)\s*/\s*(\d+)", body)        # 1 1/2
        if mixed:
            whole, num, den = (int(g) for g in mixed.groups())
            if den == 0:
                raise ExpressionError("Division by zero.")
            return (whole + num / den) * _TRAILING_FACTOR[m.group("unit").lower()]
        return evaluate(body, values or {}) * _TRAILING_FACTOR[m.group("unit").lower()]
    return evaluate(re.sub(r'(\d)\s*"', r"\1in", text), values or {})
