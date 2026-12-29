# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Claude panel: type a request, Claude makes the change through ForgeCAD commands,
and you carry on editing the result yourself. The network call runs off the main thread;
the commands run on it, through the session, so they are undoable like any other."""

from __future__ import annotations

import html
import logging

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout, QWidget)

from forgecad.ai import settings as ai_settings
from forgecad.ai.assistant import Conversation
from forgecad.ai.client import MODELS, AnthropicClient
from forgecad.core.errors import ForgeCadError

log = logging.getLogger(__name__)

PRIVACY = ("Your requests and a description of the open part (its features, sizes and parameters) are "
           "sent to Anthropic to get Claude's answer. Your files are not uploaded.")


class _Call(QObject):
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, client, payload):
        super().__init__()
        self.client, self.payload = client, payload

    def run(self):
        try:
            self.done.emit(self.client.create(**self.payload))
        except ForgeCadError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:                       # never let a thread take the program down
            log.exception("Claude request failed")
            self.failed.emit(f"The request to Claude failed ({type(exc).__name__}).")


class ClaudePanel(QWidget):
    changed = Signal()                  # commands ran: the window refreshes

    def __init__(self, session_getter, selection_getter=None, settings_path: str | None = None, parent=None):
        super().__init__(parent)
        self._session = session_getter
        self._selection = selection_getter
        self.settings_path = settings_path
        self.client_factory = self._client          # tests replace this
        self.synchronous = False                    # tests: no thread
        self.conversation = None
        self._thread = None
        self._busy = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.transcript = QTextBrowser()
        self.transcript.setOpenExternalLinks(False)
        lay.addWidget(self.transcript, 1)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Ask Claude: \"make the holes 8 mm\", \"a 60 x 40 x 6 bracket with two M5 "
                                      "holes 40 apart\"...  (Ctrl+Enter sends)")
        self.input.setMaximumHeight(90)
        lay.addWidget(self.input)
        row = QHBoxLayout()
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send)
        self.undo_button = QPushButton("Undo Claude's Changes")
        self.undo_button.clicked.connect(self.undo_changes)
        self.undo_button.setEnabled(False)
        self.new_button = QPushButton("New Chat")
        self.new_button.clicked.connect(self.new_chat)
        for b in (self.send_button, self.undo_button, self.new_button):
            row.addWidget(b)
        lay.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        QShortcut(QKeySequence("Ctrl+Return"), self.input, activated=self.send)
        self._note(PRIVACY)

    # ---- plumbing ---------------------------------------------------------------------------
    def _client(self):
        s = ai_settings.load(self.settings_path)
        return AnthropicClient(s["api_key"], s["model"])

    def _note(self, text: str, who: str = "") -> None:
        colour = {"you": "#1f4e79", "claude": "#145a32", "": "#7b7d7d"}[who]
        label = {"you": "You", "claude": "Claude", "": ""}[who]
        body = html.escape(text).replace("\n", "<br>")
        self.transcript.append(f'<p style="color:{colour}">' + (f"<b>{label}:</b> " if label else "") + body + "</p>")

    def session_changed(self) -> None:
        """A different document is open: start a fresh conversation about it."""
        self.conversation = None
        self.undo_button.setEnabled(False)

    def new_chat(self) -> None:
        self.session_changed()
        self.transcript.clear()
        self._note(PRIVACY)

    @property
    def busy(self) -> bool:
        return self._busy

    # ---- a request ------------------------------------------------------------------------
    def send(self, text: str | None = None) -> None:
        if self._busy:
            return
        text = (text if isinstance(text, str) else self.input.toPlainText()).strip()
        if not text:
            return
        try:
            client = self.client_factory()
        except ForgeCadError as exc:
            self.status.setText(str(exc))
            return
        session = self._session()
        if self.conversation is None or self.conversation.session is not session:
            self.conversation = Conversation(session, self._selection)
        self.input.clear()
        self._note(text, "you")
        self.conversation.ask(text)
        self._client_now = client
        self._set_busy(True)
        self._next()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.send_button.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        self.status.setText("Claude is working..." if busy else "")

    def _next(self) -> None:
        call = _Call(self._client_now, self.conversation.request())
        call.done.connect(self._on_reply)
        call.failed.connect(self._on_failed)
        if self.synchronous:
            call.run()
            return
        thread = QThread(self)
        call.moveToThread(thread)
        thread.started.connect(call.run)
        call.done.connect(thread.quit)
        call.failed.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        self._thread, self._call = thread, call          # keep references while it runs
        thread.start()

    def _on_reply(self, reply: dict) -> None:
        conv = self.conversation
        text, calls = conv.take(reply)
        if text:
            self._note(text, "claude")
        if not calls:
            self._finish()
            return
        try:
            conv.run_tools(calls)                         # on the main thread, through the session
        finally:
            self.changed.emit()
        for name, args, out in conv.log[-len(calls):]:
            if name == "run_command":
                self.status.setText(f"Ran {args.get('command')}...")
        self._next()

    def _on_failed(self, message: str) -> None:
        self._note(message)
        # the last user turn has no answer: drop it so the conversation stays well formed
        conv = self.conversation
        if conv is not None and conv.messages and conv.messages[-1]["role"] == "user":
            conv.messages.pop()
            if conv.messages and conv.messages[-1]["role"] == "assistant" and any(
                    b.get("type") == "tool_use" for b in conv.messages[-1]["content"]):
                conv.messages.pop()
        self._finish()

    def _finish(self) -> None:
        conv = self.conversation
        self._set_busy(False)
        if conv is not None and conv.ran:
            self.undo_button.setEnabled(True)
            self.status.setText(f"{conv.ran} change(s) made: they are in the feature tree; edit them, or Undo "
                                "Claude's Changes.")

    def undo_changes(self) -> None:
        if self.conversation is None or self._busy:
            return
        n = self.conversation.undo_request()
        self.changed.emit()
        self.undo_button.setEnabled(False)
        self._note(f"Undid {n} change(s) Claude made.")


class ClaudeSettingsDialog(QDialog):
    """The API key and model. The key is kept in your user data folder (only you can read
    it) or comes from ANTHROPIC_API_KEY."""

    def __init__(self, values: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Claude settings")
        form = QFormLayout(self)
        self.enabled = QCheckBox("Show the Claude panel")
        self.enabled.setChecked(bool(values.get("enabled", True)))
        form.addRow("", self.enabled)
        self.key = QLineEdit("" if values.get("key_from_env") else values.get("api_key", ""))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("From ANTHROPIC_API_KEY" if values.get("key_from_env") else "sk-ant-...")
        form.addRow("API key", self.key)
        hint = QLabel("Make a key at console.anthropic.com (API keys). Use costs a little per request, billed "
                      "to that account.")
        hint.setWordWrap(True)
        form.addRow("", hint)
        self.model = QComboBox()
        self.model.setEditable(True)                       # newer model names can be typed in
        for mid, label in MODELS:
            self.model.addItem(label, mid)
        i = self.model.findData(values.get("model"))
        if i >= 0:
            self.model.setCurrentIndex(i)
        elif values.get("model"):
            self.model.setEditText(values["model"])
        form.addRow("Model", self.model)
        note = QLabel(PRIVACY)
        note.setWordWrap(True)
        form.addRow("", note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._env = bool(values.get("key_from_env"))

    def values(self) -> dict:
        text = self.model.currentText()
        i = self.model.findText(text)
        model = self.model.itemData(i) if i >= 0 else text.strip()
        key = self.key.text().strip()
        return {"enabled": self.enabled.isChecked(), "api_key": key, "model": model,
                "key_from_env": self._env and not key}

