"""Trusted Numbers input/capture soak on fresh clones; never an agent attempt."""
import argparse
import asyncio
import json
import shlex
import time
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.audit import verify_chain
from macos_agent_workbench.lume import LumeBackend, WorkerConfig


TRACE = '''import json,time
from pathlib import Path
path=Path('/var/run/macos_agent_workbench-monitor/status.json')
previous=None
while True:
    value=json.loads(path.read_text())
    if value['sequence'] != previous:
        value['observed_monotonic']=time.monotonic()
        print(json.dumps(value),flush=True)
        previous=value['sequence']
    time.sleep(.02)
'''


async def exercise(config, directory, seconds):
    directory.mkdir(parents=True)
    backend = LumeBackend(config)
    trace = None
    report = {"kind": "trusted_numbers_input_capture_soak_not_agent_attempt", "status": "running"}
    try:
        async with Environment(backend, directory, max_actions=250) as env:
            observation = await env.reset("receivables", "ar-03")
            report["episode_id"] = env._episode_id
            trace = await asyncio.create_subprocess_exec(
                *backend._ssh_args(backend._ip),
                shlex.join(["sudo", config.guest_python, "-c", TRACE]),
                stdout=(directory / "monitor.jsonl").open("wb"),
                stderr=(directory / "trace.log").open("wb"))
            # Enter the same cutoff-aware formula used before the original
            # freshness failure, then repeatedly redraw the workbook sheets.
            formula = '=SUMIFS(Payments::$D$2:$D$15,Payments::$B$2:$B$15,A2,Payments::$C$2:$C$15,"<="&Instructions::$B$2)'
            actions = [
                dict(kind="click", x=260, y=105),
                dict(kind="click", x=900, y=265),
                dict(kind="type", text=formula),
                dict(kind="key", keys=["return"]),
                dict(kind="click", x=400, y=105),
                dict(kind="click", x=547, y=105),
            ]
            started = time.monotonic()
            cycles = 0
            while time.monotonic() - started < seconds:
                for action in actions:
                    observation = await env.step(action | {"observation_id": observation.observation_id})
                    assert observation.action_status != "terminated"
                cycles += 1
                print(json.dumps({"clone": directory.name, "cycles": cycles,
                                  "seconds": round(time.monotonic() - started, 1)}), flush=True)
            guard = await backend.guard()
            assert guard.healthy and guard.attested and guard.policy_violation is None
            assert guard.keyboard_events > 0 and guard.mouse_events > 0
            report.update(status="passed", seconds=time.monotonic() - started, cycles=cycles,
                          actions=env._actions, guard=guard.__dict__, frames=len(env._recording_index))
            await env._stop_monitor()
            await backend.seal()
            report["audit_chain_valid"] = verify_chain(env._log.path, env._log.head)
            assert report["audit_chain_valid"]
            (env._log.directory / "audit-root.txt").write_text(env._log.head + "\n")
            (env._log.directory / "recording.json").write_text(json.dumps(env._recording_index, indent=2))
    except BaseException as error:
        report.update(status="failed", error=f"{type(error).__name__}: {error}")
        if "env" in locals() and env._error:
            report["first_infrastructure_error"] = env._error
        raise
    finally:
        if trace and trace.returncode is None:
            trace.terminate()
            await trace.wait()
        path = directory / "monitor.jsonl"
        if path.exists():
            samples = [json.loads(line) for line in path.read_text().splitlines()]
            report["monitor_samples"] = len(samples)
            for field in ["sample_interval_seconds", "sample_duration_seconds"]:
                report["max_" + field] = max((s[field] for s in samples), default=None)
            report["max_observed_sample_age_seconds"] = max(
                (s["observed_monotonic"] - s["monotonic_time"] for s in samples), default=None)
            if samples and "max_status_publication_seconds" in samples[-1]:
                report["max_status_publication_seconds"] = max(s["max_status_publication_seconds"] for s in samples)
            if samples and "max_window_inspection_seconds" in samples[-1]:
                report["max_window_inspection_seconds"] = max(s["max_window_inspection_seconds"] for s in samples)
                pauses = {p["started"]: p for s in samples for p in s["window_pauses"]}
                report["window_input_pauses"] = len(pauses)
                report["window_pauses_confirmed_stopped"] = all(p["drivers_stopped"] for p in pauses.values())
                report["completed_window_input_pauses"] = sum(
                    "inspection_finished_after_seconds" in p for p in pauses.values())
        (directory / "stress.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


async def main(args):
    config = WorkerConfig.model_validate_json(args.config.read_text())
    args.artifacts.mkdir(parents=True, exist_ok=False)
    reports = []
    for index in range(args.clones):
        reports.append(await exercise(config, args.artifacts / f"clone-{index + 1}", args.seconds))
    (args.artifacts / "summary.json").write_text(json.dumps({
        "kind": "trusted_native_soak_not_agent_attempt", "status": "passed",
        "golden": config.golden, "clones": reports}, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--clones", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--seconds", type=int, choices=range(60, 601), default=180)
    asyncio.run(main(parser.parse_args()))
