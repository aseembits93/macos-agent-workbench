"""Stage a task revision on new images and certify initial, reboot and clone behavior.

Existing selected images are never modified. Start from a provisioned worker;
this carries forward stable signed permission identities without prompting.
"""
import argparse
import asyncio
import fcntl
import io
import json
import sys
import tarfile
from pathlib import Path

from macos_agent_workbench.lume import LumeBackend, WorkerConfig

ROOT = Path.cwd()


async def main(args):
    OUT = args.artifacts.resolve()
    CONFIG = args.output_config.resolve()
    revision = args.revision
    original = WorkerConfig.model_validate_json(args.config.read_text())
    b = LumeBackend(original)
    OUT.mkdir(parents=True, exist_ok=False)
    lease = (Path(original.storage) / ".macos_agent_workbench-worker.lock").open("a+")
    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    config = original.model_dump() | {"golden": f"macos_agent_workbench-golden-{revision}", "verifier": f"macos_agent_workbench-verifier-{revision}",
                                    "certification": str(OUT / "certification-clone.json")}
    CONFIG.write_text(json.dumps(config, indent=2))

    async def stage(ip, entries):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for source, target in entries:
                archive.add(ROOT / source, arcname=target)
        await b._ssh(ip, "sudo", "tar", "-xf", "-", "-C", "/Library/AgentWorkbench", input=buffer.getvalue())
        await b._ssh(ip, "sudo", "chown", "-R", "root:wheel", "/Library/AgentWorkbench")
        await b._ssh(ip, "sudo", "chmod", "-R", "go-w", "/Library/AgentWorkbench")

    async def start_driver(ip):
        await b._ssh(ip, "sudo", original.guest_python, "-c", '''import subprocess,time
subprocess.run(['launchctl','disable','gui/502/ai.macosagentworkbench.driver-login'],check=True)
subprocess.run(['launchctl','bootout','gui/502/ai.macosagentworkbench.driver-login'],check=False)
subprocess.run(['pkill','-CONT','-u','502'],check=False)
for name in ['Numbers','gimp-3.2','file-png','cua-driver','EventProbe','Terminal']:
 subprocess.run(['pkill','-KILL','-u','502','-x',name],check=False)
time.sleep(2)
''')
        await b._ssh(ip, "sudo", "launchctl", "asuser", "502", "sudo", "-H", "-u", "agent", "open", "-a",
            "/Applications/CuaDriver.app", "--args", "serve", "--permission-mode", "bounded", "--capability-manifest",
            "/Library/AgentWorkbench/driver-capabilities.yaml", "--approve-capability-manifest", "--no-overlay")

    async def certify(ip, tag):
        await start_driver(ip)
        try:
            await b._ssh(ip, "sudo", "/bin/sh", "-c",
                original.guest_python + " /Library/AgentWorkbench/certify_native.py > /var/tmp/release-cert.json 2> /var/tmp/release-cert.log", timeout=300)
        finally:
            for suffix in ("json", "log"):
                (OUT / f"certification-{tag}.{suffix}").write_bytes(await b._ssh(ip, "sudo", "cat", f"/var/tmp/release-cert.{suffix}"))
        certificate = json.loads((OUT / f"certification-{tag}.json").read_text())
        assert certificate["status"] == "passed"
        if tag != "initial":
            assert certificate["files"] == json.loads((OUT / "certification-initial.json").read_text())["files"]
        print(f"Native certification passed: {tag}", flush=True)

    async def seal(ip, vm, role):
        await b._ssh(ip, "sudo", original.guest_python, "-c", '''from pathlib import Path
import subprocess,shutil
subprocess.run(['launchctl','bootout','system/ai.macosagentworkbench.monitor'],check=False)
subprocess.run(['pkill','-CONT','-u','502'],check=False)
for name in ['Numbers','gimp-3.2','file-png','EventProbe','Terminal','Script Editor','System Settings']:
 subprocess.run(['pkill','-KILL','-u','502','-x',name],check=False)
for name in ['/Users/agent/Desktop/input','/Library/AgentWorkbench/EventProbe.app','/Library/AgentWorkbenchVerifier/saved','/Library/AgentWorkbenchVerifier/work']:
 shutil.rmtree(name,ignore_errors=True)
for name in ['/tmp/hm-event-probe.json','/var/run/macos_agent_workbench-monitor/control.json']:
 Path(name).unlink(missing_ok=True)
subprocess.run(['launchctl','bootstrap','system','/Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist'],check=False)
''')
        process = await asyncio.create_subprocess_exec(sys.executable, "scripts/seal_image.py", "--config", str(CONFIG),
                                                       "--vm", vm, "--role", role)
        assert await process.wait() == 0
        b._vm = None

    async def boot_existing(vm):
        b._vm = vm
        await b._lume("run", vm, "--storage", original.storage, "--detach", "--display", "none", "--vnc", "disabled",
                      "--no-clipboard-device", "--no-audio-device")
        for _ in range(120):
            info = await b._info(vm)
            ip = info.get("ipAddress")
            if ip:
                try:
                    if (await b._ssh(ip, "stat", "-f", "%Su", "/dev/console", timeout=8)).strip() == b"agent":
                        await b._ssh(ip, "sudo", "launchctl", "print", "gui/502", timeout=8)
                        return ip
                except Exception:
                    pass
            await asyncio.sleep(2)
        raise TimeoutError("Guest did not log in")

    probe = (".cache/provision-stage/EventProbe.app", "EventProbe.app")
    try:
        candidate = f"macos_agent_workbench-task-{revision}"
        ip = await b._boot(original.golden, candidate)
        await stage(ip, [("guest/bridge.py", "bridge.py"), ("scripts/certify_native.py", "certify_native.py"),
                         ("assets/campaign-release/campaign-master.xcf", "tasks/campaign-release/campaign-master.xcf"),
                         ("assets/campaign-refinement/campaign-master.xcf", "tasks/campaign-refinement/campaign-master.xcf"),
                         *[(f"assets/receivables-close/close-{i:02d}/month-end.numbers",
                            f"tasks/receivables-close/close-{i:02d}/month-end.numbers") for i in range(1, 4)], probe])
        await certify(ip, "initial")
        await seal(ip, candidate, "rollout")
        ip = await boot_existing(candidate)
        await stage(ip, [probe])
        await certify(ip, "reboot")
        await seal(ip, candidate, "rollout")
        clone = f"macos_agent_workbench-task-{revision}-validation"
        ip = await b._boot(candidate, clone)
        await stage(ip, [probe])
        await certify(ip, "clone")
        await seal(ip, clone, "rollout")
        await b._lume("clone", clone, config["golden"], "--source-storage", original.storage, "--dest-storage", original.storage)
        ip = await b._boot(original.verifier, config["verifier"])
        process = await asyncio.create_subprocess_exec(sys.executable, "scripts/provision_verifier.py", "--ip", ip,
                                                       "--ssh-key", original.ssh_key, "--known-hosts", original.known_hosts)
        assert await process.wait() == 0
        await seal(ip, config["verifier"], "verifier")
        (OUT / "provisioning.json").write_text(json.dumps({"status": "passed", "config": config,
            "source_golden": original.golden, "source_verifier": original.verifier,
            "selected": False, "permission_identities_unchanged": True}, indent=2))
        print("Candidate images ready; original worker selection unchanged", flush=True)
    finally:
        if b._vm and (await b._info(b._vm))["status"] != "stopped":
            await b._lume("stop", b._vm, "--storage", original.storage)
        fcntl.flock(lease, fcntl.LOCK_UN)
        lease.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output-config", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    if not args.revision or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in args.revision):
        parser.error("Revision must contain lowercase letters, numbers and hyphens")
    if args.output_config.exists():
        parser.error("Output config already exists")
    asyncio.run(main(args))
