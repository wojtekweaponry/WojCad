# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Claude assistant: turns a plain request ("make the holes 8 mm", "a 60 x 40 bracket
with two M5 holes") into ForgeCAD commands.

Claude never touches geometry. It sees a description of the document and the command
catalogue, and asks for commands through one tool; each runs through
`Session.execute_dict`, so it is validated, logged and undoable like any menu command,
and its outcome (feature status, failure reason, body size) goes back to Claude. What it
makes is ordinary features you can edit, undo or delete yourself.

The conversation runs step by step so a window can make the network call off the main
thread and run the commands on it:  request() -> (send) -> take(reply) -> run the tool
calls -> results(...) -> request() ... until take() says it is done.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from forgecad.ai.catalog import command_catalog
from forgecad.core.errors import ForgeCadError

MAX_STEPS = 40          # tool calls in one request, at most

TOOLS = [
    {"name": "describe_document",
     "description": "The document now: units, every feature (id, type, name, status, failure reason, parameters) "
                    "and every body's bounding box and volume. Call it before editing and whenever unsure.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "run_command",
     "description": "Run one ForgeCAD command (see the catalogue in the instructions). Returns its result and the "
                    "status of the feature it made; a FAILED status comes with the reason.",
     "input_schema": {"type": "object", "properties": {
         "command": {"type": "string", "description": "The command name, e.g. create_sketch"},
         "params": {"type": "object", "description": "The command's parameters"}},
         "required": ["command"]}},
    {"name": "undo_last",
     "description": "Undo the last command you ran in this request (use it to back out of a failed attempt).",
     "input_schema": {"type": "object", "properties": {}}},
]

RULES = """You are the design assistant built into ForgeCAD, a parametric CAD program for machined and
3D-printed parts. You change the user's part only by running ForgeCAD commands with run_command; every
command is checked, recorded in the feature tree and undoable, and the user edits the result themselves.

How to work:
- Call describe_document first. Lengths are millimetres whatever the document's display units (1 in = 25.4 mm).
  Z is up. Sketch planes: XY (top, normal +Z), XZ (front), YZ (right); "offset" moves a sketch plane along its normal.
- Build parts the way a machinist would model them: a sketch, then extrude; then holes, pockets, fillets,
  chamfers, patterns. Prefer few, well-named features with round numbers, so they are easy to edit later.
- Edit existing features with set_feature_params / edit_pattern rather than rebuilding. Never delete or
  change features the request did not ask about.
- After each command read its result. If a feature FAILED, fix the input or undo_last and try another way;
  do not leave failed features behind.
- When a size the request needs is missing and no sensible default exists, ask one short question instead
  of guessing. Otherwise choose sensible values and say which you chose.
- Finish with two or three plain sentences: what you made or changed, the key sizes, and anything the user
  should check. No markdown tables.

Face and edge rules (for push/pull, fillets, holes and similar) are JSON selectors such as
{"select": "plane", "normal": "Z", "value": 10.0} for the flat face at z = 10 facing +Z,
{"select": "cylinder", "radius": 3.3} for round faces of that radius, or {"any": [rule, rule]}.
"""


def _catalogue_text() -> str:
    lines = []
    for c in command_catalog():
        props = c["parameters"]["properties"]
        args = ", ".join(f"{k}" + (f"={json.dumps(v['default'])}" if "default" in v and len(json.dumps(v["default"])) < 40
                                   else "") for k, v in props.items())
        lines.append(f"- {c['name']}({args}): {c['description']}")
    return "Commands:\n" + "\n".join(lines)


def describe(session) -> dict:
    """What Claude is told about the document."""
    doc = session.document
    kernel = session.kernel
    current = {b.id for b in doc.bodies()}
    features = []
    for f in doc.features:
        entry = {"id": f.id, "type": f.type_name, "name": f.name, "status": getattr(f.status, "value", str(f.status))}
        if getattr(f, "message", ""):
            entry["message"] = f.message
        try:
            params = f.params_to_dict()
            entry["params"] = params if len(json.dumps(params, default=str)) < 1500 else "(large)"
        except Exception:
            pass
        sketch = getattr(f, "sketch", None)
        if sketch is not None:
            entry["sketch"] = {k: len(getattr(sketch, k, {})) for k in ("lines", "circles", "arcs")}
        if f.id in current and f.result is not None:
            try:
                sig = kernel.signature(f.result)
                entry["body"] = {"bbox": [round(v, 4) for v in sig.bbox], "volume": round(sig.volume, 3),
                                 "faces": sig.faces}
            except ForgeCadError:
                pass
        features.append(entry)
    return {"units": doc.units, "current_bodies": sorted(current), "features": features}


