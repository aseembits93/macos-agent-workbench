import jsonschema
import pytest

from macos_agent_workbench.mcp_server import step_schema


@pytest.mark.parametrize("action", [
    {"kind": "click", "x": 10, "y": 20},
    {"kind": "key", "keys": ["cmd", "s"]},
    {"kind": "type", "text": "=SUM(A2:A4)"},
    {"kind": "wait", "seconds": .5},
])
def test_mcp_action_references_resolve_at_tool_schema_root(action):
    jsonschema.validate({"action": action | {"observation_id": "current"}}, step_schema())


def test_mcp_rejects_stringified_or_extra_action_arguments():
    for payload in [{"action": '{"kind":"wait"}'},
                    {"action": {"kind": "click", "x": 1, "y": 2,
                                "observation_id": "current", "element_id": 42}}]:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(payload, step_schema())
