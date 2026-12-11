import io
import tarfile

import pytest
from pydantic import ValidationError

from macos_agent_workbench.files import extract_artifacts
from macos_agent_workbench.models import ACTION_ADAPTER
from macos_agent_workbench.policy import PolicyViolation, check_action, driver_call, verify_delivery


@pytest.mark.parametrize("keys", [["cmd", "space"], ["cmd", "tab"], ["ctrl", "up"], ["cmd", "option", "escape"]])
def test_launch_keys_rejected(keys):
    action = ACTION_ADAPTER.validate_python({"kind": "key", "keys": keys, "observation_id": "a"})
    with pytest.raises(PolicyViolation):
        check_action(action, 1440, 900)


@pytest.mark.parametrize("payload", [
    {"kind": "type", "text": "x\n"}, {"kind": "wait", "seconds": float("inf")},
    {"kind": "click", "x": True, "y": 1}, {"kind": "key", "keys": ["command", "c"]}])
def test_schema_limits(payload):
    with pytest.raises(ValidationError):
        ACTION_ADAPTER.validate_python(payload | {"observation_id": "a"})


def test_typing_constructs_only_desktop_route():
    action = ACTION_ADAPTER.validate_python({"kind": "type", "text": "=1+2", "observation_id": "a"})
    assert driver_call(action) == ("type_text", {"scope": "desktop", "text": "=1+2", "delay_ms": 5})


def test_pinned_runtime_public_delivery_contract():
    native = {"effect": "unverifiable", "route": "global_input",
              "delivery": {"mode": "not_applicable"}}
    for tool in ["click", "move_cursor", "drag", "scroll", "type_text", "press_key", "hotkey"]:
        assert verify_delivery(tool, {"structuredContent": native}) == native
    for change in [{"route": "accessibility"}, {"route": "synthetic_events"},
                   {"delivery": {"mode": "background"}}, {"effect": "confirmed"},
                   {"path": "hid"}]:
        with pytest.raises(PolicyViolation):
            verify_delivery("type_text", {"structuredContent": native | change})


@pytest.mark.parametrize("name,link", [("../escape", False), ("/absolute", False), ("winter-release.xcf", True), ("unexpected", False)])
def test_artifact_archive_boundary(tmp_path, name, link):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        info = tarfile.TarInfo(name)
        if link:
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
        archive.addfile(info)
    with pytest.raises(ValueError):
        extract_artifacts(stream.getvalue(), tmp_path / "saved", ("winter-release.xcf",))
