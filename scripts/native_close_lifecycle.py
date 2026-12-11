"""Exercise all three native starts and package collection through fresh VMs.

Gold injection is a trusted test oracle, never an agent attempt. Uses a native
Numbers package to test the same collection path as normal ZIP documents.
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
    record = {"kind": "trusted_native_lifecycle_not_agent_rollout", "checks": {}, "results": []}
    args.artifacts.mkdir(parents=True, exist_ok=False)
    try:
        async with Environment(backend, args.artifacts) as env:
            for index in range(1, 4):
                ident = f"close-{index:02d}"
                task = get_task("receivables-close", ident)
                obs = await env.reset(task.task_id, ident)
                assert (obs.width, obs.height) == (1440, 900)
                data = await backend._ssh(backend._ip, "cat", "/Users/agent/Desktop/input/month-end.numbers")
                original = (Path(config.assets) / "receivables-close" / ident / "month-end.numbers").read_bytes()
                assert hashlib.sha256(data).digest() == hashlib.sha256(original).digest()
                assert not (await backend._ssh(backend._ip, "sudo", "ls", "-A", "/Users/agent/Desktop/output")).strip()
                record["checks"][f"{ident}_native_start_and_clean_output"] = True
                await env.step({"kind": "key", "keys": ["escape"], "observation_id": obs.observation_id})
                if index == 1:
                    archive = io.BytesIO()
                    with tarfile.open(fileobj=archive, mode="w") as package:
                        package.add(args.gold, arcname=task.deliverables[0])
                    await backend._ssh(backend._ip, "sudo", "tar", "-xf", "-", "-C", "/Users/agent/Desktop/output",
                                       input=archive.getvalue())
                    await backend._ssh(backend._ip, "sudo", "touch", "/Users/agent/Desktop/output/dirty-marker")
                result = await env.evaluate()
                record["results"].append(result.model_dump())
                assert result.infrastructure_error is None and result.interaction_policy == "passed"
                assert result.artifact_score == result.reward == (1 if index == 1 else 0)
                assert result.strict_success == (index == 1)
                assert await env.evaluate() is result
                directory = args.artifacts / result.episode_id
                assert verify_chain(directory / "actions.jsonl", (directory / "audit-root.txt").read_text().strip())
                record["checks"][f"{ident}_evaluation_and_audit"] = True
                if index == 1:
                    assert (directory / "saved" / task.deliverables[0]).is_dir()
                    record["checks"]["native_package_collected_and_verified"] = True
        assert backend._vm is None and backend._lease is None
        record["checks"]["cleanup"] = True
        record["status"] = "passed"
    finally:
        (args.artifacts / "lifecycle.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
