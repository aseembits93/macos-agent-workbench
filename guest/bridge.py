"""Root-owned, guest-only broker. An authenticated host control channel, not an agent API.

No arbitrary command endpoint. Starts after trusted task setup, then exposes only
the pinned desktop actuator, screenshots, liveness, sealing, and bounded collection.
"""
import base64
import hashlib
import io
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from monitor_client import Monitor, bind_to_logged_in_gui

ROOT = Path("/Library/AgentWorkbench")
DRIVER = "/Applications/CuaDriver.app/Contents/MacOS/cua-driver"
STATUS = Path("/var/run/macos_agent_workbench-monitor/status.json")
OUTPUT = Path("/Users/agent/Desktop/output")
NOTIFICATION_PREFS = Path("/Users/agent/Library/Group Containers/group.com.apple.usernoted/Library/Preferences/group.com.apple.usernoted.plist")
LOCK = threading.RLock()
SEALED = False
POLICY = None
WATCHDOG_ERROR = None
GUARD = None
INIT = None
UID = None
APP_PID = None
DRIVER_PIDS = []
TOOLS = {"click", "move_cursor", "drag", "scroll", "type_text", "press_key", "hotkey"}


def run(*args, timeout=20):
    return subprocess.check_output(args, timeout=timeout, stderr=sys.stderr)


def as_agent(*args, timeout=20):
    return run("/bin/launchctl", "asuser", str(UID), "/usr/bin/sudo", "-H", "-u", "agent", *args, timeout=timeout)


def require_quiet_desktop():
    """Read the provisioned macOS 27 Tips settings; never dismiss UI at reset.

    The enabled bit was checked against the native Notifications toggle. The
    pinned OS stores these settings in the usernoted group container. Unknown
    or missing state requires provisioning rather than assuming silence.
    """
    try:
        preferences = plistlib.loads(NOTIFICATION_PREFS.read_bytes())
        tips = [app for app in preferences["apps"] if app.get("bundle-id") == "com.apple.tips"]
        flags = tips[0]["flags"] if len(tips) == 1 else None
        if (preferences.get("version") != 1 or type(flags) is not int
                or flags < 0 or flags & (1 << 25)):
            raise ValueError("Tips notification setting is enabled or unknown")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise RuntimeError("Desktop notification suppression unavailable; reprovision image") from error
    return {"tips_notifications_enabled": False, "tips_flags": flags,
            "preferences_version": 1}


def status():
    value = GUARD.sample()
    for key in ["windows", "application_pid", "service_id", "generation", "uid",
                "screen_access", "input_access", "tap_enabled", "foreground_pid",
                "foreground_executable", "foreground_is_task_exporter", "unix_time",
                "monotonic_time", "sample_interval_seconds", "sample_duration_seconds", "activation_history",
                "focus_transitions", "completed_focus_transitions", "sample_phases",
                "previous_status_publication_seconds", "max_status_publication_seconds",
                "window_inspection_pending", "window_inspection_age_seconds", "max_window_inspection_seconds",
                "completed_window_inspections", "window_pauses", "driver_pause_reasons"]:
        value.pop(key, None)
    active = value.pop("active", False)
    value.pop("sealed", None)
    value["healthy"] = value["healthy"] and active
    if WATCHDOG_ERROR:
        value["healthy"] = False
        value["input_ready"] = False
        value["infrastructure_error"] = value.get("infrastructure_error") or WATCHDOG_ERROR
    # sample() already checks freshness, PID, and service identity atomically.
    value.pop("pid")
    if POLICY:
        value["policy_violation"] = POLICY
    value["attested"] = active  # Root-owned certification plus promoted enforcement.
    return value


def require_guard():
    deadline = time.monotonic() + 3.5
    while True:
        value = status()
        if not value["healthy"] or value["policy_violation"]:
            raise RuntimeError("Guest guard refused interaction")
        if value.get("input_ready", True):
            if value["foreground"] not in {INIT["application"], "com.apple.appkit.xpc.openAndSavePanelService"}:
                raise RuntimeError("Guest guard refused interaction")
            return value
        # The monitor has already suspended the driver during window inspection
        # or a verified PNG-helper focus transition. Its one-second heartbeat
        # freshness still applies on every read. Never send/replay input here.
        if time.monotonic() >= deadline:
            raise RuntimeError("Guest input readiness deadline exceeded")
        time.sleep(.01)


def wait_for_guard_sample(after):
    """Await evidence after delivery, without ever repeating the input action."""
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        require_guard()
        if json.loads(STATUS.read_text())["monotonic_time"] >= after:
            return
        time.sleep(.02)
    raise RuntimeError("No fresh native event monitor sample after input")


