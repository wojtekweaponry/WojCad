# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Claude assistant, with a scripted stand-in for the API (no network in tests)."""

import json
import os

import pytest

from forgecad.ai import settings as ai_settings
from forgecad.ai.assistant import TOOLS, Conversation, describe, run
from forgecad.ai.client import AnthropicClient, AssistantError
from forgecad.document.session import Session
from forgecad.features.base import FeatureStatus

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class Scripted:
    """Plays back Claude's side: each step is a list of tool calls ([] = final text)."""

    def __init__(self, steps, final="Done."):
        self.steps, self.final, self.seen = list(steps), final, []

    def create(self, system, messages, tools, max_tokens=4096):
        self.seen.append(json.loads(json.dumps({"system": system, "messages": messages, "tools": tools})))
        if not self.steps:
            return {"content": [{"type": "text", "text": self.final}], "stop_reason": "end_turn"}
        calls = self.steps.pop(0)
        content = [{"type": "text", "text": "Working on it."}] + [
            {"type": "tool_use", "id": f"t{len(self.seen)}_{i}", "name": n, "input": a} for i, (n, a) in enumerate(calls)]
        return {"content": content, "stop_reason": "tool_use"}


PLATE = [
    [("describe_document", {})],
    [("run_command", {"command": "create_sketch", "params": {"plane": "XY"}})],
    [("run_command", {"command": "sketch_add_rectangle",
                      "params": {"sketch_id": "f1", "x1": 0, "y1": 0, "x2": 60, "y2": 40}})],
    [("run_command", {"command": "create_extrude", "params": {"sketch_id": "f1", "distance": 6}})],
]


def test_claude_builds_a_part_through_commands_on_occt(occt_kernel):
    s = Session(occt_kernel)
    client = Scripted(PLATE, final="Made a 60 x 40 x 6 mm plate.")
    conv = Conversation(s)
    said = run(conv, client, "a 60 x 40 x 6 plate")
    assert said == "Made a 60 x 40 x 6 mm plate."
    body = s.document.bodies()[-1]
    assert body.status == FeatureStatus.OK and occt_kernel.signature(body.result).volume == pytest.approx(14400.0)
    assert conv.ran == 3
    # what Claude was sent: the rules and the whole command catalogue (cached), three tools,
    # and each command's outcome with the body's size
    first = client.seen[0]
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "- create_extrude(" in first["system"][0]["text"] and [t["name"] for t in first["tools"]] == \
        [t["name"] for t in TOOLS]
    last_result = json.loads(client.seen[-1]["messages"][-1]["content"][0]["content"])
    assert last_result["status"] == "OK" and last_result["body"]["bbox"] == [0, 0, 0, 60, 40, 6]
    # edits go through the same commands; everything Claude did undoes in one go
    client2 = Scripted([[("run_command", {"command": "set_feature_params",
                                          "params": {"feature_id": body.id, "params": {"distance": 10.0}}})]])
    run(conv, client2, "make it 10 thick")
    assert occt_kernel.signature(s.document.bodies()[-1].result).bbox[5] == pytest.approx(10.0)
    assert conv.undo_request() == 1
    assert occt_kernel.signature(s.document.bodies()[-1].result).bbox[5] == pytest.approx(6.0)


def test_refusals_and_failures_go_back_to_claude(fake_kernel):
    s = Session(fake_kernel)
    client = Scripted([[("run_command", {"command": "no_such_command", "params": {}}),
                        ("run_command", {"command": "create_extrude", "params": {"sketch_id": "nope"}}),
                        ("undo_last", {}), ("other_tool", {})]])
    conv = Conversation(s, selection=lambda: "face on body F3: {\"select\": \"plane\"}")
    run(conv, client, "do something")
    results = client.seen[-1]["messages"][-1]["content"]
    assert all(r["is_error"] for r in results) and results[0]["content"].startswith("Refused")
    assert "Nothing of yours to undo" in results[2]["content"]
    assert "The user has selected: face on body F3" in client.seen[0]["messages"][0]["content"]
    assert s.document.features == [] and describe(s)["features"] == []


