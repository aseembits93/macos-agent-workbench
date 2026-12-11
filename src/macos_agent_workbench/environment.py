from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import time
import uuid
from pathlib import Path
from collections.abc import Callable
from contextlib import nullcontext

from PIL import Image
from pydantic import ValidationError

from .audit import AuditLog, verify_chain
from .backend import Backend, GuardStatus
from .models import ACTION_ADAPTER, ArtifactGrade, Evaluation, Observation
from .policy import InfrastructureError, PolicyViolation, check_action, driver_call, verify_delivery
from .tasks import Task, get_task


class Environment:
    """One exclusive worker lease. Interaction ends permanently at evaluate().

    All input calls are serialized and consume the observation ID even on errors.
    A background watchdog checks guard liveness and captures a host-owned recording.
    """
    def __init__(self, backend: Backend, artifacts: Path = Path("episodes"), *,
                 max_actions: int = 250, max_seconds: float = 3600,
                 monitor_interval: float = .5, policy_check: Callable[[], None] | None = None):
        if max_actions < 1 or max_seconds <= 0 or not 0 < monitor_interval <= 1:
            raise ValueError("Invalid episode limits")
        self.backend, self.artifacts = backend, artifacts.resolve()
        self.max_actions, self.max_seconds = max_actions, max_seconds
        self.monitor_interval = monitor_interval
        self._policy_check = policy_check
        self._lock = asyncio.Lock()
        self._guard_lock = asyncio.Lock()
        # The guest serializes capture and input on one driver. Queue here so
        # waiting for a screenshot cannot consume the delivery timeout.
        self._driver_lock = asyncio.Lock()
        self._monitor: asyncio.Task | None = None
        self._state = "idle"
        self._result: Evaluation | None = None
        self._log: AuditLog | None = None
        self._current: Observation | None = None
        self._policy = "unverified"
        self._error: str | None = None
        self._reason = "not_started"
        self._attested = False
        self._last_guard_sequence = -1
        self._last_guard_change = time.monotonic()
        self._recording_index: list[dict] = []
        self._bootstrap_failed = False

    async def reset(self, task_id: str, instance_id: str) -> Observation:
        task = get_task(task_id, instance_id)  # Invalid IDs do not destroy a live episode.
        async with self._lock:
            await self._stop_monitor()
            await self.backend.close()
            self._task: Task = task
            self._episode_id = uuid.uuid4().hex
            self._log = AuditLog(self.artifacts / self._episode_id)
            self._result, self._current = None, None
            self._actions, self._started = 0, time.monotonic()
            self._policy, self._error, self._reason = "unverified", None, "running"
            self._attested, self._last_guard_sequence = False, -1
            self._last_guard_change = time.monotonic()
            self._recording_index = []
            self._bootstrap_failed, self._reset_seconds = False, None
            self._state = "resetting"
            self._log.append("reset", task_id=task_id, instance_id=instance_id)
            try:
                await self.backend.reset(task, self._episode_id, self._log.directory)
                status = await self._check_guard()
                self._attested = status.attested
                if not self._attested:
                    raise InfrastructureError("Golden image has no passing native boundary certification")
                self._state = "active"
                self._reset_seconds = time.monotonic() - self._started
                self._log.append("reset_completed", latency_seconds=self._reset_seconds)
                self._started = time.monotonic()
                obs = await self._observe("ready")
                self._monitor = asyncio.create_task(self._watch(), name="macos_agent_workbench-watchdog")
                return obs
            except BaseException as error:
                self._bootstrap_failed = True
                cause = await self._diagnose_interaction_failure(error)
                # No observation has been delivered yet. Setup failures, even
                # those caught by the native guard, are not model violations.
                failure = InfrastructureError(f"Episode initialization failed: {cause}")
                self._policy = "unverified"
                self._terminate(failure)
                await self.backend.close()
                if isinstance(error, asyncio.CancelledError):
                    raise
                raise failure from error

    async def _diagnose_interaction_failure(self, error: BaseException) -> BaseException:
        """A stopped actuator can be the consequence of a native guard refusal."""
        if isinstance(error, PolicyViolation):
            return error
        try:
            status = await asyncio.wait_for(self.backend.guard(), timeout=3)
            self._log.append("failure_guard", original_error=type(error).__name__, guard=status.__dict__)
            if status.policy_violation:
                return PolicyViolation(status.policy_violation)
            if not status.healthy or status.infrastructure_error:
                return InfrastructureError(status.infrastructure_error or "Privileged guard unavailable")
        except Exception:
            pass
        return error

    def _terminate(self, error: BaseException) -> None:
        self._state = "terminated"
        self._current = None
        if isinstance(error, PolicyViolation):
            self._policy, self._reason = "violated", str(error)
        else:
            # A fenced driver can time out after monitoring has already failed.
            # Preserve the first infrastructure cause in the terminal result.
            self._error = self._error or str(error) or type(error).__name__
            self._reason = "infrastructure_failure"
        if self._log:
            self._log.append("termination", policy=self._policy, reason=self._reason, error=self._error)

    def _require_active(self) -> None:
        if self._state != "active":
            raise RuntimeError(f"Episode is {self._state}; interaction is unavailable")
        if time.monotonic() - self._started >= self.max_seconds:
            self._state, self._reason, self._current = "terminated", "time_limit", None
            raise RuntimeError("Episode time limit")

    async def _check_guard(self, *, require_input_ready: bool = True) -> GuardStatus:
        # Concurrent watchdog/action responses must not arrive out of order and
        # falsely look like a native heartbeat regression. This lock covers only
        # liveness reads; it is never held during input delivery or capture.
        async with self._guard_lock:
            return await self._read_guard(require_input_ready=require_input_ready)

    async def _read_guard(self, *, require_input_ready: bool = True) -> GuardStatus:
        if self._policy_check:
            self._policy_check()
        readiness_deadline = time.monotonic() + 4
        while True:
            try:
                status = await asyncio.wait_for(self.backend.guard(), timeout=3)
            except TimeoutError as error:
                raise InfrastructureError("Guard control response exceeded 3 seconds") from error
            if status.policy_violation:
                raise PolicyViolation(status.policy_violation)
            if not status.healthy or status.infrastructure_error:
                raise InfrastructureError(status.infrastructure_error or "Privileged guard unavailable or unhealthy")
            if status.input_ready or not require_input_ready:
                break
            if time.monotonic() >= readiness_deadline:
                raise InfrastructureError("Native input readiness deadline exceeded")
            await asyncio.sleep(.01)
        if status.input_ready and status.foreground not in {self._task.application, "com.apple.appkit.xpc.openAndSavePanelService"}:
            raise PolicyViolation("Foreground application left the task boundary")
        now = time.monotonic()
        if status.sequence < self._last_guard_sequence:
            raise InfrastructureError("Guard sequence regressed")
        if status.sequence != self._last_guard_sequence:
            self._last_guard_sequence, self._last_guard_change = status.sequence, now
        if now - self._last_guard_change > 2:
            raise InfrastructureError("Guard heartbeat stopped")
        if self._attested and not status.attested:
            raise InfrastructureError("Boundary certification lost")
        return status

    async def _capture(self) -> tuple[bytes, int, int]:
        # The broker bounds capture at 20 seconds and HTTP at 25. Let those
        # diagnostics arrive during cold native-app startup; guard polling is
        # independent and continues throughout this bounded wait.
        queued = time.monotonic()
        async with self._driver_lock:
            started = time.monotonic()
            try:
                png = await asyncio.wait_for(self.backend.capture(), timeout=30)
            except TimeoutError as error:
                raise InfrastructureError("Screenshot response exceeded 30 seconds") from error
            captured = time.monotonic()
        with Image.open(io.BytesIO(png)) as img:
            if img.format != "PNG" or img.size != (1440, 900):
                raise InfrastructureError("Unexpected screenshot format or display geometry")
            img.verify()
            width, height = img.size
        index = len(self._recording_index)
        name = f"frames/{index:06d}.png"
        target = self._log.directory / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(png)
        item = {"file": name, "elapsed": time.monotonic() - self._started,
                "capture_seconds": captured - started, "queue_seconds": started - queued,
                "sha256": hashlib.sha256(png).hexdigest()}
        self._recording_index.append(item)
        self._log.append("frame", **item)
        return png, width, height

    async def _observe(self, status: str) -> Observation:
        await self._check_guard()
        self._require_active()
        png, width, height = await self._capture()
        self._require_active()
        self._current = Observation(observation_id=uuid.uuid4().hex,
            instruction=self._task.instruction, width=width, height=height,
            png_base64=base64.b64encode(png).decode(), action_status=status)
        self._log.append("observation", observation_id=self._current.observation_id)
        return self._current

    async def observe(self) -> Observation:
        async with self._lock:
            self._require_active()
            try:
                return await self._observe("ready")
            except BaseException as error:
                if self._reason != "time_limit":
                    self._terminate(await self._diagnose_interaction_failure(error))
                raise

    async def step(self, action: dict) -> Observation:
        async with self._lock:
            self._require_active()
            try:
                parsed = ACTION_ADAPTER.validate_python(action)
            except ValidationError as error:
                self._terminate(PolicyViolation("Action outside the fixed GUI schema"))
                raise PolicyViolation("Action outside the fixed GUI schema") from error
            if self._current is None or parsed.observation_id != self._current.observation_id:
                # Stale coordinates are safely refused before any input, not a policy breach.
                self._log.append("stale_action", observation_id=parsed.observation_id)
                raise ValueError("Stale observation ID; observe again")
            current, self._current = self._current, None
            try:
                check_action(parsed, current.width, current.height)
                if self._actions >= self.max_actions:
                    self._state, self._reason = "terminated", "action_limit"
                    raise RuntimeError("Episode action limit")
                queued = time.monotonic()
                async with (nullcontext() if parsed.kind == "wait" else self._driver_lock):
                    before = await self._check_guard()
                    # The watchdog remains independent during capture queueing
                    # and guard reads. Never dispatch after its termination.
                    self._require_active()
                    self._actions += 1
                    self._log.append("action_started", action=parsed.model_dump(),
                                     queue_seconds=time.monotonic() - queued)
                    start = time.monotonic()
                    if parsed.kind == "wait":
                        await asyncio.sleep(parsed.seconds)
                        delivery = {"path": "bounded_wait"}
                    else:
                        tool, arguments = driver_call(parsed)
                        # As with capture, allow the broker's 20-second native
                        # bound and 25-second HTTP deadline to report their cause.
                        response = await asyncio.wait_for(self.backend.dispatch(tool, arguments), timeout=30)
                        delivery = verify_delivery(tool, response)
                after = await self._check_guard()
                self._require_active()
                if parsed.kind not in {"wait", "move"}:
                    events = (after.keyboard_events - before.keyboard_events if parsed.kind in {"key", "type"}
                              else after.mouse_events - before.mouse_events)
                    if events <= 0:
                        raise InfrastructureError("No independent keyboard/mouse event evidence")
                self._log.append("action_completed", delivery=delivery,
                                 latency_seconds=time.monotonic() - start,
                                 guard_before=before.__dict__, guard_after=after.__dict__)
                obs = await self._observe("waited" if parsed.kind == "wait" else "delivered")
                if self._actions >= self.max_actions:
                    self._state, self._reason = "terminated", "action_limit"
                    self._current = None
                    obs = obs.model_copy(update={"action_status": "terminated"})
                return obs
            except BaseException as error:
                if self._reason not in {"action_limit", "time_limit"}:
                    # A native violation can deliberately stop an in-flight
                    # driver call. Preserve that cause instead of reclassifying
                    # its consequent timeout as a separate infrastructure fault.
                    cause = PolicyViolation(self._reason) if self._policy == "violated" else await self._diagnose_interaction_failure(error)
                    self._terminate(cause)
                raise

    async def _watch(self) -> None:
        capture = None
        try:
            while self._state == "active":
                await asyncio.sleep(self.monitor_interval)
                if self._state != "active":
                    break
                # Guard polling continues independently while a type/drag is in flight.
                await self._check_guard()
                if time.monotonic() - self._started >= self.max_seconds:
                    self._state, self._reason, self._current = "terminated", "time_limit", None
                    break
                # Capture can block behind an input call or a deliberately
                # suspended driver. It must never delay the independent poll.
                if capture is not None and capture.done():
                    capture.result()
                    capture = None
                if self._state == "active" and capture is None:
                    capture = asyncio.create_task(self._capture())
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            self._terminate(await self._diagnose_interaction_failure(error))
        finally:
            if capture is not None:
                capture.cancel()
                try:
                    await capture
                except (asyncio.CancelledError, Exception):
                    pass
            if self._state == "terminated":
                try:
                    await self.backend.seal()
                except Exception as error:
                    self._error = self._error or str(error)

    async def _stop_monitor(self) -> None:
        if self._monitor:
            self._monitor.cancel()
            try:
                await self._monitor
            except asyncio.CancelledError:
                pass
            self._monitor = None

    async def evaluate(self) -> Evaluation:
        async with self._lock:
            if self._result:
                return self._result
            if self._state in {"idle", "resetting", "closed"}:
                raise RuntimeError("No evaluable episode")
            await self._stop_monitor()
            elapsed = time.monotonic() - self._started
            verification_started = time.monotonic()
            try:
                if self._bootstrap_failed:
                    raise InfrastructureError(self._error or "Episode initialization failed")
                if not self._error and self._policy != "violated":
                    # A time/action limit may already have permanently sealed
                    # input. The terminal audit needs a fresh, healthy native
                    # monitor, not permission to send another action.
                    await self._check_guard(require_input_ready=self._state != "terminated")
                    self._policy = "passed" if self._attested else "unverified"
                self._state, self._current = "evaluating", None
                if self._reason == "running":
                    self._reason = "finished"
                await self.backend.seal()  # No save, export, or app quit that could autosave.
                if getattr(self.backend, "recording_required", False):
                    from .recording import encode_recording
                    await asyncio.to_thread(encode_recording, self._log.directory, self._recording_index)
                grade = await self.backend.grade(self._task, self._log.directory)
            except BaseException as error:
                self._terminate(error)
                grade = ArtifactGrade(criteria=[], valid=False, preservation=["Verification unavailable"])
            if not verify_chain(self._log.path, self._log.head):
                self._terminate(InfrastructureError("Host audit chain failed verification"))
            passed = self._policy == "passed" and self._error is None
            self._result = Evaluation(episode_id=self._episode_id, artifact_score=grade.score,
                reward=grade.score if passed else 0.0, strict_success=grade.success and passed,
                interaction_policy=self._policy, termination_reason=self._reason, grade=grade,
                actions=self._actions, elapsed_seconds=round(elapsed, 3), infrastructure_error=self._error)
            self._log.append("evaluation", result=self._result.model_dump())
            (self._log.directory / "result.json").write_text(self._result.model_dump_json(indent=2))
            (self._log.directory / "recording.json").write_text(json.dumps(self._recording_index, indent=2))
            (self._log.directory / "audit-root.txt").write_text(self._log.head + "\n")
            metrics = {"reset_seconds": getattr(self, "_reset_seconds", None),
                "evaluation_seconds": time.monotonic() - verification_started,
                "interaction_seconds": elapsed, "actions": self._actions,
                "infrastructure_failure": self._error is not None,
                "policy_violation": self._policy == "violated",
                "recorded_frames": len(self._recording_index),
                "storage_bytes": sum(p.stat().st_size for p in self._log.directory.rglob("*") if p.is_file())}
            (self._log.directory / "metrics.json").write_text(json.dumps(metrics, indent=2))
            self._state = "evaluated"
            return self._result

    async def close(self) -> None:
        async with self._lock:
            await self._stop_monitor()
            await self.backend.close()
            self._state, self._current = "closed", None

    async def __aenter__(self) -> Environment:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()
