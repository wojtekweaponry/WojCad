# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyboard shortcuts you set: defaults, changes, conflicts, saving, carrying them over."""

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def window(tmp_path, monkeypatch, fake_kernel):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    made = []

    def make(path=None):
        w = MainWindow(fake_kernel, use_3d_viewport=False, shortcuts_path=str(path or tmp_path / "shortcuts.json"))
        made.append(w)
        return w
    yield make
    for w in made:
        w.session.document.dirty = False
        w.close()


def test_every_menu_command_listed_with_its_default_and_no_clashes(window):
    m = window().shortcuts
    assert len(m.commands) > 200
    assert m.keys("extrude") == "E" and m.keys("fill_pattern") == "" and m.keys("View/Front") == "1"
    assert m.commands["fill_pattern"]["menu"] == "Model"
    assert m.conflicts() == []                     # the defaults never share keys


def test_set_take_save_and_reload(window, tmp_path):
    from forgecad.ui.shortcuts import ShortcutError
    w = window()
    m = w.shortcuts
    m.set("fill_pattern", "Ctrl+Shift+F")
    assert w.act_fill_pattern.shortcut().toString() == "Ctrl+Shift+F"
    with pytest.raises(ShortcutError, match="already used by Extrude"):
        m.set("revolve", "E")
    assert m.set("revolve", "E", take=True) == "extrude"
    assert m.keys("extrude") == "" and w.act_extrude.shortcut().isEmpty()
    with pytest.raises(ShortcutError, match="one key combination"):
        m.set("revolve", "Ctrl+K, Ctrl+S")
    m.save()
    data = json.loads((tmp_path / "shortcuts.json").read_text())
    assert data["shortcuts"] == {"extrude": "", "fill_pattern": "Ctrl+Shift+F", "revolve": "E"}
    # a new window (the next session) starts with your keys
    again = window().shortcuts
    assert again.keys("revolve") == "E" and again.keys("extrude") == "" and again.keys("cut") == "Shift+E"
    # back to defaults: setting a default removes it from the file
    again.reset("extrude")
    again.set("revolve", "Shift+R")
    assert again.custom == {"fill_pattern": "Ctrl+Shift+F"}
    again.reset()
    assert again.custom == {} and again.keys("extrude") == "E"


def test_export_import_to_another_computer_and_bad_files(window, tmp_path):
    from forgecad.ui.shortcuts import ShortcutError
    m = window().shortcuts
    m.set("export_stl", "Ctrl+Alt+S")
    m.save(str(tmp_path / "carry.json"))
    data = json.loads((tmp_path / "carry.json").read_text())
    data["shortcuts"]["a_command_from_a_newer_version"] = "F9"
    (tmp_path / "carry.json").write_text(json.dumps(data))
    other = window(tmp_path / "other.json").shortcuts
    assert other.load(str(tmp_path / "carry.json")) == ["a_command_from_a_newer_version"]
    assert other.keys("export_stl") == "Ctrl+Alt+S"
    (tmp_path / "junk.json").write_text("{not json")
    with pytest.raises(ShortcutError, match="not a readable"):
        other.load(str(tmp_path / "junk.json"))
    # a broken file of your own: the window starts on the defaults and says so
    (tmp_path / "broken.json").write_text('{"format": "something-else"}')
    w = window(tmp_path / "broken.json")
    assert w.shortcuts.keys("extrude") == "E"


def test_the_shortcuts_window(window, tmp_path):
    from PySide6.QtGui import QKeySequence
    from forgecad.ui.shortcuts_dialog import ShortcutsDialog
    w = window()
    d = ShortcutsDialog(w.shortcuts, w)
    d.search.setText("fill pattern")
    visible = [r for r in range(d.table.rowCount()) if not d.table.isRowHidden(r)]
    assert [d.table.item(r, 0).text() for r in visible] == ["Fill Pattern (grid inside an outline)"]
    d.select("fill_pattern")
    d.keys.setKeySequence(QKeySequence("Ctrl+Shift+F"))
    d.set_current()
    assert w.act_fill_pattern.shortcut().toString() == "Ctrl+Shift+F"
    assert json.loads((tmp_path / "shortcuts.json").read_text())["shortcuts"] == {"fill_pattern": "Ctrl+Shift+F"}
    # pressing keys another command has: asked first; "no" leaves both alone
    d.ask_take = lambda keys, other: False
    d.select("revolve")
    d.keys.setKeySequence(QKeySequence("E"))
    d.set_current()
    assert w.shortcuts.keys("revolve") == "Shift+R" and "stays with Extrude" in d.status.text()
    d.ask_take = lambda keys, other: True
    d.set_current()
    assert w.shortcuts.keys("revolve") == "E" and "taken from Extrude" in d.status.text()
    d.ask_path = lambda save: str(tmp_path / "mine.json")
    d.export_file()
    d.reset_all()
    assert w.shortcuts.keys("extrude") == "E"
    d.import_file()
    assert w.shortcuts.keys("revolve") == "E"
    w.show_shortcut_list()
