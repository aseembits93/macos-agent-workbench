import copy
import asyncio
import json
from pathlib import Path
import signal
import tomllib
from types import SimpleNamespace

import pytest

from macos_agent_workbench.codex_client import (
    CATALOG_TOOL_OVERRIDES, EpisodeTools, inspect_codex_event, isolated_config,
    restricted_catalog, toml_value, validate_mcp_inventory, validate_thread,
)
from macos_agent_workbench.environment import Environment
from macos_agent_workbench.policy import PolicyViolation


def test_catalog_restriction_preserves_model_inference_metadata():
    model = {"slug": "example", "supported_reasoning_levels": [{"effort": "medium"}],
             "context_window": 100000, "shell_type": "shell", "tool_mode": "code_mode_only"}
    original = copy.deepcopy(model)
    selected = restricted_catalog({"models": [model]}, "example", "medium")["models"][0]
    assert model == original
    assert selected == original | CATALOG_TOOL_OVERRIDES
    with pytest.raises(ValueError):
        restricted_catalog({"models": [model]}, "unavailable", "medium")
    with pytest.raises(ValueError):
        restricted_catalog({"models": [model]}, "example", "high")


def test_inherited_mcp_entries_are_explicitly_disabled_without_credentials():
    user = {"mcp_servers": {"a.b": {"command": "sensitive"}, "node_repl": {"env": {"KEY": "secret"}}},
            "plugins": {"plugin@source": {"enabled": True}}}
    config = isolated_config(Path("/tmp/catalog.json"), "medium", user)
    assert config["mcp_servers"] == {"a.b": {"enabled": False}, "node_repl": {"enabled": False}}
    assert "secret" not in json.dumps(config)
    assert tomllib.loads("mcp_servers=" + toml_value(config["mcp_servers"]))["mcp_servers"] == config["mcp_servers"]


@pytest.mark.parametrize("event", [
    {"id": 1, "method": "item/commandExecution/requestApproval"},
    {"id": 1, "method": "item/tool/call", "params": {"tool": "exec_command"}},
    {"id": 1, "method": "item/tool/call", "params": {"tool": "observe", "namespace": "foreign"}},
    {"method": "item/started", "params": {"item": {"type": "commandExecution"}}},
    {"method": "item/completed", "params": {"item": {"type": "mcpToolCall"}}},
])
def test_unexpected_native_or_dynamic_tool_routes_are_rejected(event):
    with pytest.raises(PolicyViolation):
        inspect_codex_event(event)


def test_model_fallback_and_enabled_mcp_fail_before_reset():
    thread = {"model": "example", "reasoningEffort": "medium", "thread": {
        "model": "example", "reasoningEffort": "medium", "environments": []},
        "approvalPolicy": "never", "sandbox": {"type": "readOnly", "networkAccess": False}}
    validate_thread(thread, "example", "medium")
    with pytest.raises(RuntimeError):
        validate_thread(thread, "fallback", "medium")
    with pytest.raises(RuntimeError):
        validate_thread(thread, "example", "high")
    validate_mcp_inventory({"data": [{"runtimeStatus": "disabled", "tools": {}}]})
    with pytest.raises(RuntimeError):
        validate_mcp_inventory({"data": [{"runtimeStatus": "connected", "tools": {}}]})
    with pytest.raises(RuntimeError):
        validate_mcp_inventory({"data": [], "nextCursor": "uninspected-page"})