def watchdog():
    """Sealing must not wait for a long type_text call to release the input lock."""
    global SEALED, WATCHDOG_ERROR
    while not SEALED:
        time.sleep(.1)
        if SEALED:
            return
        try:
            require_guard()
        except Exception as error:
            if SEALED:
                return
            # The native service may recover after a stale sample. Fencing is
            # terminal: retain its original cause instead of reporting healthy
            # while the actuator remains stopped and capture times out.
            WATCHDOG_ERROR = WATCHDOG_ERROR or str(error) or type(error).__name__
            SEALED = True
            try:
                GUARD.command("seal")
            except Exception:
                # Do not leave a recovering monitor able to resume recipients
                # if its permanent seal command could not be persisted.
                if GUARD is not None:
                    try:
                        GUARD.kill()
                    except Exception:
                        pass  # Still fence every recipient below.
            subprocess.run(["/usr/bin/pkill", "-STOP", "-u", str(UID)], stderr=sys.stderr)
            return


def freeze_recipients():
    # Protected macOS services can refuse SIGSTOP even to root. Stop the whole
    # task account to include exporters, then independently require the two
    # certified input recipients to be stopped or already gone.
    monitor_error = None
    if GUARD is not None:
        try:
            GUARD.seal()
        except Exception as error:
            monitor_error = error
            try:
                GUARD.kill()
            except Exception:
                pass  # Recipient suspension must still be attempted.
    subprocess.run(["/usr/bin/pkill", "-STOP", "-u", str(UID)], stderr=sys.stderr)
    if not DRIVER_PIDS:
        raise RuntimeError("Missing driver process identity")
    for pid in [APP_PID, *DRIVER_PIDS]:
        if pid is None:
            raise RuntimeError("Missing task/driver process identity")
        state = subprocess.run(["/bin/ps", "-o", "state=", "-p", str(pid)],
                               capture_output=True, text=True).stdout.strip()
        if state and not any(letter in state for letter in ["T", "Z"]):
            raise RuntimeError("Input recipient did not stop")
    if monitor_error is not None:
        raise RuntimeError("Native monitor did not acknowledge permanent sealing") from monitor_error


def driver(tool, args, timeout=20):
    data = as_agent(DRIVER, "call", tool, json.dumps(args), timeout=timeout)
    # The pinned one-shot CLI prints structuredContent directly. Its MCP
    # transport uses an envelope; do not mistake CLI output for that envelope.
    result = json.loads(data)
    if not isinstance(result, dict):
        raise RuntimeError("Unexpected driver CLI response")
    return result


def check_route(tool, args):
    fields = {
        "click": {"x", "y", "button", "count"}, "move_cursor": {"x", "y"},
        "drag": {"from_x", "from_y", "to_x", "to_y", "duration_ms", "steps"},
        "scroll": {"x", "y", "direction", "amount"}, "type_text": {"text", "delay_ms"},
        "press_key": {"key"}, "hotkey": {"keys"}}
    if tool not in TOOLS or set(args) != fields[tool] | {"scope"} or args["scope"] != "desktop":
        raise ValueError("Unexpected actuator route")


