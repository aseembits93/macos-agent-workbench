import importlib.util
import json
import plistlib
from types import SimpleNamespace
from pathlib import Path

import pytest


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "guest"))
    spec = importlib.util.spec_from_file_location(
        "guest_bridge_test", Path(__file__).parents[1] / "guest/bridge.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(module, "require_guard", lambda: None)
    return module


def test_waits_for_evidence_without_repeating_input(bridge, monkeypatch):
    bridge.STATUS.write_text(json.dumps({"monotonic_time": 1}))
    sampled = []

    def sample(_):
        sampled.append(True)
        bridge.STATUS.write_text(json.dumps({"monotonic_time": 3}))

    monkeypatch.setattr(bridge.time, "sleep", sample)
    monkeypatch.setattr(bridge, "driver", lambda *_: pytest.fail("Input must not be retried"))
    bridge.wait_for_guard_sample(2)
    assert sampled == [True]


def test_missing_post_input_sample_fails_closed(bridge, monkeypatch):
    bridge.STATUS.write_text(json.dumps({"monotonic_time": 1}))
    ticks = iter([0, .1, 2])
    monkeypatch.setattr(bridge.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="No fresh native event monitor"):
        bridge.wait_for_guard_sample(2)


def test_reset_has_no_permission_prompt_or_ocr_path():
    source = (Path(__file__).parents[1] / "guest/bridge.py").read_text()
    for prohibited in ["complete_capture_consent", "consent_button", "screencapture", "osascript", "hm-read-screen"]:
        assert prohibited not in source


@pytest.mark.parametrize("flags,version,accepted", [
    (294125584, 1, True),  # Native Tips Allow notifications OFF.
    (327680016, 1, False),  # Native toggle ON; same unrelated flags.
    (294125584, 2, False),  # An unknown preferences schema is not admitted.
    (None, 1, False),
    (False, 1, False),
])
def test_notification_preflight_rejects_unsuppressed_tips(bridge, tmp_path, monkeypatch,
                                                        flags, version, accepted):
    path = tmp_path / "notifications.plist"
    apps = [] if flags is None else [{"bundle-id": "com.apple.tips", "flags": flags}]
    path.write_bytes(plistlib.dumps({"version": version, "apps": apps}))
    monkeypatch.setattr(bridge, "NOTIFICATION_PREFS", path)
    bridge.UID = 502
    monkeypatch.setattr(bridge, "run", lambda *args: pytest.fail("Readiness cannot run a mutation"))
    before = path.read_bytes()
    if accepted:
        assert bridge.require_quiet_desktop()["tips_notifications_enabled"] is False
    else:
        with pytest.raises(RuntimeError, match="notification suppression.*reprovision"):
            bridge.require_quiet_desktop()
    assert path.read_bytes() == before  # Readiness checks cannot change preferences.


def test_missing_notification_preferences_fail_closed(bridge, tmp_path, monkeypatch):
    monkeypatch.setattr(bridge, "NOTIFICATION_PREFS", tmp_path / "missing.plist")
    with pytest.raises(RuntimeError, match="notification suppression.*reprovision"):
        bridge.require_quiet_desktop()


@pytest.mark.parametrize("active,healthy", [(False, True), (False, False), (True, False), (True, True)])
def test_unpromoted_monitor_cannot_admit_interaction(bridge, active, healthy):
    bridge.STATUS.write_text(json.dumps({"active": active, "healthy": healthy,
        "monotonic_time": bridge.time.monotonic(), "pid": 100, "policy_violation": None}))
    bridge.GUARD = SimpleNamespace(poll=lambda: None, sample=lambda: json.loads(bridge.STATUS.read_text()))
    result = bridge.status()
    assert result["healthy"] == (active and healthy)
    assert result["attested"] == active
    assert "active" not in result


def test_private_exporter_identity_keeps_host_guard_contract(bridge):
    from macos_agent_workbench.backend import GuardStatus

    raw = dict(active=True, healthy=True, monotonic_time=bridge.time.monotonic(), pid=100,
               policy_violation=None, infrastructure_error=None, foreground="org.gimp.gimp",
               sequence=10, keyboard_events=20, mouse_events=3, foreground_pid=123,
               foreground_executable="/private/exporter", foreground_is_task_exporter=True,
               activation_history=[{"notified": "private"}], sample_interval_seconds=.1,
               sample_duration_seconds=.01, unix_time=0, focus_transitions=[],
               completed_focus_transitions=0, input_ready=True, sample_phases={"foreground": .001},
               previous_status_publication_seconds=.002, max_status_publication_seconds=.003,
               window_inspection_pending=False, window_inspection_age_seconds=0,
               max_window_inspection_seconds=.1, completed_window_inspections=10,
               window_pauses=[{"private_pid": 123}], driver_pause_reasons=[], sealed=False)
    bridge.GUARD = SimpleNamespace(poll=lambda: None, sample=lambda: dict(raw))
    status = GuardStatus(**bridge.status())
    assert status.healthy and status.attested and status.foreground == "org.gimp.gimp"


def test_seal_accepts_protected_service_refusal_only_when_recipients_stop(bridge, monkeypatch):
    bridge.UID, bridge.APP_PID, bridge.DRIVER_PIDS = 502, 10, [20, 21]

    def stopped(command, **kwargs):
        return SimpleNamespace(returncode=1, stdout="") if command[0].endswith("pkill") else SimpleNamespace(returncode=0, stdout="T")

    monkeypatch.setattr(bridge.subprocess, "run", stopped)
    bridge.freeze_recipients()
    monkeypatch.setattr(bridge.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="R"))
    with pytest.raises(RuntimeError, match="recipient did not stop"):
        bridge.freeze_recipients()


