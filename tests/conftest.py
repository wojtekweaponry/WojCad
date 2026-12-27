# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wojtekweaponry and ForgeCAD contributors
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fakes import FakeKernel  # noqa: E402


@pytest.fixture
def fake_kernel():
    return FakeKernel()


@pytest.fixture
def occt_kernel():
    pytest.importorskip("OCP", reason="OCCT bindings (cadquery-ocp) are not installed")
    from forgecad.kernel.occt_kernel import OcctKernel
    return OcctKernel()
