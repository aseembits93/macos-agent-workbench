from __future__ import annotations

import json
import asyncio

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import ImageContent, TextContent, Tool

from .environment import Environment
from .client_gate import ClientGate
from .models import ACTION_ADAPTER, Observation


def step_schema() -> dict:
    action = ACTION_ADAPTER.json_schema()
    definitions = action.pop("$defs", {})
    return {"type": "object", "$defs": definitions,
            "properties": {"action": action}, "required": ["action"],
            "additionalProperties": False}


def observation_content(obs: Observation) -> list:
    metadata = obs.model_dump(exclude={"png_base64"})
    return [TextContent(type="text", text=json.dumps(metadata)),
            ImageContent(type="image", mimeType="image/png", data=obs.png_base64)]


async def serve(env: Environment, task: str, instance: str, gate: ClientGate | None = None) -> None:
    """The agent sees exactly three tools. No lifecycle, paths, transport, or shell API."""
    server = Server("macos_agent_workbench-episode")
    initialized = False
    initialization_lock = asyncio.Lock()

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(name="observe", description="Observe the current desktop pixels and task instruction.",
                 inputSchema={"type": "object", "properties": {}, "additionalProperties": False}),
            Tool(name="step", description="Perform one mouse/keyboard action using the latest observation_id.",
                 inputSchema=step_schema()),
            Tool(name="finish", description="End interaction and grade saved deliverables. Does not save work.",
                 inputSchema={"type": "object", "properties": {}, "additionalProperties": False})]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list:
        nonlocal initialized
        try:
            initial_observation = None
            if gate and not (name == "finish" and initialized):
                await gate.wait()
            async with initialization_lock:
                if not initialized:
                    # A failed startup is terminal. finish must record that
                    # failure, not silently create another VM/episode.
                    initialized = True
                    initial_observation = await env.reset(task, instance)
            if name == "observe" and not arguments:
                return observation_content(initial_observation or await env.observe())
            if name == "step" and set(arguments) == {"action"}:
                return observation_content(await env.step(arguments["action"]))
            if name == "finish" and not arguments:
                return [TextContent(type="text", text=(await env.evaluate()).model_dump_json())]
            raise ValueError("Tool or arguments outside episode API")
        except Exception as error:
            # Do not expose driver payloads, guest paths, transport config, or traceback.
            return [TextContent(type="text", text=json.dumps({"error": type(error).__name__,
                "message": "Action refused or episode ended. Observe for recoverable stale coordinates; otherwise finish."}))]

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())

