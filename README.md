# AgentWorkbench macOS work-order environment

An agent-independent Python environment for two original native macOS tasks: a Numbers accounts-receivable close and a GIMP campaign release. It exposes pixels and a fixed mouse/keyboard action schema, runs isolated Lume clones, and grades saved deliverables separately from the interaction audit.

The [submission writeup](docs/response.md) maps the assignment to implementation, validation, observed failures and limits.

The current tasks are a [month-end receivables close](docs/numbers-close.md) with three distinct starting states and a [three-format campaign release](docs/campaign-refinement.md). Numbers requires reusable financial formulas, traceable exceptions, reconciliation and two new native pivots. GIMP requires seven coordinated deliverables, a nondestructive product mask and matching exports. Instructions leave implementation and composition choices open within published requirements.

Native calibration covers [18 Numbers cases](evidence/native/numbers-close/calibration-final/calibration.json) and [27 GIMP cases](evidence/native/campaign-refinement/calibration-final-02/summary.json), including alternative valid solutions, partial work and unsuccessful outcomes. These scripted fixtures are separate from the [retained agent result](evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/result.json). Run the checks below for the current host test and lint results.

This public copy renames package, service and path identifiers in the compact historical evidence. Hashes recorded by those earlier runs describe their original private source and do not certify this renamed copy. Rebuild and certify new VM images before running new episodes.

At the submission cutoff, the retained Codex gpt-6-sol medium close-02 run earned 0.50347404 artifact credit and reward, with a passing audit and no infrastructure error. The user stopped close-03 before any action and cancelled the unstarted GIMP rerun. The [partial-solution case study](docs/trajectory-codex-close-02.md) explains concrete saved failures and recovery. This is a single-worker prototype, and the 100-rollout architecture is a design.

```sh
uv sync --frozen --all-extras
uv run pytest -q
uv run macos-agent-workbench tasks
uv run macos-agent-workbench doctor
```

The repository includes three current native Numbers inputs, the three-format GIMP master, original source vectors, historical task assets, versioned specifications, pinned dependencies, host/guest provisioning tools, a Swift guard and native event probe, Python and MCP interfaces, independent verifiers, adversarial native fixtures, and a scale-out design.

```python
from pathlib import Path
from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig

config = WorkerConfig.model_validate_json(Path(".local/worker.json").read_text())
async with Environment(LumeBackend(config)) as env:
    observation = await env.reset("receivables-close", "close-01")
    observation = await env.step({
        "kind": "click", "x": 400, "y": 300,
        "observation_id": observation.observation_id,
    })
    result = await env.evaluate()  # Ends interaction; never saves work for the agent.
```

The [customer delivery guide](docs/delivery.md) maps the assignment requirements to code, documentation and evidence. Use the [setup guide](docs/setup.md) to prepare certified rollout and verifier images. The [architecture write-up](docs/architecture.md) covers threat boundaries, grader design, lifecycle behavior, scaling to 100 rollouts, and limitations. The customer integration example below shows a policy loop without an agent framework dependency.

```python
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
```

`artifact_score` is weighted diagnostic credit. `reward` is zero after policy violations or infrastructure failures. Strict success requires every criterion, preserved source/artwork, and a passing interaction audit. Scripted gold fixtures under `evidence/native/` are **not agent trajectories**. No permissive simulation backend is exposed by the runtime CLI.

| Component | Location |
|---|---|
| Public lifecycle and observation contract | `src/macos_agent_workbench/environment.py`, `models.py` |
| Desktop action boundary | `src/macos_agent_workbench/policy.py` |
| Private VM lifecycle and management transport | `src/macos_agent_workbench/lume.py` |
| Claude MCP and Codex dynamic-tool launchers | `src/macos_agent_workbench/mcp_server.py`, `codex_client.py`, `cli.py` |
| Privileged guest monitor and broker | `guest/` |
| Pure scoring and native extraction | `src/macos_agent_workbench/graders/`, `native_verifier.py`, `close_verifier.py`, `release_verifier.py` |
| Original instances and editable inputs | `tasks/`, `assets/` |
| Trusted build, fixture, and certification tools | `scripts/`, `provision/`, `verifier/` |
| Retained native fixture evidence | `evidence/native/` |

Do not copy reference renders, gold artifacts, evaluator code, or host credentials into the rollout image. The setup guide explains the distinct images and the interactive Numbers/TCC steps.