def collect(names):
    allowed = (["month-end-close.numbers"] if INIT["task_id"] == "receivables-close" else
               ["receivables-close.numbers"] if INIT["task_id"] == "receivables" else
               ["winter-square.xcf", "winter-square.png", "winter-story.xcf", "winter-story.png",
                "winter-banner.xcf", "winter-banner.png", "frost-cutout.png"]
               if INIT["instance_id"] == "release-02" else
               ["winter-square.xcf", "winter-square.png", "winter-story.xcf", "winter-story.png", "midnight-cutout.png"]
               if INIT["instance_id"] == "release-01" else ["winter-release.xcf", "winter-release.png"])
    if names != allowed or not SEALED:
        raise ValueError("Invalid deliverable collection")
    stream = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name in allowed:
            path = OUTPUT / name
            if not path.exists() and not path.is_symlink():
                continue
            paths = [path] + (list(path.rglob("*")) if path.is_dir() else [])
            if len(paths) > 2000:
                raise ValueError("Too many artifact entries")
            for entry in paths:
                st = entry.lstat()
                if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) or st.st_nlink > (1 if entry.is_file() else 10000):
                    raise ValueError("Artifact links or special files prohibited")
                total += st.st_size
                if total > 128 * 1024 * 1024:
                    raise ValueError("Artifact size limit")
                archive.add(entry, arcname=str(entry.relative_to(OUTPUT)), recursive=False)
    return {"tar_base64": base64.b64encode(stream.getvalue()).decode()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        global SEALED, POLICY
        if self.headers.get("Authorization") != "Bearer " + INIT["token"]:
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 8192:
                raise ValueError("Request size")
            body = json.loads(self.rfile.read(length))
            if self.path == "/guard":
                result = status()
            elif self.path == "/health":
                result = {"ready": True}
            else:
                with LOCK:
                    if self.path == "/seal":
                        # Freeze all task-user exporters/plugins too. Management and
                        # the privileged monitor belong to other users and keep running.
                        freeze_recipients()
                        SEALED = True
                        result = {"sealed": True}
                    elif self.path == "/collect":
                        result = collect(body["deliverables"])
                    elif not SEALED and self.path == "/capture":
                        require_guard()
                        response = driver("get_desktop_state", {})
                        if response.get("isError"):
                            raise RuntimeError("Capture failed")
                        if (response.get("screenshot_mime_type") != "image/png"
                                or response.get("scale_factor") != 1
                                or any(response.get(key) != expected for key, expected in
                                    [("screen_width", 1440), ("screen_height", 900),
                                     ("screenshot_width", 1440), ("screenshot_height", 900)])):
                            raise ValueError("Expected native 1440x900 PNG with unit display scale")
                        result = {"png": response["screenshot_png_b64"]}
                    elif not SEALED and self.path == "/input":
                        require_guard()
                        check_route(body["tool"], body["arguments"])
                        result = {"structuredContent": driver(body["tool"], body["arguments"])}
                        wait_for_guard_sample(time.monotonic())
                        require_guard()
                    else:
                        raise ValueError("Closed or unknown endpoint")
            data = json.dumps(result).encode()
            self.send_response(200)
        except Exception as error:
            data = json.dumps({"error": str(error)}).encode()
            self.send_response(409)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def preflight():
    global UID, GUARD, APP_PID, DRIVER_PIDS
    if os.geteuid() != 0 or not (ROOT / "ROLLOUT_IMAGE").is_file():
        raise RuntimeError("Broker requires a dedicated provisioned rollout VM")
    UID = int(run("id", "-u", "agent"))
    cert_path = ROOT / "certification.json"
    if hashlib.sha256(cert_path.read_bytes()).hexdigest() != INIT["certification_sha256"]:
        raise RuntimeError("Certification mismatch")
    cert = json.loads(cert_path.read_text())
    if cert["status"] != "passed":
        raise RuntimeError("Native certification has not passed")
    for path, sha256 in cert["files"].items():
        file = Path(path)
        if file.stat().st_uid != 0 or file.stat().st_mode & 0o022 or hashlib.sha256(file.read_bytes()).hexdigest() != sha256:
            raise RuntimeError("Certified file changed or is user-writable")
    with open("/Applications/CuaDriver.app/Contents/Info.plist", "rb") as stream:
        if plistlib.load(stream)["CFBundleShortVersionString"] != "0.23.2":
            raise RuntimeError("Driver version mismatch")
    if (ROOT / "PROVISIONING_CONSENT").exists():
        raise RuntimeError("Image is still in permission provisioning mode")
    require_quiet_desktop()
    # PF is guest-only and loaded before the task opens. Loopback control remains private.
    run("/sbin/pfctl", "-f", str(ROOT / "pf.conf"))
    subprocess.run(["/sbin/pfctl", "-e"], stdout=sys.stderr, stderr=sys.stderr)
    if "Enabled" not in run("/sbin/pfctl", "-s", "info").decode():
        raise RuntimeError("Guest network isolation unavailable")
    task = INIT["task_id"]
    instance = INIT["instance_id"]
    if task == "receivables" and instance in {f"ar-{i:02d}" for i in range(1, 7)}:
        asset = ROOT / "tasks" / "receivables" / instance / "receivables.numbers"
    elif task == "receivables-close" and instance in {f"close-{i:02d}" for i in range(1, 4)}:
        asset = ROOT / "tasks" / "receivables-close" / instance / "month-end.numbers"
    elif task == "campaign" and instance == "winter-01":
        asset = ROOT / "tasks/campaign/campaign.xcf"
    elif task == "campaign" and instance == "release-01":
        asset = ROOT / "tasks/campaign-release/campaign-master.xcf"
    elif task == "campaign" and instance == "release-02":
        asset = ROOT / "tasks/campaign-refinement/campaign-master.xcf"
    else:
        raise ValueError("Unknown task")
    # Only this instance is readable by the GUI user; golden task storage is root-only.
    if list(OUTPUT.iterdir()):
        raise RuntimeError("Golden image has dirty output")
    input_dir = Path("/Users/agent/Desktop/input")
    input_dir.mkdir(mode=0o755)
    os.chown(input_dir, UID, -1)  # Native apps save atomically through the containing folder.
    opened = input_dir / asset.name
    if asset.is_dir():
        shutil.copytree(asset, opened)
    else:
        shutil.copy2(asset, opened)
    # The task copy is editable; the root-only initial asset remains immutable.
    for path in [opened, *(opened.rglob("*") if opened.is_dir() else [])]:
        os.chown(path, UID, -1)
    # Login and the driver may still be settling after SSH becomes available.
    # Cloning changes the virtual display identity and can restore HiDPI mode.
    # Pin native geometry during trusted setup, before any observation/action.
    geometry = json.loads(run("/bin/launchctl", "asuser", str(UID), str(ROOT / "hm-display"), "--set"))
    if geometry.get("current") != [1440, 900, 1440, 900]:
        raise RuntimeError("Could not establish native 1440x900 display")
    if task == "campaign":
        # Read-only preferences intentionally cannot persist GUI settings. GIMP's
        # logging flag keeps those warnings out of the work surface and exposes
        # no interpreter. Open the document while the cold capture service starts.
        as_agent("/usr/bin/open", "-b", INIT["application"], "--args", "--console-messages", str(opened))
    else:
        as_agent("/usr/bin/open", "-b", INIT["application"], str(opened))
    deadline = time.monotonic() + 90
    active_since = None
    while time.monotonic() < deadline:
        try:
            permissions = driver("check_permissions", {"prompt": False, "probe_direct_capture": False})
            if (permissions.get("source", {}).get("attribution") != "driver-daemon"
                    or permissions["source"].get("bundle_id") != "com.trycua.driver"
                    or not permissions.get("accessibility") or not permissions.get("screen_recording")):
                raise RuntimeError("CuaDriver own-identity grants unavailable; reprovision image")
            shot = driver("get_desktop_state", {}, timeout=60)
            if shot.get("screenshot_width") == 1440 and shot.get("screenshot_height") == 900 and shot.get("scale_factor") == 1:
                break
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"Waiting for cold driver capture: {type(error).__name__}", file=sys.stderr)
        time.sleep(.5)
    else:
        raise RuntimeError("Guest display/driver readiness deadline exceeded")
    DRIVER_PIDS = [int(pid) for pid in run("/usr/bin/pgrep", "-u", str(UID), "-x", "cua-driver").split()]
    # Permission-sensitive inspection lives in the persistent signed app service.
    # A fresh clone must already have every grant; reset never requests consent.
    bind_to_logged_in_gui()
    GUARD = Monitor(INIT["application"])
    deadline = time.monotonic() + 90
    bounds = None
    while time.monotonic() < deadline:
        state = GUARD.sample(max_age=10)
        if not state["healthy"]:
            raise RuntimeError("Native monitor permissions unavailable; reprovision image")
        if time.monotonic() - state["monotonic_time"] > 1:
            active_since = None
            time.sleep(.2)
            continue
        documents = [window for window in state["windows"]
            if window["pid"] == state["application_pid"] and opened.stem in window["title"]
            and window["bounds"].get("Width", 0) >= 400 and window["bounds"].get("Height", 0) >= 300]
        if state["foreground"] == INIT["application"] and len(documents) == 1:
            active_since = active_since or time.monotonic()
            bounds = documents[0]["bounds"]
            if time.monotonic() - active_since >= 3:
                break
        else:
            active_since = None
        time.sleep(.2)
    else:
        print(json.dumps(GUARD.sample()), file=sys.stderr)
        raise RuntimeError("Task document unavailable; complete image provisioning (reset cannot grant consent)")
    if task in {"receivables", "receivables-close"}:
        x, y, width, height = [bounds[key] for key in ["X", "Y", "Width", "Height"]]
        if x < 0 or y < 0 or x + width > 1440 or y + height > 900:
            if not (width <= 1440 and height <= 875 and 25 <= y + 8 < 875):
                raise RuntimeError("Task window needs provisioning positioning")
            start_x, start_y = round(max(40, min(1400, x + width / 2))), round(y + 8)
            target_x, target_y = round((1440 - width) / 2), round(min(30, 900 - height))
            driver("drag", {"scope": "desktop", "from_x": start_x, "from_y": start_y,
                "to_x": round(start_x + target_x - x), "to_y": round(start_y + target_y - y),
                "duration_ms": 500, "steps": 20})
            time.sleep(.5)
            moved = [w["bounds"] for w in GUARD.sample()["windows"]
                     if w["pid"] == state["application_pid"] and opened.stem in w["title"]][0]
            if not (0 <= moved["X"] <= 1440 - moved["Width"] and
                    0 <= moved["Y"] <= 900 - moved["Height"]):
                raise RuntimeError("Task window positioning failed")
    APP_PID = GUARD.sample()["application_pid"]
    GUARD.activate()
    require_guard()


if __name__ == "__main__":
    INIT = json.loads(sys.stdin.buffer.readline(8192))
    try:
        preflight()
        server = ThreadingHTTPServer(("127.0.0.1", 8599), Handler)
        threading.Thread(target=watchdog, name="guest-watchdog", daemon=True).start()
        print("READY", flush=True)
        server.serve_forever()
    finally:
        if GUARD and APP_PID is not None and DRIVER_PIDS and GUARD.poll() is None:
            freeze_recipients()