def test_client_needs_a_key_and_settings_keep_it_private(tmp_path, monkeypatch):
    with pytest.raises(AssistantError, match="No Claude API key"):
        AnthropicClient("")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = str(tmp_path / "claude.json")
    assert ai_settings.load(path)["api_key"] == ""
    ai_settings.save({"api_key": "test-key-not-real", "model": "claude-opus-5-6", "enabled": True}, path)
    if os.name == "posix":
        assert os.stat(path).st_mode & 0o077 == 0              # only you can read it
    assert ai_settings.load(path)["model"] == "claude-opus-5-6"
    # a key from the environment is used, never copied into the file
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key-not-real")
    ai_settings.save({"api_key": "", "model": "claude-sonnet-5-6"}, path)
    got = ai_settings.load(path)
    assert got["api_key"] == "env-key-not-real" and got["key_from_env"]
    ai_settings.save(got, path)
    assert json.loads(open(path).read())["api_key"] == ""


def test_the_claude_panel_in_the_window_on_occt(occt_kernel, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    win = MainWindow(occt_kernel, use_3d_viewport=False, shortcuts_path=str(tmp_path / "s.json"),
                     claude_settings=str(tmp_path / "claude.json"))
    panel = win.claude
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    panel.send("a plate")                               # no key yet: told where to set one
    assert "Claude Settings" in panel.status.text() and not panel.busy
    client = Scripted(PLATE, final="Made a 60 x 40 x 6 mm plate.")
    panel.client_factory = lambda: client
    panel.synchronous = True
    panel.input.setPlainText("a 60 x 40 x 6 plate")
    panel.send()
    assert "Made a 60 x 40 x 6 mm plate." in panel.transcript.toPlainText()
    assert win.session.document.bodies() and panel.undo_button.isEnabled() and not panel.busy
    win.session.undo()                                  # ordinary undo works on Claude's features too
    win.session.redo()
    panel.undo_changes()
    assert win.session.document.features == []
    # a network failure: said plainly, nothing half done, the next request works

    class Down:
        def create(self, **kw):
            raise AssistantError("Could not reach Claude (offline). Check the internet connection.")
    panel.client_factory = lambda: Down()
    panel.send("anything")
    assert "Could not reach Claude" in panel.transcript.toPlainText() and not panel.busy
    assert panel.conversation.messages == [] or panel.conversation.messages[-1]["role"] == "assistant"
    win.session.document.dirty = False
    win.new_document()                                  # another document: a fresh conversation
    assert panel.conversation is None
    win.session.document.dirty = False
    win.close()


def test_client_request_and_errors_against_a_local_server(monkeypatch):
    import threading
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    from http.server import BaseHTTPRequestHandler, HTTPServer
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            got.update(headers=dict(self.headers), body=body)
            if self.headers["x-api-key"] == "bad":
                code, out = 401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
            else:
                code, out = 200, {"content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn"}
            data = json.dumps(out).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1/messages"
    try:
        reply = AnthropicClient("good", "claude-sonnet-5-6", url=url).create([{"type": "text", "text": "s"}],
                                                                           [{"role": "user", "content": "x"}], TOOLS)
        assert reply["content"][0]["text"] == "hi"
        h = {k.lower(): v for k, v in got["headers"].items()}
        assert h["anthropic-version"] == "2026-10-21" and h["x-api-key"] == "good"
        assert got["body"]["model"] == "claude-sonnet-5-6" and "temperature" not in got["body"]
        with pytest.raises(AssistantError, match="key was refused.*invalid x-api-key"):
            AnthropicClient("bad", url=url).create([], [{"role": "user", "content": "x"}], TOOLS)
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(AssistantError, match="Could not reach Claude|too long"):
        AnthropicClient("k", url=f"http://127.0.0.1:{server.server_port}/v1/messages", timeout=2).create([], [], [])