@dataclass
class Conversation:
    session: object
    selection: object = None            # callable -> text about what the user has picked, or None
    messages: list = field(default_factory=list)
    ran: int = 0                        # commands run in this request (for "undo Claude's changes")
    steps: int = 0
    log: list = field(default_factory=list)

    def system(self) -> list:
        return [{"type": "text", "text": RULES + "\n" + _catalogue_text(), "cache_control": {"type": "ephemeral"}}]

    def ask(self, text: str) -> None:
        """Start a new request in the same conversation (earlier turns are kept)."""
        extra = ""
        if self.selection is not None:
            picked = self.selection()
            if picked:
                extra = f"\n\n(The user has selected: {picked})"
        self.messages.append({"role": "user", "content": text + extra})
        self.ran, self.steps = 0, 0

    def request(self) -> dict:
        return {"system": self.system(), "messages": self.messages, "tools": TOOLS}

    def take(self, reply: dict) -> tuple[str, list]:
        """Read Claude's reply: (its text, the tool calls to run). No tool calls = done."""
        content = reply.get("content", [])
        self.messages.append({"role": "assistant", "content": content})
        text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
        calls = [b for b in content if b.get("type") == "tool_use"]
        if reply.get("stop_reason") == "refusal":
            text = text or "Claude declined this request."
        return text, calls

    def run_tools(self, calls: list) -> None:
        results = []
        for call in calls:
            self.steps += 1
            if self.steps > MAX_STEPS:
                out, err = f"Stopped: more than {MAX_STEPS} steps in one request. Summarise and stop.", True
            else:
                out, err = self._run(call["name"], call.get("input") or {})
            self.log.append((call["name"], call.get("input"), out))
            results.append({"type": "tool_result", "tool_use_id": call["id"], "content": out, "is_error": err})
        self.messages.append({"role": "user", "content": results})

    def _run(self, name: str, args: dict) -> tuple[str, bool]:
        s = self.session
        if name == "describe_document":
            return json.dumps(describe(s), default=str), False
        if name == "undo_last":
            if self.ran <= 0:
                return "Nothing of yours to undo in this request.", True
            s.undo()
            self.ran -= 1
            return "Undone.", False
        if name != "run_command":
            return f"Unknown tool {name}.", True
        command = args.get("command")
        params = args.get("params") or {}
        if not isinstance(command, str) or not isinstance(params, dict):
            return "run_command needs a command name and a params object.", True
        try:
            result = s.execute_dict({"command": command, **params})
        except ForgeCadError as exc:
            return f"Refused: {exc}", True
        except Exception as exc:          # a bad argument type etc.: tell Claude, keep the program alive
            return f"Refused: {type(exc).__name__}: {exc}", True
        self.ran += 1
        out = {"result": result}
        fid = result.get("feature_id") if isinstance(result, dict) else None
        f = s.document.find(fid) if fid else None
        if f is not None:
            out["status"] = getattr(f.status, "value", str(f.status))
            if getattr(f, "message", ""):
                out["message"] = f.message
            if f.result is not None and f.produces_body:
                try:
                    sig = s.kernel.signature(f.result)
                    out["body"] = {"bbox": [round(v, 4) for v in sig.bbox], "volume": round(sig.volume, 3)}
                except ForgeCadError:
                    pass
        return json.dumps(out, default=str), False

    def undo_request(self) -> int:
        """Undo every command run for the last request; returns how many."""
        n = self.ran
        for _ in range(n):
            self.session.undo()
        self.ran = 0
        return n


def run(conversation: Conversation, client, text: str, on_text=None) -> str:
    """The whole request in one go (scripts and tests; the window steps it itself)."""
    conversation.ask(text)
    while True:
        said, calls = conversation.take(client.create(**conversation.request()))
        if said and on_text:
            on_text(said)
        if not calls:
            return said
        conversation.run_tools(calls)
