"""Replace model_action with your policy. No agent framework dependency."""
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig


async def episode(model_action, config_path: Path, task="receivables-close", instance="close-01"):
    config = WorkerConfig.model_validate_json(config_path.read_text())
    async with Environment(LumeBackend(config)) as env:
        observation = await env.reset(task, instance)
        while True:
            action = await model_action(observation.model_dump())
            if action is None:
                break
            observation = await env.step(action)
            if observation.action_status == "terminated":
                break
        # Terminal training reward is zero for policy violations or unverified episodes.
        return await env.evaluate()

