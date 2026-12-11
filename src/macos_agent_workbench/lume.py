from __future__ import annotations

import asyncio
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
import secrets
import shlex
import socket
import time
from pathlib import Path

from pydantic import Field

from .backend import GuardStatus
from .graders.gimp import grade_gimp
from .graders.numbers import grade_numbers
from .models import ArtifactGrade, StrictModel
from .policy import InfrastructureError
from .tasks import Task


class WorkerConfig(StrictModel):
    lume: str
    storage: str
    golden: str = "macos_agent_workbench-golden"
    verifier: str = "macos_agent_workbench-verifier"
    ssh_key: str
    known_hosts: str
    ssh_user: str = "lume"
    guest_python: str = "/Library/AgentWorkbench/venv/bin/python3"
    assets: str
    repository: str
    certification: str
    boot_timeout: int = Field(default=180, ge=30, le=600)


async def command(*argv: str, timeout: float = 120, input: bytes | None = None) -> bytes:
    process = await asyncio.create_subprocess_exec(*map(str, argv),
        stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=os.environ | {"LUME_TELEMETRY_ENABLED": "false"})
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(input), timeout)
    except BaseException:
        process.kill()
        await process.wait()
        raise
    if process.returncode:
        raise InfrastructureError(f"{Path(argv[0]).name} failed ({process.returncode}): "
                                  f"{stderr.decode(errors='replace')[-1500:]}")
    return stdout


