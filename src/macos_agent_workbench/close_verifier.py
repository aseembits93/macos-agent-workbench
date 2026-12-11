"""Trusted native close verification on disposable Numbers copies.

Requires the separately provisioned verifier image and signed driver identity.
No artifact is opened in the rollout guest and no pivot is constructed or repaired.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .graders.receivables_close import preserved
from .numbers_pivot_grading import REPORTS, semantic_definition
from .numbers_pivots import container_digest, inspect_pivots
from .receivables_close import probes

DRIVER = "/Applications/CuaDriver.app/Contents/MacOS/cua-driver"


class NativeRefreshUnavailable(RuntimeError):
    """Infrastructure failure, never an agent task error or a zero training reward."""


def sentinel_rows(kind):
    if kind == "aging":
        common = {"Included": 1, "Applied Cash": 0, "Credits": 0, "Days Past Due": 45}
        return [common | {"Invoice ID": "PROBE-AGE-IN", "Customer ID": "PROBE-CUSTOMER",
                          "Signed Balance": 432.10, "Positive Balance": 432.10,
                          "Credit Balance": 0, "Aging Bucket": "31–60"},
                common | {"Invoice ID": "PROBE-AGE-CENT", "Customer ID": "PROBE-SMALL",
                          "Signed Balance": .01, "Positive Balance": .01,
                          "Credit Balance": 0, "Aging Bucket": "31–60"},
                common | {"Invoice ID": "PROBE-AGE-OUT", "Customer ID": "PROBE-EXCLUDED",
                          "Signed Balance": -321.09, "Positive Balance": 0,
                          "Credit Balance": 321.09, "Aging Bucket": "Credit"}]
    return [
        {"Source Key": "P:PROBE-REVIEW", "Customer ID": "PROBE-CUSTOMER",
         "Reason": "CUSTOMER_MISMATCH", "Needs Review": 1, "Review Amount": 123.45,
         "Recognized Cash": 123.45, "Applied Cash": 0, "Unapplied Cash": 123.45,
         "Recognized Credit": 0},
        {"Source Key": "P:PROBE-EXCLUDED", "Customer ID": "PROBE-EXCLUDED",
         "Reason": "APPLIED", "Needs Review": 0, "Review Amount": 0,
         "Recognized Cash": 987.65, "Applied Cash": 987.65, "Unapplied Cash": 0,
         "Recognized Credit": 0},
    ]


def driver_call(tool, arguments, timeout=25):
    try:
        process = subprocess.run([DRIVER, "call", tool, json.dumps({
            "session": "macos_agent_workbench-native-verifier", **arguments})],
            check=True, capture_output=True, text=True, timeout=timeout)
        result = json.loads(process.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        detail = getattr(error, "stderr", None) or str(error)
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        raise NativeRefreshUnavailable(f"Driver control failed: {tool}: {detail[-2000:]}") from error
    if not isinstance(result, dict) or result.get("isError") or result.get("error") or result.get("status") == "refused":
        raise NativeRefreshUnavailable(f"Driver refused {tool}: {result}")
    return result


def start_driver(root):
    manifest = root / "pivot-driver-capabilities.yaml"
    if not (root / "VERIFIER_IMAGE").is_file() or Path("/Library/AgentWorkbench/ROLLOUT_IMAGE").exists() or not manifest.is_file():
        raise NativeRefreshUnavailable("Pivot inspection requires the provisioned verifier image")
    def control(argv, *, check=True):
        try:
            return subprocess.run(argv, check=check, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as error:
            detail = getattr(error, "stderr", None) or str(error)
            raise NativeRefreshUnavailable(f"Verifier driver startup failed: {str(detail)[-2000:]}") from error

    # A cold Aqua session can launch this job after SSH is ready. Disable and
    # unload it before replacing the daemon, so a late rollout manifest cannot
    # win the socket. This function is restricted to the separate verifier.
    login_job = f"gui/{os.getuid()}/ai.macosagentworkbench.driver-login"
    control(["/bin/launchctl", "disable", login_job])
    control(["/bin/launchctl", "bootout", login_job], check=False)
    stopped = control([DRIVER, "stop"], check=False)
    if stopped.returncode and "daemon is not running" not in stopped.stderr:
        raise NativeRefreshUnavailable(f"Cannot stop verifier driver: {stopped.stderr[-2000:]}")
    # Match the pinned driver's own launcher: -n prevents LaunchServices from
    # reusing an exiting instance and silently discarding its new arguments.
    # The signed application remains responsible for capture/AX attribution.
    control(["/usr/bin/open", "-n", "-g", "-a", "/Applications/CuaDriver.app", "--args", "serve",
                    "--permission-mode", "bounded", "--capability-manifest", str(manifest),
                   "--approve-capability-manifest", "--no-overlay"])
    deadline = time.monotonic() + 30
    while True:
        try:
            result = driver_call("check_permissions", {"prompt": False, "probe_direct_capture": False})
            if (result.get("accessibility") and result.get("screen_recording")
                    and result.get("source", {}).get("attribution") == "driver-daemon"
                    and result.get("source", {}).get("bundle_id") == "com.trycua.driver"):
                return result
        except NativeRefreshUnavailable:
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise NativeRefreshUnavailable("Verifier grants absent; reprovision instead of prompting")
        time.sleep(.2)


class NativeSession:
    def __init__(self, script: Path, directory: Path):
        self.script, self.directory = script, directory
        self.calls = []

    def run(self, operation, config, timeout=180):
        index = len(self.calls)
        path = self.directory / f"native-{index:03}-{operation}.json"
        path.write_text(json.dumps(config, indent=2))
        start = time.monotonic()
        try:
            process = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(self.script),
                                      operation, str(path)], check=False, capture_output=True,
                                     text=True, timeout=timeout)
            (path.with_suffix(".log")).write_text(process.stdout + process.stderr)
            process.check_returncode()
        except subprocess.TimeoutExpired as error:
            (path.with_suffix(".log")).write_text(str(error))
            raise
        finally:
            self.calls.append({"operation": operation, "seconds": time.monotonic() - start})
            (self.directory / "native-calls.json").write_text(json.dumps(self.calls, indent=2))

    def snapshot(self, path, label, *, save=False, only_sheets=None):
        destination = self.directory / f"{label}-cells.json"
        config = {"path": str(path), "destination": str(destination)}
        if only_sheets:
            config["only_sheets"] = only_sheets
        self.run("save-extract" if save else "extract", config)
        return json.loads(destination.read_text())

    def refresh(self, path, before):
        reports = [r for r in before["tables"] if r.get("native_pivot_flag")]
        if len(reports) > 8:
            raise ValueError("Too many pivot objects")
        results = []
        for record in reports:
            if record.get("pivot_owner_raw", {}).get("is_empty_pivot") or not record.get("source_resolved"):
                results.append({"table_uuid": record["table_uuid"], "status": "incomplete_artifact"})
                continue
            self.run("select-pivot", {"path": str(path), "sheet": record["sheet"], "table": record["name"]})
            window = self.ready_window(path)
            response = driver_call("invoke_menu", {"pid": window["pid"], "window_id": window["window_id"],
                                                   "path": ["Organize", "Refresh Pivot Table"]})
            results.append({"table_uuid": record["table_uuid"], "status": "refresh_dispatched",
                            "response": response})
        return results

    def ready_window(self, path):
        """Wait for the selected document before the driver's strict key-window check.

        Opening/selecting through Apple Events can return before WindowServer
        settles on a cold boot. No refresh action is retried or dispatched here.
        All window inspection stays in the signed driver service.
        """
        deadline = time.monotonic() + 20
        stable_since, identity, samples = None, None, []
        log = self.directory / f"window-readiness-{len(self.calls):03}.json"
        try:
            while time.monotonic() < deadline:
                windows = driver_call("list_windows", {}, timeout=10).get("windows", [])
                visible = [w for w in windows if w.get("is_on_screen") and w.get("on_current_space")]
                matches = [w for w in visible if w.get("app_name") == "Numbers"
                           and w.get("title") in {path.name, path.stem}]
                target = matches[0] if len(matches) == 1 else None
                # Numbers' nonmodal teaching popovers can sit above its actual
                # key document. Z-order is not a key-window test. The driver
                # checks exact key/frontmost identity immediately before refresh.
                ready = (target is not None and target.get("bounds", {}).get("width", 0) >= 400
                         and target.get("bounds", {}).get("height", 0) >= 300)
                current = (target["pid"], target["window_id"]) if ready else None
                now = time.monotonic()
                if not ready or current != identity:
                    stable_since = now if ready else None
                identity = current
                samples.append({"monotonic_time": now, "ready": ready, "windows": visible})
                if stable_since is not None and now - stable_since >= 3:
                    return target
                time.sleep(.2)
            raise NativeRefreshUnavailable("Verification document did not become stably visible")
        finally:
            log.write_text(json.dumps(samples, indent=2))


def verification_diagnostics(directory):
    """Bounded read-only evidence after an infrastructure failure, never a repair."""
    result = {}
    try:
        calls = directory / "native-calls.json"
        if calls.exists():
            result["native_calls"] = json.loads(calls.read_text())
        logs = sorted(directory.glob("native-*.log"))[-3:]
        result["native_logs"] = {p.name: p.read_text()[-4000:] for p in logs}
    except (OSError, ValueError) as error:
        result["native_logs_error"] = str(error)
    for tool in ("list_windows", "get_desktop_state"):
        try:
            data = driver_call(tool, {}, timeout=5)
            result[tool] = data if len(json.dumps(data)) <= 4 * 1024 * 1024 else {"error": "diagnostic_size_limit"}
        except NativeRefreshUnavailable as error:
            result[tool] = {"error": str(error)}
    return result


def verify_close(path: Path, source: dict, root: Path, directory: Path) -> dict:
    if not path.exists():
        return {"error": "missing_workbook"}
    directory.mkdir(parents=True, exist_ok=True)
    saved_hash = container_digest(path)
    started = time.monotonic()
    structure = inspect_pivots(path)
    (directory / "submitted-structure.json").write_text(json.dumps(structure, indent=2, default=str))
    permissions = start_driver(root)
    session = NativeSession(root / "receivables_close.js", directory)
    baseline_path = directory / "baseline.numbers"
    copy_workbook(path, baseline_path)
    baseline = session.snapshot(baseline_path, "baseline")
    evidence = {"baseline": baseline, "baseline_structure": structure, "driver_permissions": permissions,
                "probes": {}, "probe_structures": {}, "refresh_evidence": {}, "sentinels": {}}
    if not preserved(source, baseline):
        # A missing/edited import invalidates the artifact; it is not a failed
        # refresh service. Retain baseline evidence without attempting repairs.
        evidence["preservation_failed"] = True
        return evidence
    for name, modified in probes(source):
        copy = directory / f"{name}.numbers"
        copy_workbook(path, copy)
        session.run("mutate", {"path": str(copy), "source": modified, "reorder": name == "source_order"})
        # Mutation edits source cells only. Structure is read before and after
        # refresh, independently of evaluated values and the expected answers.
        before = inspect_pivots(copy)
        actions = session.refresh(copy, before)
        evidence["probes"][name] = session.snapshot(copy, name, save=True)
        after = inspect_pivots(copy)
        evidence["probe_structures"][name] = after
        before_pivots = {r["table_uuid"]: semantic_definition(r) for r in before["tables"] if r.get("native_pivot_flag")}
        after_pivots = {r["table_uuid"]: semantic_definition(r) for r in after["tables"] if r.get("native_pivot_flag")}
        if before_pivots != after_pivots:
            raise NativeRefreshUnavailable("Native refresh changed pivot configuration")
        evidence["refresh_evidence"][name] = actions
    for kind, report in REPORTS.items():
        if not any(t.get("name") == report["source"] and not t.get("native_pivot_flag")
                   for t in structure["tables"]):
            evidence["sentinels"][kind] = {"error": "missing_output_source_table"}
            continue
        copy = directory / f"sentinel-{kind}.numbers"
        copy_workbook(path, copy)
        appended = sentinel_rows(kind)
        session.run("sentinel", {"path": str(copy), "table": report["source"], "rows": appended})
        before = inspect_pivots(copy)
        actions = session.refresh(copy, before)
        cells = session.snapshot(copy, f"sentinel-{kind}", save=True,
                                 only_sheets=[x["sheet"] for x in REPORTS.values()])
        after = inspect_pivots(copy)
        before_pivots = {r["table_uuid"]: semantic_definition(r) for r in before["tables"] if r.get("native_pivot_flag")}
        after_pivots = {r["table_uuid"]: semantic_definition(r) for r in after["tables"] if r.get("native_pivot_flag")}
        if before_pivots != after_pivots:
            raise NativeRefreshUnavailable("Sentinel refresh changed pivot configuration")
        evidence["sentinels"][kind] = {"rows": appended, "snapshot": cells, "structure": after,
                                        "refresh": actions}
    if container_digest(path) != saved_hash:
        raise NativeRefreshUnavailable("Submitted artifact changed during verification")
    evidence["metrics"] = {"seconds": time.monotonic() - started, "native_calls": session.calls,
                           "submitted_sha256": saved_hash}
    (directory / "close-evidence.json").write_text(json.dumps(evidence, indent=2, default=str))
    return evidence


def copy_workbook(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination)
    else:
        shutil.copy2(source, destination)
