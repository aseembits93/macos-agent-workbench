import json
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize("present", [False, True])
def test_unavailable_recording_is_reported_without_aborting_collection(monkeypatch, tmp_path, present):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from collect_rollouts import verify_recording

    if present:
        (tmp_path / "screen.mkv").write_bytes(b"incomplete recording")

    def failed_probe(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout="{}", stderr="Invalid data found")

    monkeypatch.setattr(subprocess, "run", failed_probe)
    result = verify_recording(tmp_path)
    assert result["decode_passed"] is False
    assert result["reason"] == ("recording_invalid" if present else "recording_missing")
    assert json.loads((tmp_path / "recording-verification.json").read_text()) == result