class LumeBackend:
    """Stopped golden → disposable rollout → stopped rollout → clean verifier clone.

    The trusted SSH connection is never exposed through the episode MCP server.
    Guest outbound traffic is blocked before the broker accepts interaction.
    """
    recording_required = True

    def __init__(self, config: WorkerConfig):
        self.config = config
        self._vm: str | None = None
        self._ip: str | None = None
        self._broker: asyncio.subprocess.Process | None = None
        self._tunnel: asyncio.subprocess.Process | None = None
        self._lease = None
        self._sealed = True
        self._directory: Path | None = None
        self._port = 0
        self._token = ""

    async def _lume(self, *args: str, timeout: float = 120) -> bytes:
        return await command(self.config.lume, *args, timeout=timeout)

    async def _info(self, vm: str) -> dict:
        output = await self._lume("get", vm, "--storage", self.config.storage, "-f", "json")
        # Lume 0.10.0 may prefix JSON with a status diagnostic during early boot.
        # Discard only its timestamped log lines, never arbitrary non-JSON text.
        lines = output.decode().splitlines()
        while lines and lines[0].startswith("[20") and "] INFO: " in lines[0]:
            lines.pop(0)
        result = json.loads("\n".join(lines))
        if isinstance(result, list):
            if len(result) != 1:
                raise InfrastructureError("Ambiguous Lume VM response")
            return result[0]
        return result

    def _ssh_args(self, ip: str) -> list[str]:
        ipaddress.ip_address(ip)
        # Retry connection establishment only. OpenSSH never repeats a remote
        # command after it starts, so this cannot replay ambiguous input.
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ConnectionAttempts=3",
                "-o", "StrictHostKeyChecking=yes",
                "-o", "IPQoS=none", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
                "-o", f"UserKnownHostsFile={self.config.known_hosts}", "-o", "IdentitiesOnly=yes",
                "-i", self.config.ssh_key, f"{self.config.ssh_user}@{ip}"]

    async def _ssh(self, ip: str, *args: str, input: bytes | None = None, timeout: float = 120) -> bytes:
        return await command(*self._ssh_args(ip), shlex.join(args), input=input, timeout=timeout)

    async def _boot(self, golden: str, name: str) -> str:
        info = await self._info(golden)
        if info.get("status") != "stopped":
            raise InfrastructureError("Golden image must be stopped before cloning")
        # A crashed owner or a trusted provisioning session can outlive its
        # process lease. Fence capacity using actual state in dedicated storage.
        storage = Path(self.config.storage)
        if storage.is_dir():
            for candidate in storage.iterdir():
                if candidate.is_dir() and (candidate / "config.json").is_file():
                    if (await self._info(candidate.name)).get("status") != "stopped":
                        raise InfrastructureError("Another VM is still running in worker storage")
        await self._lume("clone", golden, name, "--source-storage", self.config.storage,
                         "--dest-storage", self.config.storage)
        self._vm = name
        await self._lume("run", name, "--storage", self.config.storage, "--detach",
                         "--display", "none", "--vnc", "disabled", "--no-clipboard-device", "--no-audio-device")
        deadline = time.monotonic() + self.config.boot_timeout
        while time.monotonic() < deadline:
            info = await self._info(name)
            ip = info.get("ipAddress")
            if ip:
                try:
                    # SSH can become ready before autologin and its GUI launch
                    # agents. Wait for the standard task account's Aqua session.
                    ready = await self._ssh(ip, "/usr/bin/stat", "-f", "%Su", "/dev/console", timeout=8)
                    if ready.strip() != b"agent":
                        await asyncio.sleep(1)
                        continue
                    # Console ownership precedes creation of the full Aqua
                    # bootstrap domain on some cold boots. Control operations
                    # such as disabling the login job need that domain ready.
                    await self._ssh(ip, "sudo", self.config.guest_python, "-c",
                        "import pwd,subprocess; subprocess.run(['launchctl','print',"
                        "'gui/'+str(pwd.getpwnam('agent').pw_uid)],"
                        "stdout=subprocess.DEVNULL,check=True)", timeout=8)
                    return ip
                except (InfrastructureError, TimeoutError):
                    pass
            await asyncio.sleep(1)
        raise InfrastructureError("VM boot/SSH deadline exceeded")

    async def reset(self, task: Task, episode_id: str, directory: Path) -> None:
        self._directory = directory
        lease_path = Path(self.config.storage) / ".macos_agent_workbench-worker.lock"
        lease_path.parent.mkdir(parents=True, exist_ok=True)
        self._lease = lease_path.open("a+")
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            self._lease.close()
            self._lease = None
            raise InfrastructureError("Worker already has an exclusive VM lease") from error
        cert_path = Path(self.config.certification)
        if not cert_path.is_file():
            raise InfrastructureError("Run native boundary certification before enabling rollouts")
        certification = json.loads(cert_path.read_text())
        if certification.get("status") != "passed" or certification.get("driver_version") != "0.23.2":
            raise InfrastructureError("Missing passing certification for the pinned driver")
        self._ip = await self._boot(self.config.golden, f"hm-episode-{episode_id}")
        # A RunAtLoad login request can arrive before LaunchServices is ready.
        # Request the same signed app after Aqua login; open is idempotent for
        # an already running app. SSH carries control only, never capture APIs.
        uid = (await self._ssh(self._ip, "id", "-u", "agent")).decode().strip()
        if not uid.isdecimal() or int(uid) <= 0:
            raise InfrastructureError("Invalid task GUI user identity")
        # macOS can restore task apps or a provisioning Settings window from
        # the sealed image. GIMP can then ignore new launch arguments; Settings
        # can sit behind the task and receive a stray click. This is a new
        # disposable clone, before agent input: remove these restored apps.
        await self._ssh(self._ip, "sudo", self.config.guest_python, "-c", '''import os,signal,subprocess,sys,time
uid = sys.argv[1]
# Reset owns startup. Remove the delayed login request before clearing apps.
job = 'gui/' + uid + '/ai.macosagentworkbench.driver-login'
subprocess.run(['launchctl', 'disable', job], check=True)
subprocess.run(['launchctl', 'bootout', job], check=False, stderr=subprocess.DEVNULL)
names = {'Numbers', 'gimp-3.2', 'file-png', 'cua-driver', 'System Settings'}
deadline = time.monotonic() + 30
quiet_since = None
present = []
while time.monotonic() < deadline:
    # One kernel process inventory avoids spawning four pgrep processes on
    # every poll while the cold GUI session is still loading its services.
    try:
        rows = subprocess.check_output(['ps', '-axo', 'pid=,uid=,stat=,comm='], text=True,
                                       timeout=min(5, max(.1, deadline - time.monotonic())))
    except subprocess.TimeoutExpired:
        # A cold GUI can briefly delay even process inventory. Retry this
        # read-only probe within the original setup deadline, and never count
        # the unobserved interval as proof that task recipients are absent.
        quiet_since = None
        present = ['process inventory unavailable']
        continue
    present = []
    for row in rows.splitlines():
        fields = row.strip().split(None, 3)
        if len(fields) == 4:
            pid, owner, state, executable = fields
            if owner == uid and os.path.basename(executable) in names and 'Z' not in state:
                present.append((int(pid), executable))
    if present:
        quiet_since = None
        for pid, _ in present:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    elif quiet_since is None:
        quiet_since = time.monotonic()
    elif time.monotonic() - quiet_since >= 1:
        break
    time.sleep(.1)
else:
    raise RuntimeError('Restored task process cleanup did not settle: ' + repr(present))
''', uid)
        await self._ssh(self._ip, "sudo", "launchctl", "asuser", uid, "sudo", "-H", "-u", "agent",
                        "/usr/bin/open", "-a", "/Applications/CuaDriver.app", "--args", "serve",
                        "--permission-mode", "bounded", "--capability-manifest",
                        "/Library/AgentWorkbench/driver-capabilities.yaml", "--approve-capability-manifest",
                        "--no-overlay")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self._port = listener.getsockname()[1]
        self._token = secrets.token_hex(32)
        init = {"task_id": task.task_id, "instance_id": task.instance_id,
                "application": task.application, "episode_id": episode_id, "token": self._token,
                "certification_sha256": hashlib.sha256(cert_path.read_bytes()).hexdigest()}
        self._broker = await asyncio.create_subprocess_exec(*self._ssh_args(self._ip),
            shlex.join(["sudo", "-n", self.config.guest_python, "/Library/AgentWorkbench/bridge.py"]),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=(directory / "broker.log").open("wb"))
        self._broker.stdin.write(json.dumps(init).encode() + b"\n")
        await self._broker.stdin.drain()
        line = await asyncio.wait_for(self._broker.stdout.readline(), 300)
        if line != b"READY\n":
            raise InfrastructureError("Guest broker failed preflight; see broker.log")
        args = self._ssh_args(self._ip)
        self._tunnel = await asyncio.create_subprocess_exec(*args[:-1], "-N", "-o", "ExitOnForwardFailure=yes",
            "-L", f"127.0.0.1:{self._port}:127.0.0.1:8599", args[-1],
            stdout=asyncio.subprocess.DEVNULL, stderr=(directory / "tunnel.log").open("wb"))
        await self._wait_for_control_tunnel()
        self._sealed = False

    async def _wait_for_control_tunnel(self) -> None:
        # Cold SSH authentication can outlast a three-second polling loop.
        # Retry only the read-only health probe within a setup deadline.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self._broker is not None and self._broker.returncode is not None:
                raise InfrastructureError("Guest broker exited before control readiness")
            try:
                response = await self._rpc("health", {}, timeout=min(3, max(.1, deadline - time.monotonic())))
                if response != {"ready": True}:
                    raise InfrastructureError("Unexpected guest control readiness response")
                return
            except (ConnectionError, OSError, TimeoutError):
                await asyncio.sleep(.1)
        raise InfrastructureError("Guest control tunnel readiness deadline exceeded")

    async def _rpc(self, method: str, payload: dict, *, timeout: float = 25) -> dict:
        if self._tunnel is not None and self._tunnel.returncode is not None:
            raise InfrastructureError("Guest control tunnel exited")
        def request() -> dict:
            connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=timeout)
            try:
                connection.request("POST", "/" + method, json.dumps(payload),
                    {"Content-Type": "application/json", "Authorization": f"Bearer {self._token}"})
                response = connection.getresponse()
                # Artifact tar is capped at 128 MiB; JSON/base64 adds one third.
                limit = 180 * 1024 * 1024 if method == "collect" else 40 * 1024 * 1024
                raw = response.read(limit + 1)
                if len(raw) > limit:
                    raise InfrastructureError("Guest broker response exceeds size limit")
                result = json.loads(raw)
                if response.status != 200:
                    raise InfrastructureError(f"Guest broker {method}: {result.get('error', response.status)}")
                return result
            finally:
                connection.close()
        return await asyncio.to_thread(request)

    async def guard(self) -> GuardStatus:
        value = await self._rpc("guard", {})
        return GuardStatus(**value)

    async def capture(self) -> bytes:
        import base64
        value = await self._rpc("capture", {})
        return base64.b64decode(value["png"], validate=True)

    async def dispatch(self, tool: str, arguments: dict) -> dict:
        if self._sealed:
            raise InfrastructureError("Guest interaction is sealed")
        return await self._rpc("input", {"tool": tool, "arguments": arguments})

    async def seal(self) -> None:
        if not self._sealed:
            await self._rpc("seal", {})
            self._sealed = True

    async def _destroy(self) -> None:
        for name in ("_tunnel", "_broker"):
            process = getattr(self, name)
            if process and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except TimeoutError:
                    process.kill()
                    await process.wait()
            setattr(self, name, None)
        if self._vm:
            info = await self._info(self._vm)
            if info.get("status") != "stopped":
                await self._lume("stop", self._vm, "--storage", self.config.storage)
            await self._lume("delete", self._vm, "--force", "--storage", self.config.storage)
            self._vm, self._ip = None, None

    async def grade(self, task: Task, directory: Path) -> ArtifactGrade:
        if not self._sealed:
            raise InfrastructureError("Cannot grade an interactive episode")
        # The broker SIGSTOPs the application before collecting regular files. No save/quit.
        archive = await self._rpc("collect", {"deliverables": list(task.deliverables)})
        import base64
        from .files import extract_artifacts
        saved = directory / "saved"
        extract_artifacts(base64.b64decode(archive["tar_base64"], validate=True), saved, task.deliverables)
        await self._destroy()  # One VM at a time, including verification.
        try:
            self._ip = await self._boot(self.config.verifier, f"hm-verifier-{directory.name}")
            # Trusted scripts are installed only in the verifier image, never the rollout image.
            await self._ssh(self._ip, "sudo", "-n", self.config.guest_python,
                "/Library/AgentWorkbenchVerifier/receive.py", input=base64.b64decode(archive["tar_base64"]), timeout=60)
            result = await self._ssh(self._ip, "sudo", "-n", self.config.guest_python,
                "/Library/AgentWorkbenchVerifier/verify.py", task.task_id, task.instance_id,
                timeout=600 if task.task_id == "receivables-close" else 300)
        finally:
            # Finish owns teardown: an MCP client can terminate its adapter as
            # soon as it receives the grade, before context-manager cleanup.
            await self._destroy()
        evidence = json.loads(result)
        (directory / "verifier-evidence.json").write_text(json.dumps(evidence, indent=2))
        if evidence.get("error") == "verification_unavailable":
            raise InfrastructureError("Native verifier unavailable; see retained verifier evidence")
        if task.task_id == "receivables":
            return grade_numbers(task.source, evidence)
        if task.task_id == "receivables-close":
            from .graders.receivables_close import grade_close
            return grade_close(task.source, evidence)
        if task.instance_id in {"release-01", "release-02"}:
            from .graders.campaign_release import grade_release
            return grade_release(task.source, evidence)
        reference = json.loads((Path(self.config.assets) / "campaign/reference.json").read_text())
        return grade_gimp(reference, evidence)

    async def close(self) -> None:
        # Never release the exclusive lease while a VM may still be alive.
        await self._destroy()
        self._sealed = True
        if self._lease:
            fcntl.flock(self._lease, fcntl.LOCK_UN)
            self._lease.close()
            self._lease = None

