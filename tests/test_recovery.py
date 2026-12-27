# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
"""Autosave / crash recovery with a stand-in lock."""
import os

import pytest

from forgecad.commands.modeling import AddRectangle, CreateExtrude, CreateSketch
from forgecad.document.recovery import RecoveryStore
from forgecad.document.session import Session

HELD: set[str] = set()


class FakeLock:
    """Process-wide lock table; 'crashing' = forgetting a lock without unlocking."""

    def __init__(self, path):
        self.path = path

    def try_lock(self):
        if self.path in HELD:
            return False
        HELD.add(self.path)
        return True

    def unlock(self):
        HELD.discard(self.path)


@pytest.fixture(autouse=True)
def clean_locks():
    HELD.clear()
    yield
    HELD.clear()


def model(kernel):
    s = Session(kernel)
    sid = s.execute(CreateSketch())["feature_id"]
    s.execute(AddRectangle(sketch_id=sid, x1=0, y1=0, x2=10, y2=20))
    s.execute(CreateExtrude(sketch_id=sid, distance=5))
    return s


def test_live_slots_are_not_offered_and_crashed_ones_are(fake_kernel, tmp_path):
    store = RecoveryStore(str(tmp_path / "rec"), FakeLock)
    s = model(fake_kernel)
    slot = store.open_slot()
    slot.write(s.document)
    assert store.orphans() == []            # its window is still running
    HELD.clear()                            # the process dies without cleaning up
    (entry,) = store.orphans()
    assert entry.name == "Untitled" and entry.original_path is None
    restored = store.restore(entry, fake_kernel)
    assert restored.document.dirty and restored.document.path is None
    assert restored.document.to_dict()["features"] == s.document.to_dict()["features"]
    assert restored.report.ok


def test_restore_points_back_at_the_original_file(fake_kernel, tmp_path):
    store = RecoveryStore(str(tmp_path / "rec"), FakeLock)
    s = model(fake_kernel)
    original = str(tmp_path / "bracket.fcad")
    s.save(original)
    s.execute(CreateSketch())               # unsaved change
    slot = store.open_slot()
    slot.write(s.document)
    HELD.clear()
    (entry,) = store.orphans()
    assert "bracket" in entry.describe()
    restored = store.restore(entry, fake_kernel)
    assert restored.document.path == original and restored.document.name == "bracket"
    assert len(restored.document.features) == 3
    # The original on disk is untouched until the user saves.
    assert len(Session.open(original, fake_kernel).document.features) == 2


def test_clean_close_and_save_leave_nothing(fake_kernel, tmp_path):
    folder = tmp_path / "rec"
    store = RecoveryStore(str(folder), FakeLock)
    slot = store.open_slot()
    slot.write(model(fake_kernel).document)
    slot.clear()
    assert not any(f.endswith((".fcad", ".json")) for f in os.listdir(folder))
    slot.write(model(fake_kernel).document)
    slot.close()
    assert os.listdir(folder) == []


def test_discard_and_unreadable_leftovers(fake_kernel, tmp_path):
    folder = tmp_path / "rec"
    store = RecoveryStore(str(folder), FakeLock)
    slot = store.open_slot()
    slot.write(model(fake_kernel).document)
    (folder / "junk.json").write_text("{broken")
    HELD.clear()
    entries = store.orphans()
    assert len(entries) == 1 and not (folder / "junk.json").exists()
    store.discard(entries[0])
    assert store.orphans() == [] and os.listdir(folder) == []


def test_newest_first(fake_kernel, tmp_path):
    import time
    store = RecoveryStore(str(tmp_path / "rec"), FakeLock)
    for name in ("first", "second"):
        s = model(fake_kernel)
        s.document.name = name
        store.open_slot().write(s.document)
        time.sleep(0.01)
    HELD.clear()
    assert [e.name for e in store.orphans()] == ["second", "first"]
