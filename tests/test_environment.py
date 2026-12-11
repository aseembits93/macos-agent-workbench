import asyncio
import json
from dataclasses import replace

import pytest

from macos_agent_workbench import Environment
from macos_agent_workbench.audit import verify_chain
from macos_agent_workbench.policy import InfrastructureError, PolicyViolation


async def test_lifecycle_cached_evaluation_and_host_audit(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-01")
        obs = await env.step({"kind": "type", "text": "=SUM(A2:A4)", "observation_id": obs.observation_id})
        assert obs.action_status == "delivered"
        result = await env.evaluate()
        assert result.strict_success and result.reward == 1
        assert await env.evaluate() is result
        assert backend.grades == 1
        with pytest.raises(RuntimeError):
            await env.observe()
        directory = tmp_path / result.episode_id
        assert verify_chain(directory / "actions.jsonl", (directory / "audit-root.txt").read_text().strip())
        records = [json.loads(x) for x in (directory / "actions.jsonl").read_text().splitlines()]
        assert any(x["event"] == "action_completed" and "guard_after" in x for x in records)
    await env.close()


async def test_policy_zeroes_correct_artifacts(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("campaign", "winter-01")
        with pytest.raises(PolicyViolation):
            await env.step({"kind": "key", "keys": ["cmd", "space"], "observation_id": obs.observation_id})
        result = await env.evaluate()
        assert result.artifact_score == 1 and result.reward == 0
        assert result.interaction_policy == "violated" and not result.strict_success
        assert not backend.calls


@pytest.mark.parametrize("forbidden", [
    {"kind": "shell", "command": "true"}, {"kind": "clipboard", "text": "x"},
    {"kind": "click", "element_id": 1, "x": 1, "y": 1},
    {"kind": "type", "text": "x", "pid": 1}, {"kind": "set_value", "text": "x"},
])
async def test_forbidden_schema(backend, tmp_path, forbidden):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-01")
        with pytest.raises(PolicyViolation):
            await env.step(forbidden | {"observation_id": obs.observation_id})
        assert (await env.evaluate()).reward == 0


async def test_stale_concurrent_requests_do_not_duplicate_input(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-01")
        action = {"kind": "click", "x": 3, "y": 4, "observation_id": obs.observation_id}
        results = await asyncio.gather(env.step(action), env.step(action), return_exceptions=True)
        assert sum(isinstance(x, ValueError) for x in results) == 1
        assert len(backend.calls) == 1 and backend.max_inflight == 1
        assert (await env.evaluate()).strict_success


async def test_ambiguous_delivery_is_never_retried(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-01")
        backend.failure = TimeoutError("Unknown delivery")
        with pytest.raises(TimeoutError):
            await env.step({"kind": "type", "text": "42", "observation_id": obs.observation_id})
        assert len(backend.calls) == 1
        result = await env.evaluate()
        assert result.reward == 0 and result.termination_reason == "infrastructure_failure"
        assert result.interaction_policy == "unverified"
        assert verify_chain(env._log.path, env._log.head)


async def test_tampered_audit_zeroes_correct_artifacts(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        await env.reset("receivables", "ar-01")
        env._log.path.write_text(env._log.path.read_text().replace('"ar-01"', '"ar-02"'))
        result = await env.evaluate()
        assert result.artifact_score == 1 and result.reward == 0
        assert result.infrastructure_error == "Host audit chain failed verification"


async def test_watchdog_and_action_guard_reads_are_serialized(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        await env.reset("receivables", "ar-01")
        await env._stop_monitor()
        original = backend.guard
        active, maximum = 0, 0

        async def delayed_guard():
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            try:
                await asyncio.sleep(.01)
                return await original()
            finally:
                active -= 1

        backend.guard = delayed_guard
        await asyncio.gather(env._check_guard(), env._check_guard())
        assert maximum == 1


async def test_termination_during_guard_read_prevents_queued_action(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-03")
        await env._stop_monitor()
        original = backend.guard
        pending, release = asyncio.Event(), asyncio.Event()

        async def guarded():
            pending.set()
            await release.wait()
            return await original()

        backend.guard = guarded
        action = asyncio.create_task(env.step({"kind": "click", "x": 10, "y": 10,
                                               "observation_id": obs.observation_id}))
        await pending.wait()
        env._terminate(InfrastructureError("Independent watchdog failed"))
        release.set()
        with pytest.raises(RuntimeError, match="terminated"):
            await action
        assert not backend.calls and env._actions == 0
        records = [json.loads(line) for line in env._log.path.read_text().splitlines()]
        assert not any(record["event"] == "action_started" for record in records)
        assert env._error == "Independent watchdog failed"


async def test_termination_during_capture_cannot_deliver_new_observation(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        await env.reset("receivables", "ar-03")
        await env._stop_monitor()
        pending, release = asyncio.Event(), asyncio.Event()

        async def capture():
            pending.set()
            await release.wait()
            return backend.png

        backend.capture = capture
        observation = asyncio.create_task(env.observe())
        await pending.wait()
        env._terminate(InfrastructureError("Independent watchdog failed"))
        release.set()
        with pytest.raises(RuntimeError, match="terminated"):
            await observation
        assert env._current is None
        records = [json.loads(line) for line in env._log.path.read_text().splitlines()]
        assert sum(record["event"] == "observation" for record in records) == 1


async def test_semantic_route_fails_closed(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-01")
        backend.route = "ax"
        with pytest.raises(PolicyViolation):
            await env.step({"kind": "type", "text": "42", "observation_id": obs.observation_id})
        assert (await env.evaluate()).interaction_policy == "violated"


async def test_lost_monitor_during_idle(backend, tmp_path):
    async with Environment(backend, tmp_path, monitor_interval=.01) as env:
        await env.reset("receivables", "ar-01")
        backend.healthy = False
        await asyncio.sleep(.03)
        with pytest.raises(RuntimeError):
            await env.observe()
        result = await env.evaluate()
        assert result.reward == 0 and result.infrastructure_error


async def test_guard_polling_continues_during_blocked_capture(backend, tmp_path):
    async with Environment(backend, tmp_path, monitor_interval=.01) as env:
        await env.reset("receivables", "ar-01")
        capturing = asyncio.Event()

        async def blocked_capture():
            capturing.set()
            await asyncio.sleep(5)
            return backend.png

        backend.capture = blocked_capture
        await asyncio.wait_for(capturing.wait(), .5)
        backend.violation = "prohibited_foreground:com.apple.Terminal"
        await asyncio.sleep(.05)
        assert env._state == "terminated"
        result = await env.evaluate()
        assert result.interaction_policy == "violated"
        assert result.artifact_score == 1 and result.reward == 0
        assert result.infrastructure_error is None


async def test_capture_queue_does_not_start_input_delivery_or_stop_guard_polling(backend, tmp_path):
    async with Environment(backend, tmp_path, monitor_interval=.01) as env:
        obs = await env.reset("receivables", "ar-01")
        capturing, release = asyncio.Event(), asyncio.Event()

        async def delayed_capture():
            capturing.set()
            await release.wait()
            return backend.png

        backend.capture = delayed_capture
        await asyncio.wait_for(capturing.wait(), .5)
        sequence = backend.sequence
        action = asyncio.create_task(env.step({"kind": "key", "keys": ["escape"],
                                               "observation_id": obs.observation_id}))
        await asyncio.sleep(.05)
        assert not backend.calls and env._actions == 0
        assert backend.sequence > sequence
        release.set()
        assert (await asyncio.wait_for(action, 1)).action_status == "delivered"
        assert len(backend.calls) == 1
        records = [json.loads(line) for line in env._log.path.read_text().splitlines()]
        assert next(r for r in records if r["event"] == "action_started")["queue_seconds"] > .04


async def test_guard_failure_during_capture_queue_prevents_input(backend, tmp_path):
    async with Environment(backend, tmp_path, monitor_interval=.01) as env:
        obs = await env.reset("receivables", "ar-01")
        capturing, release = asyncio.Event(), asyncio.Event()

        async def delayed_capture():
            capturing.set()
            await release.wait()
            return backend.png

        backend.capture = delayed_capture
        await asyncio.wait_for(capturing.wait(), .5)
        action = asyncio.create_task(env.step({"kind": "key", "keys": ["escape"],
                                               "observation_id": obs.observation_id}))
        backend.violation = "prohibited_foreground:com.apple.Terminal"
        await asyncio.sleep(.05)
        release.set()
        with pytest.raises((RuntimeError, PolicyViolation)):
            await action
        assert not backend.calls and env._actions == 0
        assert env._state == "terminated" and env._policy == "violated"


async def test_observation_and_recording_captures_are_serialized(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        await env.reset("receivables", "ar-01")
        await env._stop_monitor()
        active, maximum = 0, 0

        async def delayed_capture():
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(.01)
            active -= 1
            return backend.png

        backend.capture = delayed_capture
        await asyncio.gather(env._capture(), env.observe(), env._capture())
        assert maximum == 1


async def test_action_limit_and_cross_instance_reset(backend, tmp_path):
    async with Environment(backend, tmp_path, max_actions=1) as env:
        obs = await env.reset("receivables", "ar-01")
        last = await env.step({"kind": "click", "x": 1, "y": 2, "observation_id": obs.observation_id})
        assert last.action_status == "terminated"
        result = await env.evaluate()
        assert result.termination_reason == "action_limit"
        obs = await env.reset("receivables", "ar-02")
        assert not backend.dirty and "2026-02-28" in obs.instruction
        assert (await env.evaluate()).episode_id != result.episode_id


async def test_requires_native_certification(backend, tmp_path):
    backend.attested = False
    async with Environment(backend, tmp_path) as env:
        with pytest.raises(InfrastructureError):
            await env.reset("receivables", "ar-01")
        assert not backend.calls
        result = await env.evaluate()
        assert result.reward == 0 and "certification" in result.infrastructure_error
        assert backend.grades == 0


async def test_startup_guard_failure_is_infrastructure_not_model_violation(backend, tmp_path):
    backend.violation = "prohibited_foreground:com.apple.UserNotificationCenter"
    async with Environment(backend, tmp_path) as env:
        with pytest.raises(InfrastructureError, match="UserNotificationCenter"):
            await env.reset("receivables", "ar-01")
        result = await env.evaluate()
        assert result.interaction_policy == "unverified"
        assert result.termination_reason == "infrastructure_failure"
        assert "UserNotificationCenter" in result.infrastructure_error
        assert result.actions == 0 and result.reward == 0 and backend.grades == 0


async def test_time_limit(backend, tmp_path):
    async with Environment(backend, tmp_path, max_seconds=.01, monitor_interval=.01) as env:
        await env.reset("campaign", "winter-01")
        await asyncio.sleep(.03)
        assert (await env.evaluate()).termination_reason == "time_limit"


@pytest.mark.parametrize("limit", ["time_limit", "action_limit"])
async def test_benign_limit_grades_with_permanently_sealed_input(backend, tmp_path, limit):
    async with Environment(backend, tmp_path, max_actions=1, monitor_interval=.01) as env:
        obs = await env.reset("receivables", "ar-01")
        original_guard, original_seal = backend.guard, backend.seal
        sealed = False

        async def seal():
            nonlocal sealed
            sealed = True
            await original_seal()

        async def guarded():
            return replace(await original_guard(), input_ready=not sealed)

        backend.seal, backend.guard = seal, guarded
        if limit == "action_limit":
            await env.step({"kind": "click", "x": 10, "y": 10,
                            "observation_id": obs.observation_id})
        else:
            env._started -= env.max_seconds
            await asyncio.wait_for(env._monitor, 1)
        result = await env.evaluate()
        assert sealed and result.termination_reason == limit
        assert result.infrastructure_error is None and result.reward == 1


async def test_time_limit_during_guard_wait_prevents_input_without_infrastructure_error(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("receivables", "ar-01")
        await env._stop_monitor()
        original = backend.guard
        pending, release = asyncio.Event(), asyncio.Event()

        async def guarded():
            pending.set()
            await release.wait()
            return await original()

        backend.guard = guarded
        action = asyncio.create_task(env.step({"kind": "click", "x": 10, "y": 10,
                                               "observation_id": obs.observation_id}))
        await pending.wait()
        env._started -= env.max_seconds
        release.set()
        with pytest.raises(RuntimeError, match="time limit"):
            await action
        assert not backend.calls
        result = await env.evaluate()
        assert result.termination_reason == "time_limit" and result.infrastructure_error is None



async def test_secondary_capture_timeout_preserves_monitor_failure(backend, tmp_path):
    async with Environment(backend, tmp_path) as env:
        await env.reset("receivables", "ar-01")
        await env._stop_monitor()
        env._terminate(InfrastructureError("Native monitor is not live (sample age 1.100s)"))
        env._terminate(TimeoutError("Capture timed out after input was fenced"))
        result = await env.evaluate()
        assert result.infrastructure_error == "Native monitor is not live (sample age 1.100s)"
        assert result.reward == 0 and result.interaction_policy == "unverified"


@pytest.mark.parametrize("task,instance,foreground,pause", [
    ("campaign", "winter-01", "com.apple.loginwindow", .04),
    ("receivables", "ar-03", "com.apple.Numbers", 1.1),
])
async def test_native_pause_blocks_new_input_until_ready(backend, tmp_path, task, instance, foreground, pause):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset(task, instance)
        await env._stop_monitor()
        original = backend.guard
        ready = False

        async def guarded():
            value = await original()
            return value if ready else replace(value, input_ready=False, foreground=foreground)

        backend.guard = guarded
        action = asyncio.create_task(env.step({"kind": "click", "x": 10, "y": 10,
                                               "observation_id": obs.observation_id}))
        await asyncio.sleep(pause)
        assert not backend.calls and not action.done()
        ready = True
        assert (await action).action_status == "delivered"
        assert len(backend.calls) == 1


@pytest.mark.parametrize("violation", [None, "prohibited_foreground:com.apple.Terminal"])
async def test_unready_or_violated_focus_cannot_deliver_input(backend, tmp_path, violation):
    async with Environment(backend, tmp_path) as env:
        obs = await env.reset("campaign", "winter-01")
        await env._stop_monitor()
        original = backend.guard

        async def blocked():
            return replace(await original(), input_ready=False, policy_violation=violation,
                           foreground="com.apple.loginwindow")

        backend.guard = blocked
        expected = PolicyViolation if violation else InfrastructureError
        with pytest.raises(expected):
            await env.step({"kind": "click", "x": 10, "y": 10, "observation_id": obs.observation_id})
        assert not backend.calls
        assert (await env.evaluate()).reward == 0
