"""Trusted negative test: revoke only a disposable clone's monitor consent."""
import argparse
import asyncio
import json
import time
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig
from macos_agent_workbench.policy import InfrastructureError


class MissingConsentBackend(LumeBackend):
    denied_state = None

    async def _boot(self, source, name):
        ip = await super()._boot(source, name)
        if source == self.config.golden:
            # This runs only through the freshly cloned guest's management SSH.
            # Neither the golden image nor the personal host is modified.
            before = json.loads(await self._ssh(ip, "sudo", "cat", "/var/run/macos_agent_workbench-monitor/status.json"))
            # The service is root-owned inside the task GUI session. Clear this
            # app's records in both contexts, never any other app's permission.
            await self._ssh(ip, "sudo", "/usr/bin/tccutil", "reset", "ListenEvent", "ai.macosagentworkbench.monitor")
            await self._ssh(ip, "sudo", "launchctl", "asuser", "502", "/usr/bin/tccutil",
                            "reset", "ListenEvent", "ai.macosagentworkbench.monitor")
            await self._ssh(ip, "sudo", "launchctl", "kickstart", "-k", "system/ai.macosagentworkbench.monitor")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                state = json.loads(await self._ssh(ip, "sudo", "cat", "/var/run/macos_agent_workbench-monitor/status.json"))
                if (state["service_id"] != before["service_id"]
                        and not state["input_access"] and not state["healthy"]):
                    self.denied_state = state
                    break
                await asyncio.sleep(.2)
            else:
                raise RuntimeError("Consent revocation prerequisite did not produce a denied monitor")
        return ip


async def main(args):
    backend = MissingConsentBackend(WorkerConfig.model_validate_json(args.config.read_text()))
    async with Environment(backend, args.artifacts) as env:
        try:
            await env.reset("receivables", "ar-01")
        except InfrastructureError as error:
            result = await env.evaluate()
            if backend.denied_state is None:
                raise AssertionError("Missing-consent test did not establish revoked consent") from error
            assert result.actions == 0 and result.interaction_policy == "unverified"
            assert result.termination_reason == "infrastructure_failure" and result.reward == 0
            (args.artifacts / "missing-consent.json").write_text(json.dumps({
                "kind": "trusted_negative_test_not_agent_attempt", "status": "passed",
                "monitor": backend.denied_state, "result": result.model_dump()}, indent=2))
            print("Missing consent rejected as infrastructure failure with zero actions")
        else:
            raise AssertionError("Reset admitted a monitor without Input Monitoring permission")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
