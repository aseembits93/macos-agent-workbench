"""Root-only control client; never calls macOS capture, window, or input APIs."""
import json
import fcntl
import os
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

DIRECTORY = Path("/var/run/macos_agent_workbench-monitor")
STATUS = DIRECTORY / "status.json"


def bind_to_logged_in_gui():
    """Restart through launchd after capture proves the Aqua session is ready.

    A service started during boot can retain an empty WindowServer connection.
    This is control only; the signed app still owns every permission-sensitive API.
    An enforcing service cannot be restarted through this setup path.
    """
    if os.geteuid() != 0:
        raise RuntimeError("Monitor setup requires root")
    previous = Monitor.read(max_age=10)
    if previous["active"]:
        raise RuntimeError("Cannot rebind an enforcing monitor")
    subprocess.run(["/bin/launchctl", "kickstart", "-k", "system/ai.macosagentworkbench.monitor"],
                   check=True, timeout=10)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            value = Monitor.read(max_age=10)
        except (OSError, ValueError, RuntimeError):
            time.sleep(.05)
            continue
        if value["service_id"] != previous["service_id"]:
            if not value.get("screen_access") or not value.get("input_access"):
                raise RuntimeError("Monitor grants unavailable; reprovision image")
            if value.get("infrastructure_error"):
                raise RuntimeError("Monitor initialization failed: " + value["infrastructure_error"])
            if value["healthy"]:
                return
            # The event tap now initializes on its own run loop. Grants may
            # already be valid before that loop publishes its first ready state.
        time.sleep(.05)
    raise RuntimeError("Monitor did not bind to the logged-in GUI session")


class Monitor:
    def __init__(self, application):
        if os.geteuid() != 0:
            raise RuntimeError("Monitor control requires root")
        value = self.read(max_age=10)
        if not value["healthy"] or value["active"]:
            raise RuntimeError("Monitor unavailable; provision its Screen Recording and Input Monitoring grants")
        self.service_id, self.pid = value["service_id"], value["pid"]
        self.generation = uuid.uuid4().hex
        self.application = application
        self.command("setup")
        self.wait(lambda state: state["generation"] == self.generation)

    @staticmethod
    def read(max_age=1):
        started = time.monotonic()
        value = json.loads(STATUS.read_text())
        # Same boot-relative mach_absolute_time clock as the signed service.
        # Guest clock synchronization must not make a live monitor look stale
        # (or let a future-dated stale sample remain valid).
        checked = time.monotonic()
        age = checked - value["monotonic_time"]
        if value["uid"] != 0 or not 0 <= age <= max_age:
            raise RuntimeError(f"Native monitor is not live (sample age {age:.3f}s; read latency {checked - started:.3f}s)")
        return value

    def sample(self, max_age=1):
        value = self.read(max_age=max_age)
        if value["service_id"] != self.service_id or value["pid"] != self.pid:
            raise RuntimeError("Native monitor restarted during episode")
        return value

    def command(self, command):
        value = {"command": command, "application": self.application,
                 "service_id": self.service_id, "generation": self.generation}
        # A seal write and the native monitor's final SIGCONT are ordered by
        # this lock. Once the write returns, no older resume decision can run.
        with (DIRECTORY / "control.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            fd, path = tempfile.mkstemp(dir=DIRECTORY)
            try:
                with os.fdopen(fd, "w") as stream:
                    json.dump(value, stream)
                os.replace(path, DIRECTORY / "control.json")
            finally:
                Path(path).unlink(missing_ok=True)

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            value = self.sample(max_age=10)
            if condition(value):
                return value
            time.sleep(.05)
        raise RuntimeError("Native monitor control deadline exceeded")

    def activate(self):
        self.command("activate")
        return self.wait(lambda state: state["active"])

    def seal(self):
        self.command("seal")
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            value = self.sample()
            if value.get("sealed"):
                return
            time.sleep(.01)
        raise RuntimeError("Native monitor seal acknowledgement deadline exceeded")

    def poll(self):
        try:
            self.sample()
            return None
        except (OSError, ValueError, RuntimeError):
            return 1

    def kill(self):
        os.kill(self.pid, signal.SIGKILL)
