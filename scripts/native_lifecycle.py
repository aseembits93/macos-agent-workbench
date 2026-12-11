"""Trusted adversarial lifecycle tests on real clones; these are NOT agent attempts.

The host deliberately injects a gold fixture and launches a prohibited app to
test policy-gated reward, then checks a clean reset into a different instance.
Management calls below are test-oracle privileges never exposed to the agent.
"""
import argparse
import asyncio
import hashlib
import json
import time
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig


async def main(args):
    config = WorkerConfig.model_validate_json(args.config.read_text())
    backend = LumeBackend(config)
    evidence = {"kind": "trusted_native_lifecycle_test_not_agent_attempt", "checks": {}}
    args.artifacts.mkdir(parents=True, exist_ok=True)
    try:
        async with Environment(backend, args.artifacts, max_actions=1) as env:
            observation = await env.reset("receivables", "ar-01")
            first_vm = backend._vm
            evidence["checks"]["native_observation"] = [observation.width, observation.height]
            # Inject correct work and dirt through the trusted adversarial oracle.
            gold = Path(config.assets) / "receivables/ar-01/gold.numbers"
            await backend._ssh(backend._ip, "sudo", "tee",
                "/Users/agent/Desktop/output/receivables-close.numbers", input=gold.read_bytes())
            await backend._ssh(backend._ip, "sudo", "touch", "/Users/agent/Desktop/output/dirty-marker")
            await backend._ssh(backend._ip, "sudo", "launchctl", "asuser", "502", "sudo", "-H", "-u", "agent",
                               "open", "-a", "Terminal")
            deadline = time.monotonic() + 10
            while env._state == "active" and time.monotonic() < deadline:
                await asyncio.sleep(.2)
            result = await env.evaluate()
            evidence["policy_gate"] = result.model_dump()
            assert result.interaction_policy == "violated" and result.artifact_score == 1
            assert result.reward == 0 and not result.strict_success and result.infrastructure_error is None
            evidence["checks"]["correct_artifact_policy_violation_zero_reward"] = True
            assert await env.evaluate() is result
            evidence["checks"]["cached_evaluation"] = True

            observation = await env.reset("receivables", "ar-02")
            assert backend._vm != first_vm
            output = await backend._ssh(backend._ip, "sudo", "ls", "-A", "/Users/agent/Desktop/output")
            assert not output.strip()
            evidence["checks"]["dirty_state_removed"] = True
            source = await backend._ssh(backend._ip, "sudo", "cat", "/Users/agent/Desktop/input/receivables.numbers")
            expected = (Path(config.assets) / "receivables/ar-02/receivables.numbers").read_bytes()
            assert hashlib.sha256(source).digest() == hashlib.sha256(expected).digest()
            evidence["checks"]["cross_instance_isolation"] = True
            observation = await env.step({"kind": "wait", "seconds": .1,
                                          "observation_id": observation.observation_id})
            assert observation.action_status == "terminated"
            result = await env.evaluate()
            evidence["limited_episode"] = result.model_dump()
            assert result.termination_reason == "action_limit" and result.interaction_policy == "passed"
            assert result.infrastructure_error is None
            evidence["checks"]["native_action_limit"] = True
            await env.close()
            await env.close()
            assert backend._vm is None and backend._lease is None
            evidence["checks"]["idempotent_cleanup"] = True
        evidence["status"] = "passed"
    finally:
        (args.artifacts / "lifecycle.json").write_text(json.dumps(evidence, indent=2))
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
