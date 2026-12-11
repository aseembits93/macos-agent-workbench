"""Trusted regression: reset must start CuaDriver without a login-time launcher."""
import argparse
import asyncio
import json
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig


class NoLoginDriverBackend(LumeBackend):
    async def _boot(self, source, name):
        ip = await super()._boot(source, name)
        if source == self.config.golden:
            # Deliberately remove the startup shortcut only in this fresh clone.
            uid = (await self._ssh(ip, "id", "-u", "agent")).decode().strip()
            await self._ssh(ip, "sudo", self.config.guest_python, "-c", '''import subprocess,sys,time
job = 'gui/' + sys.argv[1] + '/ai.macosagentworkbench.driver-login'
subprocess.run(['launchctl', 'disable', job], check=True)
subprocess.run(['launchctl', 'bootout', job], check=False)
subprocess.run(['pkill', '-TERM', '-u', 'agent', '-x', 'cua-driver'], check=False)
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    if subprocess.run(['pgrep', '-u', 'agent', '-x', 'cua-driver'], capture_output=True).returncode == 1:
        break
    time.sleep(.1)
else:
    raise RuntimeError('Driver must be absent before the reset launch request')
''', uid)
        return ip


async def main(args):
    backend = NoLoginDriverBackend(WorkerConfig.model_validate_json(args.config.read_text()))
    async with Environment(backend, args.artifacts) as env:
        observation = await env.reset("campaign", "winter-01")
        guard = await backend.guard()
        assert guard.healthy and guard.attested and guard.foreground == "org.gimp.gimp"
        assert [observation.width, observation.height] == [1440, 900]
        (args.artifacts / "driver-start.json").write_text(json.dumps({
            "kind": "trusted_native_driver_start_regression_not_agent_attempt", "status": "passed",
            "login_launcher_disabled": True, "driver_absent_before_reset_launch": True,
            "actual_capture": [observation.width, observation.height],
            "guard_healthy": guard.healthy, "guard_attested": guard.attested}, indent=2))
        print("Reset launched the signed driver and captured GIMP without the login launcher")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
