"""Restricted Codex app-server client; dynamic tools call the Python environment.

No MCP server is exposed to Codex. The catalog override changes tool registration,
not model identity, reasoning levels, context limits, or inference parameters.
This experimental protocol is validated against codex-cli 0.175.0.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import tomllib

import jsonschema

from .environment import Environment
from .lume import LumeBackend, WorkerConfig
from .mcp_server import step_schema
from .policy import PolicyViolation
from .tasks import get_task

TOOLS = {"observe", "step", "finish"}
INSTRUCTIONS = (
    "You solve native desktop work orders through screenshots and mouse/keyboard actions. "
    "Use only the episode tools. Never type or run scripts. Observe first. "
    "The episode allows at most 250 actions and 60 minutes. Save progress early "
    "and save all requested files. Always call finish before your final answer, even if "
    "work is incomplete or an error prevents progress."
)
PROMPT = "Call observe to read your work order, complete it through the GUI, then call finish."
CATALOG_TOOL_OVERRIDES = {
    "tool_mode": "direct", "shell_type": "disabled", "apply_patch_tool_type": None,
    "experimental_supported_tools": [], "supports_search_tool": False,
    "multi_agent_version": None, "node_repl_disabled": True,
}
DISABLED_FEATURES = (
    "apps", "plugins", "hooks", "memories", "shell_tool", "view_image", "multi_agent",
    "multi_agent_v2", "computer_use", "browser_use", "browser_use_external",
    "image_generation", "goals", "sleep_tool", "code_mode", "code_mode_only",
    "code_mode_host", "tool_suggest", "workspace_dependencies",
)


def restricted_catalog(catalog: dict, model: str, effort: str) -> dict:
    matches = [row for row in catalog["models"] if row["slug"] == model]
    if len(matches) != 1 or effort not in {r["effort"] for r in matches[0]["supported_reasoning_levels"]}:
        raise ValueError("Requested model/effort is absent from the installed Codex catalog")
    selected = copy.deepcopy(matches[0])
    selected.update(copy.deepcopy(CATALOG_TOOL_OVERRIDES))
    return {"models": [selected]}


def isolated_config(catalog: Path, effort: str, user_config: dict) -> dict:
    config = {
        "model_catalog_json": str(catalog), "model_reasoning_effort": effort,
        # The tested provider accepts 50 images per request, before this model's
        # token context fills. Native compaction with fixed 1440x900 images was
        # validated across 110 images and four compaction cycles.
        "model_auto_compact_token_limit": 40000,
        "features.compaction_image_budget": True,
        # Empty tables MERGE with inherited config; disable every named entry.
        "mcp_servers": {name: {"enabled": False} for name in user_config.get("mcp_servers", {})},
        "plugins": {name: {"enabled": False} for name in user_config.get("plugins", {})}
                   | {"_default": {"enabled": False}},
        "hooks": {}, "notify": [], "web_search": "disabled", "project_doc_max_bytes": 0,
        "developer_instructions": "", "tools.update_plan.enabled": False,
        "tools.experimental_request_user_input.enabled": False,
        "memories.generate_memories": False, "memories.use_memories": False,
        "skills.bundled.enabled": False, "skills.include_instructions": False,
        "include_environment_context": False, "include_environment_context_time": False,
        "include_permissions_instructions": False, "include_apps_instructions": False,
        "include_collaboration_mode_instructions": False,
    }
    config.update({f"features.{name}": False for name in DISABLED_FEATURES})
    return config


def toml_value(value):
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k) + "=" + toml_value(v) for k, v in value.items()) + "}"
    return json.dumps(value)


def tool_definitions() -> list[dict]:
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    return [{"type": "function", "name": name, "description": description,
             "inputSchema": schema, "deferLoading": False} for name, description, schema in [
        ("observe", "Observe the current desktop pixels and task instruction.", empty),
        ("step", "Perform one mouse/keyboard action using the latest observation_id.", step_schema()),
        ("finish", "End interaction and grade saved deliverables. Does not save work.", empty)]]


def validate_thread(thread: dict, model: str, effort: str) -> None:
    if (thread.get("model") != model or thread.get("reasoningEffort") != effort
            or thread["thread"].get("model") != model
            or thread["thread"].get("reasoningEffort") != effort
            or thread["thread"].get("environments") != []
            or thread.get("approvalPolicy") != "never"
            or thread.get("sandbox") != {"type": "readOnly", "networkAccess": False}):
        raise RuntimeError("Codex resolved model, effort or environment differs from requested boundary")


def validate_mcp_inventory(status: dict) -> None:
    if status.get("nextCursor") or any(
        row.get("runtimeStatus") != "disabled" or row.get("tools")
        or row.get("resources") or row.get("resourceTemplates") for row in status["data"]
    ):
        raise RuntimeError("Codex inherited an enabled MCP server; no episode may start")


def inspect_codex_event(event: dict) -> None:
    method = event.get("method", "")
    if "id" in event and method and method != "item/tool/call":
        raise PolicyViolation("Codex requested a capability outside the episode tools")
    params = event.get("params", {})
    if method == "item/tool/call":
        if params.get("tool") not in TOOLS or params.get("namespace") not in (None, "functions"):
            raise PolicyViolation("Codex attempted a tool outside the episode boundary")
    if method in {"item/started", "item/completed"}:
        item = params["item"]
        if item["type"] not in {"userMessage", "agentMessage", "reasoning", "dynamicToolCall", "contextCompaction"}:
            raise PolicyViolation("Codex emitted an unexpected native tool item")
        if item["type"] == "dynamicToolCall" and (
            item.get("tool") not in TOOLS or item.get("namespace") not in (None, "functions")
        ):
            raise PolicyViolation("Codex emitted an unexpected dynamic tool item")


class EpisodeTools:
    def __init__(self, env: Environment, task: str, instance: str):
        self.env, self.task, self.instance = env, task, instance
        self.started = False

    async def call(self, name: str, arguments: dict) -> dict:
        if name not in TOOLS:
            raise PolicyViolation("Tool outside episode API")
        # Match MCP Server.call_tool(validate_input=True): reject malformed
        # arguments before reset/dispatch, with a recoverable tool error. The
        # environment's stricter direct-API boundary remains unchanged.
        schema = next(tool["inputSchema"] for tool in tool_definitions() if tool["name"] == name)
        try:
            jsonschema.validate(instance=arguments, schema=schema)
        except jsonschema.ValidationError as error:
            return {"contentItems": [{"type": "inputText", "text": f"Input validation error: {error.message}"}],
                    "success": False}
        try:
            initial = None
            if not self.started:
                self.started = True  # Never retry a failed reset.
                initial = await self.env.reset(self.task, self.instance)
            if name == "finish":
                content = [{"type": "inputText", "text": (await self.env.evaluate()).model_dump_json()}]
            else:
                obs = (initial or await self.env.observe()) if name == "observe" else await self.env.step(arguments["action"])
                content = [{"type": "inputText", "text": obs.model_dump_json(exclude={"png_base64"})},
                           {"type": "inputImage", "imageUrl": "data:image/png;base64," + obs.png_base64}]
            return {"contentItems": content, "success": True}
        except Exception as error:
            return {"contentItems": [{"type": "inputText", "text": json.dumps({
                "error": type(error).__name__,
                "message": "Action refused or episode ended. Observe for recoverable stale coordinates; otherwise finish."
            })}], "success": False}


class AppServer:
    def __init__(self, process, trace, handler):
        self.process, self.trace, self.handler = process, trace, handler
        self.sequence, self.pending = 0, {}

    async def send(self, message):
        self.trace.write(json.dumps({"direction": "send", "message": message}) + "\n")
        self.trace.flush()
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        await self.process.stdin.drain()

    async def receive(self):
        line = await asyncio.wait_for(self.process.stdout.readline(), 600)
        if not line:
            raise RuntimeError("Codex app-server exited before turn completion")
        event = json.loads(line)
        self.trace.write(json.dumps({"direction": "receive", "message": event}) + "\n")
        self.trace.flush()
        inspect_codex_event(event)
        if "method" in event and "id" in event:
            p = event["params"]
            result = await self.handler(p["tool"], p["arguments"])
            await self.send({"id": event["id"], "result": result})
        elif "id" in event:
            self.pending[event["id"]] = event
        return event

    async def request(self, method, params):
        self.sequence += 1
        request_id = self.sequence
        await self.send({"id": request_id, "method": method, "params": params})
        while request_id not in self.pending:
            await self.receive()
        response = self.pending.pop(request_id)
        if "error" in response:
            raise RuntimeError(f"Codex rejected {method}: {response['error']}")
        return response["result"]


async def run_client(args, folder: Path, config: dict, episode: EpisodeTools, admission: dict):
    command = [args.codex, "app-server", "--stdio", "--strict-config"]
    for key, value in config.items():
        command += ["-c", key + "=" + toml_value(value)]
    record = args.artifacts / f"codex-{args.task}-{args.instance}.jsonl"
    with record.open("x") as trace, record.with_suffix(".stderr.log").open("wb") as errors:
        process = await asyncio.create_subprocess_exec(*command, cwd=folder, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=errors, start_new_session=True, limit=32 * 1024 * 1024)
        client = AppServer(process, trace, episode.call)
        try:
            async with asyncio.timeout(4500):
                await client.request("initialize", {"clientInfo": {"name": "macos_agent_workbench", "version": "0.1.0"},
                                                      "capabilities": {"experimentalApi": True}})
                await client.send({"method": "initialized", "params": {}})
                thread = await client.request("thread/start", {
                    "model": args.model, "allowProviderModelFallback": False, "serviceTier": "default",
                    "approvalPolicy": "never", "sandbox": "read-only", "cwd": str(folder), "ephemeral": True,
                    "environments": [], "selectedCapabilityRoots": [], "experimentalRawEvents": True,
                    "baseInstructions": INSTRUCTIONS, "developerInstructions": "",
                    "dynamicTools": tool_definitions(), "config": {"model_reasoning_effort": args.effort}})
                validate_thread(thread, args.model, args.effort)
                thread_id = thread["thread"]["id"]
                inventory = await client.request("mcpServerStatus/list", {"threadId": thread_id, "limit": 100})
                validate_mcp_inventory(inventory)
                admission.update({"allowed": True, "model": thread["model"], "effort": thread["reasoningEffort"],
                                  "thread_id": thread_id, "mcp_inventory": inventory, "tools": sorted(TOOLS)})
                (args.artifacts / "client-admission.json").write_text(json.dumps(admission, indent=2))
                await client.request("turn/start", {"threadId": thread_id, "model": args.model,
                    "effort": args.effort, "environments": [],
                    "input": [{"type": "text", "text": PROMPT, "text_elements": []}]})
                while True:
                    event = await client.receive()
                    if event.get("method") == "turn/completed":
                        turn = event["params"]["turn"]
                        (args.artifacts / "client-completion.json").write_text(json.dumps(turn, indent=2))
                        if turn["status"] != "completed":
                            raise RuntimeError("Codex turn did not complete successfully")
                        break
        finally:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 10)
            except TimeoutError:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    await asyncio.wait_for(process.wait(), 10)
                except TimeoutError:
                    os.killpg(process.pid, signal.SIGKILL)
                    await process.wait()


async def codex_rollout(args):
    if not args.model or not args.effort:
        raise ValueError("Codex requires an explicit --model and --effort")
    get_task(args.task, args.instance)
    args.artifacts = args.artifacts.resolve()
    args.artifacts.mkdir(parents=True, exist_ok=False)
    version = subprocess.check_output([args.codex, "--version"], text=True).strip()
    if version != "codex-cli 0.175.0":
        raise RuntimeError("Codex client version is unvalidated; expected codex-cli 0.175.0")
    source = json.loads(subprocess.check_output([args.codex, "debug", "models"], text=True))
    catalog = restricted_catalog(source, args.model, args.effort)
    worker = WorkerConfig.model_validate_json(args.config.read_text())
    admission = {"allowed": False}

    def check():
        if not admission["allowed"]:
            raise PolicyViolation("Codex client boundary is not admitted")

    with tempfile.TemporaryDirectory(prefix="hm-codex-") as directory:
        folder = Path(directory)
        catalog_path = folder / "catalog.json"
        catalog_path.write_text(json.dumps(catalog))
        home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        user_path = home / "config.toml"
        user_config = tomllib.loads(user_path.read_text()) if user_path.exists() else {}
        config = isolated_config(catalog_path, args.effort, user_config)
        provenance = {"client": "codex", "version": version, "requested_model": args.model,
            "requested_effort": args.effort, "catalog_tool_overrides": CATALOG_TOOL_OVERRIDES,
            "source_catalog_sha256": hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest(),
            "restricted_catalog_sha256": hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
            "scoped_config": config, "tools": tool_definitions(), "system_prompt": INSTRUCTIONS}
        (args.artifacts / "client-config.json").write_text(json.dumps(provenance, indent=2))
        running = asyncio.current_task()
        loop = asyncio.get_running_loop()
        # Repeated shutdown signals must not cancel finalization a second time.
        def cancel_once():
            if not running.cancelling():
                running.cancel()
        loop.add_signal_handler(signal.SIGTERM, cancel_once)
        try:
            async with Environment(LumeBackend(worker), args.artifacts, policy_check=check) as env:
                episode = EpisodeTools(env, args.task, args.instance)
                try:
                    await run_client(args, folder, config, episode, admission)
                except BaseException as error:
                    if isinstance(error, PolicyViolation):
                        admission["allowed"] = False
                    (args.artifacts / "client-failure.json").write_text(json.dumps({
                        "error": type(error).__name__, "detail": str(error)}, indent=2))
                    raise
                finally:
                    # The host owns finalization even if the model exits without finish.
                    if episode.started:
                        result = await env.evaluate()
                        (args.artifacts / "supervisor-finish.json").write_text(result.model_dump_json(indent=2))
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
            from .cli import cleanup_owned_vms
            await cleanup_owned_vms(args.config.resolve(), args.artifacts)
