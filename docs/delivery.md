# Customer delivery

The customer supplies its model, policy loop and training system. AgentWorkbench supplies task initialization, pixel observations, bounded desktop actions, saved-artifact grading and disposable VM cleanup. The [Python example](../examples/customer_loop.py) works without an agent framework. The included Claude launcher uses optional MCP; the Codex launcher connects native dynamic tools directly to the Python environment. Both integrations are described in [setup](setup.md#run-the-api-claude-code-or-codex).

## Assignment coverage

| Required capability | Implementation and evidence |
|---|---|
| Functional native macOS environment | [Setup](setup.md), signed native capture/input certification, separate rollout and verifier images |
| Reproducible state and isolated rollouts | Fresh stopped-image clones, exclusive worker lease, protected initial assets, empty output, bounded collection and teardown |
| Two original training tasks | [Numbers close](numbers-close.md) and [GIMP release](campaign-refinement.md), original workbooks/artwork and independent graders |
| Meaningfully different initial states | Numbers blank close, unfinished incorrect draft and prior-period rollover; 12–16 invoices with different dates, orderings and exceptions |
| Partial credit and reward reliability | [Numbers calibration](../evidence/native/numbers-close/calibration-final/calibration.json) and [GIMP calibration](../evidence/native/campaign-refinement/calibration-final-02/summary.json): alternative valid solutions and intentionally incomplete work |
| End-to-end trajectory and analysis | [Close-02 case study](trajectory-codex-close-02.md), [result](../evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/result.json), and [selected actions](../evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/trajectory-excerpt.json) |
| Architecture, reused components and trade-offs | [Engineering write-up](architecture.md), including Lume/Cua reuse and original lifecycle, enforcement, tasks and graders |
| Design for 100 concurrent rollouts | [Scaling proposal](architecture.md#scaling-to-100-concurrent-rollouts): Apple Silicon capacity, leases, verifier queue, image inventory and artifact storage |

This is a single-worker proof of concept. Initial image provisioning includes native application installation/onboarding and one-time consent. After certification, reset and execution are noninteractive. A new customer worker needs its own provisioned images and host-private configuration. Task execution is independent of model choice; a customer adapter must respect the public action schema and current observation IDs.

## Repository and retained evidence

The public repository contains implementation, locked dependencies, task inputs, specifications, graders, tests, compact native evidence and documentation. The [close-02 case study](trajectory-codex-close-02.md), result JSON and selected action excerpt provide a reviewable agent trajectory. Full screen recordings, host-private VM images and certificates are not included. Record the source revision with `git rev-parse HEAD` and provision a new worker using [setup](setup.md).

```sh
uv sync --frozen --all-extras
uv run pytest -q
uv run ruff check src scripts guest verifier tests examples
uv run macos-agent-workbench tasks
uv run macos-agent-workbench doctor
```

Follow [setup](setup.md) for a new worker, then run `scripts/collect_rollouts.py` with a new artifacts directory. Collection preserves failures and stops on infrastructure faults for investigation. It does not automatically replay ambiguous input or save unfinished agent work. `artifact_score` measures saved work; training `reward` additionally requires a passing interaction audit and healthy infrastructure.

At the submission cutoff, the retained completed close-02 attempt earned 0.50347404 artifact score and reward. The user cancelled close-03 during reset and the unstarted current GIMP rerun. The [partial-solution writeup](trajectory-codex-close-02.md) and [batch record](../evidence/trajectories/refinement-v22/codex-medium-batch-02/batch.json) retain this scope explicitly. Native calibration is not substituted for current model performance.
