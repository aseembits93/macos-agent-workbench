from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import signal
import threading
from pathlib import Path

from .environment import Environment
from .lume import LumeBackend, WorkerConfig
from .tasks import get_task, manifest
from .client_gate import ClientGate, inspect_event, write_gate
from .codex_client import INSTRUCTIONS, PROMPT


def doctor(config_path: Path | None) -> dict:
    facts = {"platform": platform.system(), "architecture": platform.machine(),
             "python": platform.python_version(), "claude": shutil.which("claude"),
             "ffmpeg": shutil.which("ffmpeg"), "lume": shutil.which("lume")}
    for app in ("CuaDriver", "GIMP", "Numbers Creator Studio"):
        path = Path("/Applications") / f"{app}.app/Contents/Info.plist"
        if path.is_file():
            with path.open("rb") as stream:
                info = plistlib.load(stream)
            facts[app] = {"version": info.get("CFBundleShortVersionString"), "bundle_id": info.get("CFBundleIdentifier")}
    if config_path:
        config = WorkerConfig.model_validate_json(config_path.read_text())
        facts["worker_config"] = {"golden": config.golden, "verifier": config.verifier,
                                  "certification_present": Path(config.certification).is_file(),
                                  "ssh_key_present": Path(config.ssh_key).is_file()}
    facts["rollout_ready"] = False
    facts["note"] = "Host checks are not native VM certification. reset() enforces certification and guest preflight."
    return facts


async def server(args):
    from .mcp_server import serve
    config = WorkerConfig.model_validate_json(args.config.read_text())
    gate = ClientGate(args.client_gate) if args.client_gate else None
    running = asyncio.current_task()
    loop = asyncio.get_running_loop()
    # Let context-manager cleanup stop/delete the leased VM on client termination.
    loop.add_signal_handler(signal.SIGTERM, running.cancel)
    async with Environment(LumeBackend(config), args.artifacts,
                           policy_check=gate.check if gate else None) as env:
        await serve(env, args.task, args.instance, gate)


def claude_rollout(args):
    """The harness owns the environment; the signed-in client owns only a relay."""
    from .transport import OwnedAdapter
    config_path = args.config.resolve()
    get_task(args.task, args.instance)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    record = args.artifacts / f"claude-{args.task}-{args.instance}.jsonl"
    if record.exists():
        raise FileExistsError("Use a new artifacts directory to preserve previous failures")
    help_text = subprocess.check_output([args.claude, "--help"], text=True)
    if "--restricted" not in help_text or (args.effort and "--effort" not in help_text):
        raise RuntimeError("Claude must support --restricted to isolate unrelated configuration")
    with tempfile.TemporaryDirectory(prefix="hm-claude-") as directory:
        folder = Path(directory)
        gate_path = folder / "client-gate.json"
        server_command = [sys.executable, "-m", "macos_agent_workbench", "serve", "--config", str(config_path),
            "--task", args.task, "--instance", args.instance, "--artifacts", str(args.artifacts.resolve()),
            "--client-gate", str(gate_path)]
        owned = OwnedAdapter(folder, server_command, dict(os.environ))
        try:
            adapter = {"mcpServers": {"episode": {"command": sys.executable,
                "args": ["-m", "macos_agent_workbench", "relay", "--socket", str(owned.socket_path)]}}}
            mcp_path = folder / "mcp.json"
            mcp_path.write_text(json.dumps(adapter))
            tools = ["mcp__episode__observe", "mcp__episode__step", "mcp__episode__finish"]
            settings = {"disableAllHooks": True, "autoMemoryEnabled": False, "enabledPlugins": {}}
            command = [args.claude, "--restricted", "--setting-sources", "", "--strict-mcp-config",
                "--settings", json.dumps(settings), "--no-chrome", "--include-hook-events",
                "--mcp-config", str(mcp_path), "--tools", "", "--allowedTools", *tools,
                "--permission-mode", "dontAsk", "--disable-slash-commands", "--no-session-persistence",
                "--output-format", "stream-json", "--verbose", "--system-prompt",
                INSTRUCTIONS, "-p", PROMPT]
            if args.model:
                command += ["--model", args.model]
            if args.effort:
                command += ["--effort", args.effort]
            (args.artifacts / "client-config.json").write_text(json.dumps({
                "client": "claude", "requested_model": args.model, "requested_effort": args.effort,
                "tools": tools, "system_prompt": INSTRUCTIONS, "command": command}, indent=2))
            with record.open("wb") as stream, record.with_suffix(".stderr.log").open("wb") as errors:
                process = subprocess.Popen(command, cwd=folder, stdout=subprocess.PIPE, stderr=errors,
                    start_new_session=True,
                    env=os.environ | {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
                                      "CLAUDE_CODE_DISABLE_ORG_MEMORY": "1", "MCP_TOOL_TIMEOUT": "600000", "MCP_TIMEOUT": "120000"})
                def stop():
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGTERM)
                timer = threading.Timer(4500, stop)
                timer.start()
                try:
                    for line in process.stdout:
                        stream.write(line)
                        stream.flush()
                        event = json.loads(line)
                        if inspect_event(event, set(tools)):
                            if args.model and event.get("model") != args.model:
                                raise RuntimeError("Claude resolved a different model than requested")
                            (args.artifacts / "client-admission.json").write_text(json.dumps({
                                "allowed": True, "model": event.get("model"), "tools": event.get("tools"),
                                "requested_effort": args.effort,
                                "version": event.get("claude_code_version")}, indent=2))
                            write_gate(gate_path, True)
                    exit_code = process.wait(timeout=30)
                except BaseException:
                    write_gate(gate_path, False)
                    stop()
                    raise
                finally:
                    timer.cancel()
                    if process.poll() is None:
                        stop()
                        try:
                            process.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
            validate_claude_inventory(record, set(tools))
            # Client exit cannot kill the actual environment. The trusted owner
            # requests terminal evaluation, including after an omitted finish.
            # This is idempotent when the model has already called finish.
            if list(args.artifacts.glob("*/actions.jsonl")):
                response = owned.finish()
                (args.artifacts / "supervisor-finish.json").write_text(json.dumps(response, indent=2))
                if not list(args.artifacts.glob("*/result.json")):
                    raise RuntimeError("Terminal evaluation did not produce a retained result")
            print(json.dumps({"transcript": str(record), "exit_code": exit_code}))
        except BaseException as error:
            write_gate(gate_path, False)
            failure = {"error": type(error).__name__, "detail": str(error)}
            if list(args.artifacts.glob("*/actions.jsonl")):
                try:
                    response = owned.finish()
                    (args.artifacts / "supervisor-finish.json").write_text(json.dumps(response, indent=2))
                except Exception as finish_error:
                    failure["finalization_error"] = str(finish_error)
            (args.artifacts / "client-failure.json").write_text(json.dumps(failure, indent=2))
            raise
        finally:
            write_gate(gate_path, False)
            owned.close()
            shutil.copyfile(folder / "adapter.stderr.log", args.artifacts / "adapter.stderr.log")
            asyncio.run(cleanup_owned_vms(config_path, args.artifacts))


