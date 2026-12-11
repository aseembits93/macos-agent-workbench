"""Regressions for real native window states, without issuing any input."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import macos_agent_workbench.close_verifier as verifier


@pytest.fixture
def native_windows(monkeypatch):
    path = Path(__file__).parent / "fixtures/nonmodal-window-state.json"
    windows = json.loads(path.read_text())
    elapsed = [0.0]
    monkeypatch.setattr(verifier, "time", SimpleNamespace(
        monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)))
    monkeypatch.setattr(verifier, "driver_call", lambda tool, args, **kwargs: windows)
    return windows


def test_nonmodal_numbers_tip_does_not_hide_the_verification_document(native_windows, tmp_path):
    session = verifier.NativeSession(Path("unused.js"), tmp_path)
    target = session.ready_window(Path("cutoff.numbers"))
    assert target["title"] == "cutoff.numbers"
    # The retained native failure had a teaching popover above the document.
    assert any(w["is_on_screen"] and w["z_index"] > target["z_index"]
               for w in native_windows["windows"])


def test_ambiguous_verification_windows_fail_closed(native_windows, tmp_path):
    target = next(w for w in native_windows["windows"] if w["title"] == "cutoff.numbers")
    duplicate = copy.deepcopy(target)
    duplicate["window_id"] += 1000
    native_windows["windows"].append(duplicate)
    with pytest.raises(verifier.NativeRefreshUnavailable, match="stably visible"):
        verifier.NativeSession(Path("unused.js"), tmp_path).ready_window(Path("cutoff.numbers"))
