from macos_agent_workbench.lume import LumeBackend, WorkerConfig
import base64
import io
import tarfile

import pytest

from macos_agent_workbench.policy import InfrastructureError
from macos_agent_workbench.tasks import get_task


@pytest.mark.parametrize("outcome", ["success", "transport_failure", "native_failure"])
async def test_verifier_destroyed_before_grade_returns(monkeypatch, tmp_path, outcome):
    backend = LumeBackend(WorkerConfig.model_construct(verifier="verifier", guest_python="python"))
    backend._vm = "rollout"
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w"):
        pass
    destroyed = []

    async def rpc(*args):
        return {"tar_base64": base64.b64encode(stream.getvalue()).decode()}

    async def destroy():
        destroyed.append(backend._vm)
        backend._vm = None

    async def boot(golden, name):
        backend._vm = name
        return "192.168.64.2"

    async def ssh(*args, **kwargs):
        if any(str(x).endswith("verify.py") for x in args):
            if outcome == "transport_failure":
                raise InfrastructureError("Inspector failed")
            if outcome == "native_failure":
                return b'{"error":"verification_unavailable","native_error":"AppleEvent timed out (-1712)"}'
        return b'{"error":"missing_workbook"}'

    for name, function in [("_rpc", rpc), ("_destroy", destroy), ("_boot", boot), ("_ssh", ssh)]:
        monkeypatch.setattr(backend, name, function)
    if outcome != "success":
        with pytest.raises(InfrastructureError):
            await backend.grade(get_task("receivables", "ar-01"), tmp_path)
        if outcome == "native_failure":
            assert "-1712" in (tmp_path / "verifier-evidence.json").read_text()
    else:
        assert (await backend.grade(get_task("receivables", "ar-01"), tmp_path)).score == 0
    assert destroyed == ["rollout", f"hm-verifier-{tmp_path.name}"]
    assert backend._vm is None


async def test_boot_retries_readiness_timeout_without_recloning(monkeypatch):
    backend = LumeBackend(WorkerConfig.model_construct(storage="unused", boot_timeout=30, guest_python="python"))
    calls, probes = [], []

    async def info(name):
        return {"status": "stopped"} if name == "golden" else {"status": "running", "ipAddress": "192.168.64.2"}

    async def lume(*args):
        calls.append(args[0])

    async def ssh(*args, **kwargs):
        probes.append(args)
        if len(probes) == 1:
            raise TimeoutError("SSH starts before the GUI session is ready")
        if len(probes) == 3:
            raise InfrastructureError("Console owner exists before its Aqua launchd domain")
        return b"agent\n"

    async def no_sleep(_):
        pass

    monkeypatch.setattr(backend, "_info", info)
    monkeypatch.setattr(backend, "_lume", lume)
    monkeypatch.setattr(backend, "_ssh", ssh)
    monkeypatch.setattr("macos_agent_workbench.lume.asyncio.sleep", no_sleep)
    assert await backend._boot("golden", "episode") == "192.168.64.2"
    assert calls == ["clone", "run"] and len(probes) == 5


async def test_lume_boot_diagnostic_before_json(monkeypatch):
    backend = LumeBackend(WorkerConfig.model_construct(storage="unused"))

    async def lume(*args):
        return b'[2026-12-09T19:43:51Z] INFO: Could not verify VNC-disabled session marker\n[{"status":"running"}]'

    monkeypatch.setattr(backend, "_lume", lume)
    assert await backend._info("episode") == {"status": "running"}


async def test_boot_refuses_unleased_running_vm_before_clone(monkeypatch, tmp_path):
    (tmp_path / "setup").mkdir()
    (tmp_path / "setup/config.json").write_text("{}")
    backend = LumeBackend(WorkerConfig.model_construct(storage=str(tmp_path)))

    async def info(name):
        return {"status": "running" if name == "setup" else "stopped"}

    async def mutate(*args):
        pytest.fail("No VM may be cloned or started while worker capacity is occupied")

    monkeypatch.setattr(backend, "_info", info)
    monkeypatch.setattr(backend, "_lume", mutate)
    with pytest.raises(InfrastructureError, match="Another VM"):
        await backend._boot("golden", "episode")
    assert backend._vm is None


@pytest.mark.parametrize("ready", [True, False])
async def test_control_setup_waits_for_late_ssh_but_has_a_deadline(monkeypatch, ready):
    backend = LumeBackend(WorkerConfig.model_construct())
    clock, calls = [0.0], []

    async def rpc(method, payload, *, timeout):
        assert method == "health" and payload == {} and timeout <= 3
        calls.append(clock[0])
        if ready and clock[0] >= 4:
            return {"ready": True}
        raise ConnectionRefusedError("SSH is still authenticating")

    async def sleep(_):
        clock[0] += 2

    monkeypatch.setattr(backend, "_rpc", rpc)
    monkeypatch.setattr("macos_agent_workbench.lume.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("macos_agent_workbench.lume.asyncio.sleep", sleep)
    if ready:
        await backend._wait_for_control_tunnel()
        assert calls == [0, 2, 4]
    else:
        with pytest.raises(InfrastructureError, match="readiness deadline"):
            await backend._wait_for_control_tunnel()
        assert clock[0] == 30
