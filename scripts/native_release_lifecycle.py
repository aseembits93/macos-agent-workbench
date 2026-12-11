"""Trusted release fixture through real reset, collection, verifier VM and cleanup.

Gold injection is a test oracle and is never counted as an agent rollout.
"""
import argparse
import asyncio
import hashlib
import io
import json
import tarfile
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.audit import verify_chain
from macos_agent_workbench.lume import LumeBackend, WorkerConfig
from macos_agent_workbench.tasks import get_task


async def main(args):
    config = WorkerConfig.model_validate_json(args.config.read_text())
    backend = LumeBackend(config)
    record = {"kind": "trusted_native_lifecycle_not_agent_rollout", "checks": {}}
    args.artifacts.mkdir(parents=True, exist_ok=False)
    task = get_task("campaign", args.instance)
    assets = "campaign-refinement" if args.instance == "release-02" else "campaign-release"
    try:
        async with Environment(backend, args.artifacts) as env:
            obs = await env.reset(task.task_id, task.instance_id)
            assert (obs.width, obs.height) == (1440, 900)
            data = await backend._ssh(backend._ip, "cat", "/Users/agent/Desktop/input/campaign-master.xcf")
            original = (Path(config.assets) / assets / "campaign-master.xcf").read_bytes()
            assert hashlib.sha256(data).digest() == hashlib.sha256(original).digest()
            record["checks"]["correct_native_starting_state"] = True
            await env.step({"kind": "key", "keys": ["escape"], "observation_id": obs.observation_id})
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as package:
                for name in task.deliverables:
                    package.add(Path(config.assets) / assets / "gold" / name, arcname=name)
            await backend._ssh(backend._ip, "sudo", "tar", "-xf", "-", "-C", "/Users/agent/Desktop/output",
                               input=archive.getvalue())
            result = await env.evaluate()
            record["gold_result"] = result.model_dump()
            assert result.strict_success and result.reward == result.artifact_score == 1
            assert result.infrastructure_error is None and result.interaction_policy == "passed"
            directory = args.artifacts / result.episode_id
            assert {p.name for p in (directory / "saved").iterdir()} == set(task.deliverables)
            assert verify_chain(directory / "actions.jsonl", (directory / "audit-root.txt").read_text().strip())
            assert await env.evaluate() is result
            record["checks"]["all_deliverables_independently_verified"] = len(task.deliverables)
            record["checks"]["audit_and_cached_evaluation"] = True
            await env.reset(task.task_id, task.instance_id)
            output = await backend._ssh(backend._ip, "sudo", "ls", "-A", "/Users/agent/Desktop/output")
            assert not output.strip()
            empty = await env.evaluate()
            record["empty_result"] = empty.model_dump()
            assert empty.reward == empty.artifact_score == 0 and not empty.strict_success
            assert empty.infrastructure_error is None and empty.interaction_policy == "passed"
            record["checks"]["clean_reset_and_missing_delivery_zero"] = True
        assert backend._vm is None and backend._lease is None
        record["checks"]["cleanup"] = True
        record["status"] = "passed"
    finally:
        (args.artifacts / "lifecycle.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--instance", choices=["release-01", "release-02"], default="release-02")
    asyncio.run(main(parser.parse_args()))
