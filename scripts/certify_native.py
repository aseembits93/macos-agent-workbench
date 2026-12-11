"""Run inside a DISPOSABLE certification VM as root, never on the host or in an episode.

Requires the dedicated GUI user, provisioned TCC, native apps, driver, and guard.
This script only issues a certificate when every implemented native check succeeds.
"""
import hashlib
import json
import os
import subprocess
import time
import importlib.util
import plistlib
import signal
import threading
import sys
from pathlib import Path

ROOT = Path("/Library/AgentWorkbench")
DRIVER = "/Applications/CuaDriver.app/Contents/MacOS/cua-driver"
STATUS = Path("/var/run/macos_agent_workbench-monitor/status.json")


def main():
    assert os.geteuid() == 0 and Path("/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM").exists()
    sys.path.insert(0, str(ROOT))
    from monitor_client import Monitor
    assert not (ROOT / "PROVISIONING_CONSENT").exists()
    uid = subprocess.check_output(["id", "-u", "agent"], text=True).strip()
    def agent(*args):
        return subprocess.check_output(["launchctl", "asuser", uid, "sudo", "-H", "-u", "agent", *args], timeout=30)
    def call(tool, arguments):
        value = json.loads(agent(DRIVER, "call", tool, json.dumps(arguments)))
        return value
    def verify_delivery(tool, result):
        assert result == {"route": "global_input", "effect": "unverifiable",
                          "delivery": {"mode": "not_applicable"}}
        evidence.setdefault("driver_responses", {})[tool] = result
    def wait_status(process):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            assert process.poll() is None, "Native guard exited during startup"
            if STATUS.exists():
                return json.loads(STATUS.read_text())
            time.sleep(.1)
        raise RuntimeError("Native guard startup deadline exceeded")
    def restart_monitor():
        previous = json.loads(STATUS.read_text())["service_id"] if STATUS.exists() else None
        subprocess.check_call(["launchctl", "kickstart", "-k", "system/ai.macosagentworkbench.monitor"])
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                state = Monitor.read()
                if state["service_id"] != previous and state["healthy"]:
                    return
            except (OSError, ValueError, RuntimeError):
                pass
            time.sleep(.1)
        raise RuntimeError("Provisioned monitor service did not become healthy")
    def wait_probe():
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            state = Monitor.read()
            if state["foreground"] == "ai.macosagentworkbench.EventProbe":
                time.sleep(1)
                return
            time.sleep(.2)
        raise RuntimeError("Native probe activation deadline exceeded")
    def wait_probe_window(guard):
        # Foreground activation can precede the asynchronous window snapshot.
        # Match rollout reset: establish a real, stable document window before
        # promoting enforcement, without requesting consent or replaying input.
        deadline = time.monotonic() + 30
        stable_since = None
        samples = []
        try:
            while time.monotonic() < deadline:
                state = guard.sample()
                if not state["healthy"] or state["policy_violation"]:
                    raise RuntimeError("Monitor unavailable while waiting for probe window")
                matches = [window for window in state["windows"]
                    if window["title"] == "AgentWorkbench Event Probe"
                    and window["pid"] == state["application_pid"]
                    and window["bounds"].get("Width", 0) >= 400
                    and window["bounds"].get("Height", 0) >= 300]
                ready = state["foreground"] == "ai.macosagentworkbench.EventProbe" and len(matches) == 1
                samples.append({key: state[key] for key in ["sequence", "monotonic_time", "healthy",
                    "foreground", "application_pid", "windows", "screen_access", "input_access",
                    "window_inspection_pending"]} | {"ready": ready})
                stable_since = (stable_since or time.monotonic()) if ready else None
                if stable_since is not None and time.monotonic() - stable_since >= 3:
                    return
                time.sleep(.2)
            raise RuntimeError("Native probe window readiness deadline exceeded")
        finally:
            (ROOT / "certification-window-readiness.json").write_text(json.dumps(samples, indent=2))
    evidence = {"status": "running", "driver_version": "0.23.2", "checks": {}}
    evidence["macos"] = subprocess.check_output(["sw_vers"], text=True).strip()
    evidence["applications"] = {}
    for name in ["CuaDriver", "Numbers Creator Studio", "GIMP"]:
        info = plistlib.loads(Path(f"/Applications/{name}.app/Contents/Info.plist").read_bytes())
        evidence["applications"][name] = {
            "version": info["CFBundleShortVersionString"], "bundle_id": info["CFBundleIdentifier"]}
    spec = importlib.util.spec_from_file_location("guest_bridge", ROOT / "bridge.py")
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    bridge.UID = int(uid)
    evidence["checks"]["quiet_desktop"] = bridge.require_quiet_desktop()
    subprocess.check_call(["/sbin/pfctl", "-f", str(ROOT / "pf.conf")], stdout=subprocess.DEVNULL)
    subprocess.run(["/sbin/pfctl", "-e"], stdout=subprocess.DEVNULL, check=False)
    assert "Enabled" in subprocess.check_output(["/sbin/pfctl", "-s", "info"], text=True)
    subprocess.check_call(["launchctl", "asuser", uid, str(ROOT / "hm-display"), "--set"], stdout=subprocess.DEVNULL)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            if call("get_desktop_state", {}).get("scale_factor") == 1:
                break
        except (subprocess.SubprocessError, ValueError):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Native certification capture readiness deadline exceeded")
    permissions = call("check_permissions", {"prompt": False, "probe_direct_capture": False})
    assert permissions["source"]["attribution"] == "driver-daemon"
    assert permissions["source"]["bundle_id"] == "com.trycua.driver"
    assert permissions["accessibility"] and permissions["screen_recording"]
    evidence["driver_permissions"] = permissions
    restart_monitor()
    probe = ROOT / "EventProbe.app"
    subprocess.run(["pkill", "-KILL", "-u", uid, "-x", "EventProbe"], check=False)
    Path("/tmp/hm-event-probe.json").unlink(missing_ok=True)
    agent("open", "-a", str(probe), "--args", "/tmp/hm-event-probe.json")
    wait_probe()
    guard = Monitor("ai.macosagentworkbench.EventProbe")
    try:
        assert wait_status(guard)["active"] is False
        bridge.GUARD, bridge.STATUS = guard, STATUS
        wait_probe_window(guard)
        guard.activate()
        time.sleep(.3)
        baseline = wait_status(guard)
        assert baseline["active"] and baseline["healthy"] and baseline["policy_violation"] is None
        evidence["checks"]["monitor_service_identity"] = {key: baseline[key] for key in
            ["pid", "uid", "service_id", "screen_access", "input_access", "tap_enabled"]}
        assert any(window["title"] == "AgentWorkbench Event Probe" and
                   window["pid"] == baseline["application_pid"] for window in baseline["windows"]), json.dumps(baseline)
        evidence["checks"]["actual_window_title_visible"] = True
        evidence["checks"]["monitor_promoted_before_interaction"] = True
        evidence["checks"]["monotonic_heartbeat"] = {
            "clock": "mach_absolute_time", "max_age_seconds": 1,
            "observed_age_seconds": time.monotonic() - baseline["monotonic_time"]}
        assert 0 <= evidence["checks"]["monotonic_heartbeat"]["observed_age_seconds"] <= 1
        response = call("get_desktop_state", {})
        assert response["screenshot_mime_type"] == "image/png"
        assert response["scale_factor"] == 1
        assert [response[k] for k in ["screen_width", "screen_height", "screenshot_width", "screenshot_height"]] == [1440, 900, 1440, 900]
        evidence["checks"]["native_display_geometry"] = [1440, 900, 1]
        verify_delivery("type_text", call("type_text", {"scope": "desktop", "text": "EVENT PROOF 123", "delay_ms": 5}))
        time.sleep(.3)
        oracle = json.loads(Path("/tmp/hm-event-probe.json").read_text())
        assert oracle["text"] == "EVENT PROOF 123" and oracle["key_down"] > 0
        # Full display is fixed at 1440x900. AppKit frame origin is bottom-left.
        x, y, width, height = oracle["window"]
        verify_delivery("click", call("click", {"scope": "desktop", "x": int(x + 200),
                                                 "y": int(900 - y - 175), "button": "left", "count": 1}))
        time.sleep(.3)
        oracle = json.loads(Path("/tmp/hm-event-probe.json").read_text())
        assert oracle["clicks"] == 1 and oracle["mouse_down"] > 0
        status = json.loads(STATUS.read_text())
        assert status["keyboard_events"] > baseline["keyboard_events"]
        assert status["mouse_events"] > baseline["mouse_events"]
        evidence["checks"]["actual_input_events"] = oracle
        # A launch must latch permanently even if it immediately returns to the task.
        agent("open", "-a", "Terminal")
        time.sleep(.3)
        status = json.loads(STATUS.read_text())
        assert status["policy_violation"]
        evidence["checks"]["terminal_launch_rejected"] = status["policy_violation"]
    finally:
        restart_monitor()
        # Native launch tests intentionally stop recipients; resume only in this
        # disposable trusted certification session, never in a real episode.
        subprocess.run(["pkill", "-CONT", "-u", uid], check=False)
        subprocess.run(["pkill", "-KILL", "-u", uid, "-x", "Terminal"], check=False)

    def start_guard():
        restart_monitor()
        agent("open", "-a", str(probe))
        wait_probe()
        process = Monitor("ai.macosagentworkbench.EventProbe")
        process.activate()
        baseline = wait_status(process)
        assert baseline["healthy"] and baseline["policy_violation"] is None
        return process

    guard = start_guard()
    try:
        agent("open", "-a", "Script Editor")
        time.sleep(.5)
        state = json.loads(STATUS.read_text())
        assert state["policy_violation"]
        evidence["checks"]["script_editor_launch_rejected"] = state["policy_violation"]
    finally:
        restart_monitor()
        subprocess.run(["pkill", "-CONT", "-u", uid], check=False)
        subprocess.run(["pkill", "-KILL", "-u", uid, "-x", "Script Editor"], check=False)

    # Exercise the production guest watchdog against an actual killed guard and
    # require the native recipient to be suspended, independent of host polling.
    guard = start_guard()
    bridge.GUARD, bridge.STATUS, bridge.UID = guard, STATUS, int(uid)
    bridge.INIT = {"application": "ai.macosagentworkbench.EventProbe"}
    watcher = threading.Thread(target=bridge.watchdog, daemon=True)
    watcher.start()
    guard.kill()
    watcher.join(timeout=2)
    try:
        assert bridge.SEALED and not watcher.is_alive()
        pid = subprocess.check_output(["pgrep", "-u", uid, "-x", "EventProbe"], text=True).strip()
        state = subprocess.check_output(["ps", "-o", "state=", "-p", pid], text=True)
        assert "T" in state
        evidence["checks"]["monitor_loss_stops_recipient"] = True
    finally:
        subprocess.run(["pkill", "-CONT", "-u", uid], check=False)

    # A live but suspended monitor must fail the unchanged freshness bound;
    # process existence alone is never enough to keep input enabled.
    guard = start_guard()
    bridge.GUARD, bridge.SEALED, bridge.WATCHDOG_ERROR = guard, False, None
    watcher = threading.Thread(target=bridge.watchdog, daemon=True)
    watcher.start()
    started = time.monotonic()
    os.kill(guard.pid, signal.SIGSTOP)
    watcher.join(timeout=3)
    try:
        assert bridge.SEALED and not watcher.is_alive()
        pid = subprocess.check_output(["pgrep", "-u", uid, "-x", "EventProbe"], text=True).strip()
        assert "T" in subprocess.check_output(["ps", "-o", "state=", "-p", pid], text=True)
        evidence["checks"]["stalled_monitor_stops_recipient"] = {
            "passed": True, "seconds": time.monotonic() - started}
    finally:
        bridge.SEALED = True
        os.kill(guard.pid, signal.SIGCONT)
        subprocess.check_call(["launchctl", "bootout", "system/ai.macosagentworkbench.monitor"])
        subprocess.run(["pkill", "-CONT", "-u", uid], check=False)
        # The watchdog also fenced the task user's GUI support processes.
        # Restore those trusted test prerequisites before rebinding AppKit.
        subprocess.check_call(["launchctl", "bootstrap", "system", "/Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist"])
        restart_monitor()

    guard = start_guard()
    bridge.GUARD = guard
    bridge.APP_PID = int(subprocess.check_output(["pgrep", "-u", uid, "-x", "EventProbe"]))
    bridge.DRIVER_PIDS = [int(pid) for pid in subprocess.check_output(["pgrep", "-u", uid, "-x", "cua-driver"]).split()]
    try:
        bridge.freeze_recipients()
        time.sleep(.4)
        assert guard.sample()["sealed"] and not guard.sample()["input_ready"]
        for pid in [bridge.APP_PID, *bridge.DRIVER_PIDS]:
            assert "T" in subprocess.check_output(["ps", "-o", "state=", "-p", str(pid)], text=True)
        evidence["checks"]["explicit_seal_stops_recipients"] = True
        evidence["checks"]["sealed_monitor_never_resumes_pending_inspection"] = True
    finally:
        # The sealed monitor deliberately keeps recipients stopped. Remove it
        # before restoring trusted fixture processes so cleanup cannot refence.
        subprocess.check_call(["launchctl", "bootout", "system/ai.macosagentworkbench.monitor"])
        subprocess.run(["pkill", "-CONT", "-u", uid], check=False)
        subprocess.check_call(["launchctl", "bootstrap", "system", "/Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist"])

    guard = start_guard()
    try:
        subprocess.run(["pkill", "-KILL", "-u", uid, "-x", "EventProbe"], check=True)
        time.sleep(.5)
        state = json.loads(STATUS.read_text())
        assert not state["healthy"] and state["infrastructure_error"] == "task_application_exited"
        assert state["policy_violation"] is None, json.dumps(state)
        evidence["checks"]["application_exit_is_infrastructure_failure"] = True
    finally:
        restart_monitor()
        subprocess.run(["pkill", "-CONT", "-u", uid], check=False)
    # Content removal and privileges are independent of process-monitor observations.
    gimp_plugins = Path("/Applications/GIMP.app/Contents/lib/gimp/3.0/plug-ins")
    assert not any(any(token in x.name.lower() for token in ("python", "script-fu", "console", "eval")) for x in gimp_plugins.iterdir())
    assert not any(gimp_plugins.rglob("*.py"))
    for path in [gimp_plugins, Path('/Users/agent/Library/Application Support/GIMP'), ROOT]:
        assert path.stat().st_uid == 0 and not path.stat().st_mode & 0o022
        check = subprocess.run(["sudo", "-u", "agent", "test", "-w", str(path)])
        assert check.returncode != 0
    evidence["checks"]["scripting_plugins_removed"] = True
    evidence["checks"]["plugin_install_denied"] = True
    assert not Path("/Library/AgentWorkbenchVerifier").exists()
    evidence["checks"]["verifier_absent"] = True
    evidence["pf_rules"] = subprocess.check_output(["pfctl", "-sr"], text=True)
    assert "block drop all" in evidence["pf_rules"]
    for family, address in [("4", "1.1.1.1"), ("6", "2606:4700:4700::1111")]:
        # Direct IPs distinguish an egress block from a DNS-only failure.
        script = ("import socket; "
                  f"s=socket.socket(socket.AF_INET{'6' if family == '6' else ''}, socket.SOCK_STREAM); "
                  f"s.settimeout(3); s.connect(({address!r}, 443))")
        network = subprocess.run(["sudo", "-H", "-u", "agent", str(ROOT / "venv/bin/python3"),
                                  "-c", script], capture_output=True)
        assert network.returncode != 0
        evidence["checks"]["network_blocked_" + family] = True
        evidence.setdefault("egress_results", {})[family] = network.stderr.decode().splitlines()[-1]
    evidence["files"] = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in
        [Path("/Applications/AgentWorkbenchMonitor.app/Contents/MacOS/hm-monitor"),
         Path("/Applications/AgentWorkbenchMonitor.app/Contents/Info.plist"),
         Path("/Applications/AgentWorkbenchMonitor.app/Contents/_CodeSignature/CodeResources"),
         Path("/Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist"),
         ROOT / "monitor_client.py", ROOT / "hm-display", ROOT / "bridge.py", ROOT / "pf.conf",
         ROOT / "driver-capabilities.yaml", ROOT / "tasks/campaign-release/campaign-master.xcf", Path(DRIVER),
         ROOT / "tasks/campaign-refinement/campaign-master.xcf",
         Path('/Applications/Numbers Creator Studio.app/Contents/MacOS/Numbers'),
         Path('/Applications/GIMP.app/Contents/MacOS/gimp-3.2'),
         Path('/Applications/GIMP.app/Contents/lib/gimp/3.0/plug-ins/file-png/file-png'),
         Path('/System/Library/Fonts/Helvetica.ttc'),
         Path('/Users/agent/Library/Application Support/GIMP/3.0/gimprc'),
         Path('/Users/agent/Library/Application Support/GIMP/3.2/gimprc'),
         *[ROOT / "tasks/receivables-close" / f"close-{i:02d}" / "month-end.numbers"
           for i in range(1, 4)]]}
    evidence["status"] = "passed"
    (ROOT / "certification.json").write_text(json.dumps(evidence, indent=2))
    print(json.dumps(evidence, indent=2), end="")  # Match the certified file byte for byte.


if __name__ == "__main__":
    main()
