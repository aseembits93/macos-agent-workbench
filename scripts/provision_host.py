"""Stage native applications, portable Python, setup tools, and initial assets in a VM.

This command is trusted provisioning only. It never operates on the host app bundles.
It leaves the VM ready for GUI permissions and certification instead of pretending
that copying applications establishes a usable golden image.
"""
import argparse
import json
import os
import plistlib
import subprocess
import sys
import shlex
import tarfile
import time

from build_monitor import build
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", default="macos_agent_workbench-base")
    parser.add_argument("--storage", type=Path, default=ROOT / ".local/vms")
    parser.add_argument("--lume", type=Path, default=ROOT / ".local/bin/lume")
    parser.add_argument("--ssh-key", type=Path, default=ROOT / ".local/ssh/id_ed25519")
    parser.add_argument("--known-hosts", type=Path, default=ROOT / ".local/ssh/known_hosts")
    args = parser.parse_args()
    env = os.environ | {"LUME_TELEMETRY_ENABLED": "false"}
    def lume(*parts, capture=False):
        command = [str(args.lume), *map(str, parts)]
        return subprocess.check_output(command, env=env) if capture else subprocess.run(command, env=env, check=True)
    info = json.loads(lume("get", args.vm, "--storage", args.storage, "-f", "json", capture=True))[0]
    if info["status"] == "stopped":
        lume("run", args.vm, "--storage", args.storage, "--detach", "--display", "none", "--no-clipboard-device", "--no-audio-device")
    elif info["status"] != "running":
        raise RuntimeError("Wait for VM installation and unattended setup to finish")
    ip = info.get("ipAddress")
    if not ip:
        raise RuntimeError("Guest has no management IP; wait for boot and pin its SSH host key")
    connection = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=yes",
        "-o", "IdentitiesOnly=yes", "-o", f"UserKnownHostsFile={args.known_hosts}", "-i", str(args.ssh_key)]
    def ssh(*parts):
        return subprocess.check_output(["ssh", *connection, f"lume@{ip}", shlex.join(map(str, parts))], timeout=600)
    def copy(source, destination):
        subprocess.run(["scp", *connection, str(source), f"lume@{ip}:{destination}"], check=True, timeout=600)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            ssh("/usr/bin/true")
            break
        except subprocess.CalledProcessError:
            time.sleep(2)
    else:
        raise RuntimeError("Guest SSH unavailable; finish guest setup before staging")
    stage = ROOT / ".cache/provision-stage"
    stage.mkdir(parents=True, exist_ok=True)
    package = stage / "Applications.tar"
    if not package.exists():
        with tarfile.open(package, "w") as archive:
            for name in ["CuaDriver", "GIMP", "Numbers Creator Studio"]:
                archive.add(Path("/Applications") / f"{name}.app", arcname=f"{name}.app")
    copy(package, "/var/tmp/Applications.tar")
    ssh("sudo", "-n", "tar", "-xf", "/var/tmp/Applications.tar", "-C", "/Applications")
    ssh("sudo", "-n", "touch", "/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM")
    python_root = Path(sys.base_prefix)
    runtime = stage / "python.tar"
    if not runtime.exists():
        with tarfile.open(runtime, "w") as archive:
            archive.add(python_root, arcname="python")
    copy(runtime, "/var/tmp/python.tar")
    ssh("sudo", "-n", "mkdir", "-p", "/Library/AgentWorkbench")
    ssh("sudo", "-n", "tar", "-xf", "/var/tmp/python.tar", "-C", "/Library/AgentWorkbench")
    ssh("sudo", "-n", "/Library/AgentWorkbench/python/bin/python3", "-m", "venv", "--without-pip", "/Library/AgentWorkbench/venv")
    probe_app = stage / "EventProbe.app"
    (probe_app / "Contents/MacOS").mkdir(parents=True, exist_ok=True)
    monitor_app = build(stage)
    subprocess.run(["swiftc", str(ROOT / "provision/Display.swift"), "-o", str(stage / "hm-display")], check=True)
    subprocess.run(["swiftc", str(ROOT / "guest/EventProbe.swift"), "-o", str(probe_app / "Contents/MacOS/EventProbe")], check=True)
    (probe_app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "ai.macosagentworkbench.EventProbe",
        "CFBundleName": "EventProbe", "CFBundleExecutable": "EventProbe", "CFBundlePackageType": "APPL"}))
    subprocess.run(["codesign", "--force", "--sign", "-", str(probe_app)], check=True)
    payload = stage / "payload.tar"
    with tarfile.open(payload, "w") as archive:
        for path, name in [(monitor_app, "AgentWorkbenchMonitor.app"),
            (stage / "ai.macosagentworkbench.monitor.plist", "ai.macosagentworkbench.monitor.plist"),
            (ROOT / "guest/monitor_client.py", "monitor_client.py"),
            (stage / "hm-display", "hm-display"), (probe_app, "EventProbe.app"),
            (ROOT / "guest/bridge.py", "bridge.py"), (ROOT / "provision/pf.conf", "pf.conf"),
            (ROOT / "provision/guest_setup.sh", "guest_setup.sh"),
            (ROOT / "provision/configure_login.py", "configure_login.py"),
            (ROOT / "provision/driver-capabilities.yaml", "driver-capabilities.yaml"),
            (ROOT / "scripts/certify_native.py", "certify_native.py")]:
            archive.add(path, arcname=name)
        for i in range(1, 7):
            instance = f"ar-{i:02d}"
            archive.add(ROOT / "assets/receivables" / instance / "receivables.numbers",
                        arcname=f"tasks/receivables/{instance}/receivables.numbers")
        for i in range(1, 4):
            instance = f"close-{i:02d}"
            archive.add(ROOT / "assets/receivables-close" / instance / "month-end.numbers",
                        arcname=f"tasks/receivables-close/{instance}/month-end.numbers")
        archive.add(ROOT / "assets/campaign/campaign.xcf", arcname="tasks/campaign/campaign.xcf")
        archive.add(ROOT / "assets/campaign-release/campaign-master.xcf", arcname="tasks/campaign-release/campaign-master.xcf")
        archive.add(ROOT / "assets/campaign-refinement/campaign-master.xcf", arcname="tasks/campaign-refinement/campaign-master.xcf")
    copy(payload, "/var/tmp/payload.tar")
    ssh("sudo", "-n", "tar", "-xf", "/var/tmp/payload.tar", "-C", "/Library/AgentWorkbench")
    print("Applications and task inputs staged. Configure the standard GUI user, TCC, verifier clone, and certification per docs/setup.md.")


if __name__ == "__main__":
    main()
