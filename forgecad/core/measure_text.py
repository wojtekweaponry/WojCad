# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Measurement rows ({"label", "value", "unit"}) as plain text lines."""


def fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".").replace("-0", "0") if abs(value) >= 5e-4 else "0"


def format_rows(rows: list) -> list[str]:
    out = []
    for r in rows:
        v = r["value"]
        if isinstance(v, (list, tuple)):
            text = "(" + ", ".join(fmt(x) for x in v) + ")"
        elif isinstance(v, float):
            text = fmt(v)
        else:
            text = str(v)
        out.append(f"{r['label']}: {text}{(' ' + r['unit']) if r['unit'] else ''}")
    return out


def format_report(report: dict) -> str:
    lines = []
    for item in report.get("items", []):
        lines.append(f"{item['title']}: " + "; ".join(format_rows(item["rows"])))
    if report.get("summary"):
        lines.append("Together: " + "; ".join(format_rows(report["summary"])))
    return "\n".join(lines)