def test_monitor_restart_is_never_silently_admitted(monkeypatch):
    import monitor_client
    monitor = object.__new__(monitor_client.Monitor)
    monitor.service_id, monitor.pid = "old", 11
    monkeypatch.setattr(monitor, "read", lambda **kwargs: {"service_id": "new", "pid": 12})
    assert monitor.poll() == 1
    with pytest.raises(RuntimeError, match="restarted"):
        monitor.sample()


def test_missing_monitor_consent_fails_without_prompt(monkeypatch):
    import monitor_client
    monkeypatch.setattr(monitor_client.os, "geteuid", lambda: 0)
    monkeypatch.setattr(monitor_client.Monitor, "read", staticmethod(lambda **kwargs: {"healthy": False, "active": False}))
    with pytest.raises(RuntimeError, match="provision"):
        monitor_client.Monitor("com.apple.Numbers")


def test_setup_cannot_restart_an_enforcing_monitor(monkeypatch):
    import monitor_client
    monkeypatch.setattr(monitor_client.os, "geteuid", lambda: 0)
    monkeypatch.setattr(monitor_client.Monitor, "read", staticmethod(lambda **kwargs: {"active": True}))
    monkeypatch.setattr(monitor_client.subprocess, "run", lambda *a, **k: pytest.fail("Restart prohibited"))
    with pytest.raises(RuntimeError, match="enforcing"):
        monitor_client.bind_to_logged_in_gui()


