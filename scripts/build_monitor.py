"""Build the immutable signed app and system service used by a sealed image."""
import argparse
import plistlib
import subprocess
from pathlib import Path


def build(destination: Path, uid: int = 502):
    app = destination / "AgentWorkbenchMonitor.app"
    executable = app / "Contents/MacOS/hm-monitor"
    executable.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["swiftc", str(Path(__file__).resolve().parents[1] / "guest/Guard.swift"),
                    "-o", str(executable)], check=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "ai.macosagentworkbench.monitor", "CFBundleName": "AgentWorkbench Monitor",
        "CFBundleDisplayName": "AgentWorkbench Monitor", "CFBundleExecutable": "hm-monitor",
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "2", "LSUIElement": True, "NSAppSleepDisabled": True,
        "NSInputMonitoringUsageDescription": "Verify native keyboard and mouse events in isolated task VMs.",
        "NSScreenCaptureUsageDescription": "Guard task windows in isolated task VMs."}))
    # The immutable image pins this signature and executable hash. A rebuilt app
    # requires provisioning its grants again; clones use exactly the same bytes.
    subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", "ai.macosagentworkbench.monitor", str(app)], check=True)
    (destination / "ai.macosagentworkbench.monitor.plist").write_bytes(plistlib.dumps({
        "Label": "ai.macosagentworkbench.monitor", "ProgramArguments": ["/bin/launchctl", "asuser", str(uid),
            "/Applications/AgentWorkbenchMonitor.app/Contents/MacOS/hm-monitor", str(uid)],
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 3, "ProcessType": "Interactive",
        "AssociatedBundleIdentifiers": ["ai.macosagentworkbench.monitor"],
        "StandardErrorPath": "/var/log/macos_agent_workbench-monitor.log"}))
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--uid", type=int, default=502)
    args = parser.parse_args()
    build(args.destination, args.uid)
