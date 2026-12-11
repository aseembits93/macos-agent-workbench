"""Trusted PNG-export regression inside a disposable guest; never an agent attempt."""
import base64
import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path("/Library/AgentWorkbench")
EVIDENCE = Path("/var/tmp/macos_agent_workbench-export-proof")


def main(confirmation="keyboard", repetitions=1):
    assert os.geteuid() == 0 and Path("/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM").exists()
    assert not (ROOT / "PROVISIONING_CONSENT").exists()
    EVIDENCE.mkdir(mode=0o700, exist_ok=True)
    for name in ["export.json", "export-dialog.png", "export-probe.png", "transition-timeout.png"]:
        (EVIDENCE / name).unlink(missing_ok=True)
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("export_bridge", ROOT / "bridge.py")
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    bridge.INIT = dict(task_id="campaign", instance_id="winter-01", application="org.gimp.gimp",
                       episode_id="trusted-export-regression", token="unused-private-test",
                       certification_sha256=hashlib.sha256((ROOT / "certification.json").read_bytes()).hexdigest())
    evidence = {"kind": "trusted_native_export_regression_not_agent_attempt", "status": "running"}
    evidence["confirmation"] = confirmation
    evidence["exports"] = []
    trace_stop = threading.Event()

    def trace_monitor():
        with (EVIDENCE / "monitor.jsonl").open("w") as stream:
            sequence = None
            while not trace_stop.wait(.02):
                value = json.loads(bridge.STATUS.read_text())
                if value["sequence"] != sequence:
                    value["observed_monotonic"] = time.monotonic()
                    stream.write(json.dumps(value) + "\n")
                    stream.flush()
                    sequence = value["sequence"]

    def wait_for(condition, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = bridge.GUARD.sample()
            if condition(value):
                return value
            time.sleep(.1)
        evidence["last_status"] = value
        processes = subprocess.check_output(["ps", "-axo", "pid,ppid,uid,stat,comm,args"], text=True)
        evidence["gimp_processes"] = [line for line in processes.splitlines() if "/Applications/GIMP.app/" in line]
        if value["healthy"] and value["policy_violation"] is None:
            shot = bridge.driver("get_desktop_state", {})
            (EVIDENCE / "transition-timeout.png").write_bytes(base64.b64decode(shot["screenshot_png_b64"]))
        raise RuntimeError("Native export transition deadline exceeded")

    def deliver(tool, **arguments):
        bridge.require_guard()
        reply = bridge.driver(tool, dict(scope="desktop", **arguments))
        assert reply == {"route": "global_input", "effect": "unverifiable",
                         "delivery": {"mode": "not_applicable"}}
        bridge.wait_for_guard_sample(time.monotonic())

    def open_export(name):
        deliver("hotkey", keys=["cmd", "shift", "e"])
        deliver("hotkey", keys=["cmd", "a"])
        deliver("type_text", text=f"/Users/agent/Desktop/output/{name}", delay_ms=5)
        deliver("press_key", key="return")
        # GTK's modal exporter is not a layer-zero document window. Its native
        # foreground identity and the resulting decoded PNG establish readiness.
        state = wait_for(lambda s: s["foreground_is_task_exporter"])
        assert state["healthy"] and state["policy_violation"] is None
        assert state["foreground_executable"] == "/Applications/GIMP.app/Contents/lib/gimp/3.0/plug-ins/file-png/file-png"
        return state

    try:
        bridge.preflight()
        watcher = threading.Thread(target=bridge.watchdog, daemon=True)
        watcher.start()
        trace = threading.Thread(target=trace_monitor, daemon=True)
        trace.start()
        for index in range(repetitions):
            name = "export-probe.png" if index == 0 else f"export-probe-{index}.png"
            evidence["exporter"] = open_export(name)
            shot = bridge.driver("get_desktop_state", {})
            (EVIDENCE / f"export-dialog-{index}.png").write_bytes(base64.b64decode(shot["screenshot_png_b64"]))
            if index == 0:
                shutil.copyfile(EVIDENCE / "export-dialog-0.png", EVIDENCE / "export-dialog.png")
            if confirmation == "mouse":
                # Fixed native dialog geometry on the certified 1440x900 image.
                deliver("click", x=931, y=678, button="left", count=1)
            else:
                deliver("press_key", key="return")
            output = Path("/Users/agent/Desktop/output") / name
            returned = wait_for(lambda s: output.exists() and not s["foreground_is_task_exporter"])
            assert returned["healthy"] and returned["policy_violation"] is None
            assert returned["foreground"] == "org.gimp.gimp"
            inspected = subprocess.check_output(["sips", "-g", "pixelWidth", "-g", "pixelHeight",
                                                 "-g", "format", str(output)], text=True)
            properties = dict(line.strip().split(": ", 1) for line in inspected.splitlines() if ": " in line)
            assert properties == {"pixelWidth": "1200", "pixelHeight": "1200", "format": "png"}
            shutil.copyfile(output, EVIDENCE / name)
            evidence["exports"].append({"file": name, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                                         "healthy_after_export": True, "activation_history": returned["activation_history"]})
        evidence["png_export_succeeded"] = True
        evidence["png_sha256"] = evidence["exports"][0]["sha256"]

        # The helper exception must retain policy enforcement and recipient fencing.
        second = open_export("export-fence-probe.png")
        helper_pid = second["foreground_pid"]
        bridge.as_agent("/usr/bin/open", "-a", "Terminal")
        stopped = wait_for(lambda s: s["policy_violation"] is not None)
        assert "com.apple.Terminal" in stopped["policy_violation"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = subprocess.check_output(["ps", "-o", "state=", "-p", str(helper_pid)], text=True).strip()
            if "T" in state:
                break
            time.sleep(.1)
        else:
            raise RuntimeError("PNG helper was not stopped after the violation")
        evidence["terminal_rejected_with_exporter_active"] = stopped["policy_violation"]
        evidence["exporter_suspended"] = {"pid": helper_pid, "state": state}
        evidence["status"] = "passed"
    except Exception as error:
        evidence.update(status="failed", error=f"{type(error).__name__}: {error}")
        if bridge.GUARD is not None:
            try:
                evidence["last_status"] = bridge.GUARD.sample(max_age=10)
            except (OSError, ValueError, RuntimeError):
                pass
        raise
    finally:
        bridge.SEALED = True
        if "watcher" in locals():
            watcher.join(timeout=2)
        trace_stop.set()
        if "trace" in locals():
            trace.join(timeout=2)
        (EVIDENCE / "export.json").write_text(json.dumps(evidence, indent=2))
        subprocess.run(["launchctl", "bootout", "system/ai.macosagentworkbench.monitor"], check=True)
        subprocess.run(["pkill", "-CONT", "-u", "502"], check=False)
        for name in ["gimp-3.2", "file-png", "Terminal"]:
            subprocess.run(["pkill", "-KILL", "-u", "502", "-x", name], check=False)
        shutil.rmtree("/Users/agent/Desktop/input", ignore_errors=True)
        for name in ["export-probe.png", "export-fence-probe.png", *[f"export-probe-{i}.png" for i in range(1, repetitions)]]:
            (Path("/Users/agent/Desktop/output") / name).unlink(missing_ok=True)
        subprocess.run(["launchctl", "bootstrap", "system", "/Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist"], check=True)
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirmation", choices=["keyboard", "mouse"], default="keyboard")
    parser.add_argument("--repetitions", type=int, choices=range(1, 21), default=1)
    args = parser.parse_args()
    main(args.confirmation, args.repetitions)