async def cleanup_owned_vms(config_path: Path, artifacts: Path) -> None:
    """Last-resort fencing after the owned adapter process has exited."""
    import fcntl
    import re
    config = WorkerConfig.model_validate_json(config_path.read_text())
    names = [f"hm-{kind}-{path.name}" for path in artifacts.iterdir()
             if path.is_dir() and re.fullmatch(r"[0-9a-f]{32}", path.name)
             for kind in ["episode", "verifier"]
             if (Path(config.storage) / f"hm-{kind}-{path.name}").is_dir()]
    if not names:
        return
    backend = LumeBackend(config)
    lease = (Path(config.storage) / ".macos_agent_workbench-worker.lock").open("a+")
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backend._lease = lease
        for name in names:
            backend._vm = name
            await backend._destroy()
        (artifacts / "supervisor-cleanup.json").write_text(json.dumps({"removed_owned_vms": names}, indent=2))
    finally:
        await backend.close()
        if backend._lease is None:
            lease.close()


def validate_claude_inventory(record: Path, allowed: set[str]) -> None:
    initialized = False
    for line in record.read_text().splitlines():
        row = json.loads(line)
        initialized = inspect_event(row, allowed) or initialized
    if not initialized:
        raise RuntimeError("Claude did not record an initialization inventory")


def main():
    parser = argparse.ArgumentParser(description="AgentWorkbench macOS GUI environment")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("doctor")
    p.add_argument("--config", type=Path)
    sub.add_parser("tasks")
    relay_parser = sub.add_parser("relay", help=argparse.SUPPRESS)
    relay_parser.add_argument("--socket", type=Path, required=True)
    for name in ("serve", "rollout"):
        p = sub.add_parser(name)
        p.add_argument("--config", type=Path, required=True)
        p.add_argument("--task", choices=["receivables", "receivables-close", "campaign"], required=True)
        p.add_argument("--instance", required=True)
        p.add_argument("--artifacts", type=Path, default=Path("episodes"))
        if name == "serve":
            p.add_argument("--client-gate", type=Path, help=argparse.SUPPRESS)
        if name == "rollout":
            p.add_argument("--client", choices=["claude", "codex"], default="claude")
            p.add_argument("--claude", default="claude")
            p.add_argument("--codex", default="codex")
            p.add_argument("--model")
            p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    args = parser.parse_args()
    if args.command == "doctor":
        print(json.dumps(doctor(args.config), indent=2))
    elif args.command == "tasks":
        print(json.dumps(manifest(), indent=2))
    elif args.command == "relay":
        from .transport import relay
        relay(args.socket)
    elif args.command == "serve":
        asyncio.run(server(args))
    elif args.command == "rollout":
        if args.client == "codex":
            from .codex_client import codex_rollout
            asyncio.run(codex_rollout(args))
        else:
            claude_rollout(args)