@pytest.mark.parametrize("granted", [True, False])
def test_gui_binding_waits_for_event_thread_but_rejects_missing_grants(monkeypatch, granted):
    import monitor_client
    states = iter([
        {"service_id": "old", "active": False},
        {"service_id": "new", "healthy": False, "screen_access": True, "input_access": granted},
        {"service_id": "new", "healthy": True, "screen_access": True, "input_access": True},
    ])
    monkeypatch.setattr(monitor_client.os, "geteuid", lambda: 0)
    monkeypatch.setattr(monitor_client.Monitor, "read", staticmethod(lambda **kwargs: next(states)))
    monkeypatch.setattr(monitor_client.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(monitor_client.time, "sleep", lambda _: None)
    if granted:
        monitor_client.bind_to_logged_in_gui()
    else:
        with pytest.raises(RuntimeError, match="grants unavailable"):
            monitor_client.bind_to_logged_in_gui()


def test_setup_wait_does_not_relax_active_monitor_freshness(tmp_path, monkeypatch):
    import monitor_client
    path = tmp_path / "status.json"
    path.write_text(json.dumps({"uid": 0, "monotonic_time": 95}))
    monkeypatch.setattr(monitor_client, "STATUS", path)
    monkeypatch.setattr(monitor_client.time, "monotonic", lambda: 100)
    assert monitor_client.Monitor.read(max_age=10)["uid"] == 0
    with pytest.raises(RuntimeError, match="not live"):
        monitor_client.Monitor.read()


@pytest.mark.parametrize("wall_time", [-100000, 100000])
def test_wall_clock_adjustments_do_not_change_monitor_liveness(tmp_path, monkeypatch, wall_time):
    import monitor_client
    path = tmp_path / "status.json"
    path.write_text(json.dumps({"uid": 0, "monotonic_time": 99.9, "unix_time": 50}))
    monkeypatch.setattr(monitor_client, "STATUS", path)
    monkeypatch.setattr(monitor_client.time, "monotonic", lambda: 100)
    monkeypatch.setattr(monitor_client.time, "time", lambda: wall_time)
    assert monitor_client.Monitor.read()["uid"] == 0
    path.write_text(json.dumps({"uid": 0, "monotonic_time": 98, "unix_time": wall_time + 1000}))
    with pytest.raises(RuntimeError, match="sample age 2.000s"):
        monitor_client.Monitor.read()


def test_future_monitor_timestamp_is_not_admitted(tmp_path, monkeypatch):
    import monitor_client
    path = tmp_path / "status.json"
    path.write_text(json.dumps({"uid": 0, "monotonic_time": 101}))
    monkeypatch.setattr(monitor_client, "STATUS", path)
    monkeypatch.setattr(monitor_client.time, "monotonic", lambda: 100)
    with pytest.raises(RuntimeError, match="not live"):
        monitor_client.Monitor.read()


def test_watchdog_does_not_fence_again_after_explicit_shutdown(bridge, monkeypatch):
    bridge.SEALED = False
    monkeypatch.setattr(bridge.time, "sleep", lambda _: setattr(bridge, "SEALED", True))
    monkeypatch.setattr(bridge, "require_guard", lambda: pytest.fail("Watchdog has stopped"))
    monkeypatch.setattr(bridge.subprocess, "run", lambda *a, **k: pytest.fail("Do not refence during cleanup"))
    bridge.watchdog()


def test_watchdog_failure_remains_visible_after_native_monitor_recovers(bridge, monkeypatch):
    bridge.SEALED = False
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    def stale():
        raise RuntimeError("Native monitor is not live (sample age 1.021s)")
    monkeypatch.setattr(bridge, "require_guard", stale)
    stops = []
    monkeypatch.setattr(bridge.subprocess, "run", lambda *a, **k: stops.append(a))
    bridge.watchdog()
    bridge.GUARD = SimpleNamespace(sample=lambda: dict(active=True, healthy=True,
        policy_violation=None, infrastructure_error=None, pid=100, input_ready=True))
    status = bridge.status()
    assert bridge.SEALED and len(stops) == 1
    assert not status["healthy"] and not status["input_ready"]
    assert status["infrastructure_error"] == "Native monitor is not live (sample age 1.021s)"


@pytest.mark.parametrize("acknowledged", [True, False])
def test_sealing_prevents_monitor_resume_and_fences_even_without_ack(bridge, monkeypatch, acknowledged):
    bridge.UID, bridge.APP_PID, bridge.DRIVER_PIDS = 502, 10, [20]
    events = []

    def seal():
        events.append("seal")
        if not acknowledged:
            raise RuntimeError("No acknowledgement")

    def run(command, **kwargs):
        events.append("fence" if command[0].endswith("pkill") else "verify")
        return SimpleNamespace(returncode=0, stdout="T")

    bridge.GUARD = SimpleNamespace(seal=seal, kill=lambda: events.append("kill_monitor"))
    monkeypatch.setattr(bridge.subprocess, "run", run)
    if acknowledged:
        bridge.freeze_recipients()
        assert events == ["seal", "fence", "verify", "verify"]
    else:
        with pytest.raises(RuntimeError, match="permanent sealing"):
            bridge.freeze_recipients()
        assert events == ["seal", "kill_monitor", "fence", "verify", "verify"]
