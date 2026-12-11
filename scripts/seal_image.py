"""Flush and shut down an already cleaned golden candidate before cloning it.

Stopping the host VM process immediately after cleanup can lose guest writes.
This trusted provisioning tool requests a real guest shutdown and waits for it.
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

from macos_agent_workbench.lume import LumeBackend, WorkerConfig
from macos_agent_workbench.policy import InfrastructureError


async def main(args):
    config = WorkerConfig.model_validate_json(args.config.read_text())
    backend = LumeBackend(config)
    info = await backend._info(args.vm)
    if info["status"] != "running" or not info.get("ipAddress"):
        raise RuntimeError("The candidate must be running and reachable for guest shutdown")
    check = '''from pathlib import Path
assert Path('/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM').is_file()
assert not Path('/Users/agent/Desktop/input').exists()
assert not list(Path('/Users/agent/Desktop/output').iterdir())
'''
    if args.role == "verifier":
        check += '''assert Path('/Library/AgentWorkbenchVerifier/VERIFIER_IMAGE').is_file()
assert not Path('/Library/AgentWorkbenchVerifier/saved').exists()
assert not Path('/Library/AgentWorkbenchVerifier/work').exists()
'''
    else:
        check += '''assert Path('/Library/AgentWorkbench/ROLLOUT_IMAGE').is_file()
assert Path('/Library/AgentWorkbench/certification.json').is_file()
assert not Path('/Library/AgentWorkbench/PROVISIONING_CONSENT').exists()
assert not Path('/Library/AgentWorkbenchVerifier').exists()
assert not Path('/Library/AgentWorkbench/EventProbe.app').exists()
'''
    await backend._ssh(info["ipAddress"], "sudo", config.guest_python, "-c", check)
    await backend._ssh(info["ipAddress"], "sudo", "/bin/sync")
    try:
        await backend._ssh(info["ipAddress"], "sudo", "/sbin/shutdown", "-h", "now", timeout=15)
    except (InfrastructureError, TimeoutError):
        # SSH may close as its own guest is halted. The host state below is the
        # required completion condition; an SSH disconnect alone is insufficient.
        pass
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if (await backend._info(args.vm))["status"] == "stopped":
            print(json.dumps({"vm": args.vm, "role": args.role, "guest_shutdown": "complete"}))
            return
        await asyncio.sleep(1)
    raise RuntimeError("Guest shutdown did not complete; candidate is not sealed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--vm", required=True)
    parser.add_argument("--role", choices=["rollout", "verifier"], required=True)
    asyncio.run(main(parser.parse_args()))