@pytest.mark.asyncio
async def test_tools_validate_before_reset_return_pixels_and_finalize_once(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        tools = EpisodeTools(env, "receivables-close", "close-01")
        with pytest.raises(PolicyViolation):
            await tools.call("shell", {})
        invalid = await tools.call("observe", {"path": "/private"})
        assert not invalid["success"]
        assert not tools.started
        result = await tools.call("observe", {})
        assert result["success"]
        assert result["contentItems"][1]["imageUrl"].startswith("data:image/png;base64,")
        metadata = json.loads(result["contentItems"][0]["text"])
        assert metadata["width"] == 1440 and "instruction" in metadata
        assert "png_base64" not in metadata
        first = await tools.call("finish", {})
        second = await tools.call("finish", {})
        assert first == second and backend.grades == 1
    assert backend.closed >= 1


@pytest.mark.asyncio
async def test_failed_reset_is_not_retried_and_error_does_not_leak_host_details(tmp_path):
    class BrokenEnvironment:
        calls = 0

        async def reset(self, *_):
            self.calls += 1
            raise RuntimeError("secret SSH path /private/credential")

        async def observe(self):
            raise RuntimeError("episode terminated")

    env = BrokenEnvironment()
    tools = EpisodeTools(env, "receivables-close", "close-01")
    result = await tools.call("observe", {})
    await tools.call("observe", {})
    assert env.calls == 1 and not result["success"]
    assert "private" not in json.dumps(result) and "secret" not in json.dumps(result)


@pytest.mark.asyncio
async def test_out_of_range_scroll_matches_mcp_rejection_and_episode_can_recover(backend, tmp_path):
    from mcp.server import Server
    from mcp import types
    from macos_agent_workbench.mcp_server import step_schema

    server = Server("validation-parity-test")
    dispatched = []

    @server.list_tools()
    async def definitions():
        return [types.Tool(name="step", inputSchema=step_schema())]

    @server.call_tool()
    async def dispatch(name, arguments):
        dispatched.append(arguments)
        return []

    invalid = {"action": {"kind": "scroll", "observation_id": "before-reset",
                          "x": 842, "y": 458, "direction": "up", "amount": 31}}
    req = types.CallToolRequest(method="tools/call", params=types.CallToolRequestParams(name="step", arguments=invalid))
    mcp_result = (await server.request_handlers[types.CallToolRequest](req)).root
    assert mcp_result.isError and not dispatched
    async with Environment(backend, tmp_path) as env:
        tools = EpisodeTools(env, "receivables-close", "close-01")
        refused = await tools.call("step", invalid)
        assert not refused["success"] and not tools.started
        assert refused["contentItems"][0]["text"] == mcp_result.content[0].text
        obs = await tools.call("observe", {})
        invalid["action"]["observation_id"] = json.loads(obs["contentItems"][0]["text"])["observation_id"]
        assert not (await tools.call("step", invalid))["success"]
        assert not backend.calls
        valid = copy.deepcopy(invalid)
        valid["action"]["amount"] = 20
        assert (await tools.call("step", valid))["success"]
        assert len(backend.calls) == 1
        result = await env.evaluate()
        assert result.actions == 1 and result.interaction_policy == "passed"


@pytest.mark.asyncio
async def test_repeated_shutdown_does_not_cancel_terminal_grading(backend, tmp_path, monkeypatch):
    from macos_agent_workbench import codex_client, cli

    catalog = {"models": [{"slug": "example", "supported_reasoning_levels": [{"effort": "medium"}]}]}
    monkeypatch.setattr(codex_client.subprocess, "check_output", lambda argv, **_: (
        "codex-cli 0.175.0" if "--version" in argv else json.dumps(catalog)))
    monkeypatch.setattr(codex_client, "LumeBackend", lambda _: backend)
    monkeypatch.setattr(codex_client, "isolated_config", lambda *_: {})
    config = tmp_path / "worker.json"
    config.write_text(json.dumps({key: "unused" for key in [
        "lume", "storage", "ssh_key", "known_hosts", "assets", "repository", "certification"]}))
    args = SimpleNamespace(model="example", effort="medium", codex="unused", config=config,
                           task="receivables-close", instance="close-01", artifacts=tmp_path / "run")
    ready, grading, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original_grade = backend.grade

    async def grade(*params):
        grading.set()
        await release.wait()
        return await original_grade(*params)

    async def client(_args, _folder, _config, tools, admission):
        admission["allowed"] = True
        await tools.call("observe", {})
        ready.set()
        await asyncio.Future()

    cleanup = []

    async def cleanup_owned(*_):
        cleanup.append(True)

    handlers = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "add_signal_handler", lambda sig, handler: handlers.update({sig: handler}))
    monkeypatch.setattr(loop, "remove_signal_handler", lambda _: None)
    monkeypatch.setattr(codex_client, "run_client", client)
    monkeypatch.setattr(cli, "cleanup_owned_vms", cleanup_owned)
    monkeypatch.setattr(backend, "grade", grade)
    task = asyncio.create_task(codex_client.codex_rollout(args))
    await asyncio.wait_for(ready.wait(), 5)
    handlers[signal.SIGTERM]()
    await asyncio.wait_for(grading.wait(), 5)
    handlers[signal.SIGTERM]()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    result = json.loads((args.artifacts / "supervisor-finish.json").read_text())
    assert result["infrastructure_error"] is None and backend.grades == 1
    assert backend.closed >= 2 and cleanup == [True]
