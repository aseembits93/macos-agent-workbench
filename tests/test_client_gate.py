import json
from pathlib import Path

import pytest

from macos_agent_workbench.client_gate import ClientGate, TOOLS, inspect_event, write_gate
from macos_agent_workbench.cli import validate_claude_inventory
from macos_agent_workbench.policy import PolicyViolation


def test_real_restricted_probe_inventory():
    path = Path(__file__).resolve().parents[1] / "evidence/integration/claude-restricted-probe.jsonl"
    validate_claude_inventory(path, TOOLS)


@pytest.mark.parametrize("row", [
    {"type": "system", "subtype": "init", "tools": [*TOOLS, "Bash"]},
    {"type": "system", "subtype": "init", "tools": []},
    {"type": "system", "subtype": "hook_started"},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
])
def test_client_boundary_fails_closed(row):
    with pytest.raises(PolicyViolation):
        inspect_event(row)


@pytest.mark.asyncio
async def test_gate_pending_approved_and_revoked(tmp_path):
    gate = ClientGate(tmp_path / "gate.json")
    with pytest.raises(PolicyViolation):
        await gate.wait(timeout=.001)
    write_gate(gate.path, True)
    await gate.wait()
    write_gate(gate.path, False)
    with pytest.raises(PolicyViolation):
        gate.check()
    gate.path.write_text(json.dumps({"allowed": "true"}))
    with pytest.raises(PolicyViolation):
        gate.check()
