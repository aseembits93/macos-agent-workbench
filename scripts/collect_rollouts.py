"""Collect a serial rollout plan on a certified worker, preserving every outcome."""
import argparse
import asyncio
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from analyze_rollout import analyze
from macos_agent_workbench.lume import LumeBackend, WorkerConfig


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_sources():
    paths = {Path("pyproject.toml"), Path("uv.lock")}
    for folder in ["src", "guest", "verifier", "scripts", "provision", "tasks", "assets"]:
        paths.update(p for p in Path(folder).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store")
    return {str(path): digest(path) for path in sorted(paths)}


def verify_recording(directory):
    video = directory / "screen.mkv"
    # A reset can fail before the first frame. Preserve that failed attempt and
    # continue to the worker cleanup check instead of crashing in ffprobe.
    result = {"decode_passed": False, "path": str(video), "reason": "recording_missing"}
    if video.is_file():
        result.update(sha256=digest(video), reason="recording_invalid")
        try:
            decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "null", "-"],
                                     capture_output=True, text=True)
            probed = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                                     "-of", "json", str(video)], capture_output=True, text=True)
            result["stderr"] = decoded.stderr + probed.stderr
            if probed.returncode == 0:
                probe = json.loads(probed.stdout)
                stream = probe["streams"][0]
                result["duration_seconds"] = float(probe["format"]["duration"])
                result["decode_passed"] = (
                    decoded.returncode == 0 and not result["stderr"] and stream["codec_name"] == "ffv1"
                    and (stream["width"], stream["height"]) == (1440, 900))
                if result["decode_passed"]:
                    result.pop("reason")
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            result["verification_error"] = str(error)
    (directory / "recording-verification.json").write_text(json.dumps(result, indent=2))
    return result


async def worker_status(config):
    backend = LumeBackend(config)
    with (Path(config.storage) / ".macos_agent_workbench-worker.lock").open("a+") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        states = {p.name: (await backend._info(p.name))["status"] for p in Path(config.storage).iterdir()
                  if p.is_dir() and (p / "config.json").is_file()}
        fcntl.flock(lease, fcntl.LOCK_UN)
    return {"worker_lease_free": True, "all_vms_stopped": bool(states) and all(s == "stopped" for s in states.values()),
            "vm_states": states, "checked_utc": datetime.now(timezone.utc).isoformat()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True, help="New batch directory")
    parser.add_argument("--claude", default="claude")
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--plan", type=Path, help="JSON list of task, instance, client, model, effort")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text()) if args.plan else [
        {"task": task, "instance": instance, "client": "claude"} for task, instance in [
            ("receivables-close", "close-01"), ("receivables-close", "close-02"),
            ("receivables-close", "close-03"), ("campaign", "release-02")]]
    from macos_agent_workbench.tasks import get_task
    if not plan or len({(p["task"], p["instance"]) for p in plan}) != len(plan):
        raise ValueError("A rollout plan requires at least one distinct task/starting-state pair")
    for job in plan:
        get_task(job["task"], job["instance"])
        if set(job) - {"task", "instance", "client", "model", "effort"} or job["client"] not in {"claude", "codex"}:
            raise ValueError("Invalid rollout plan")
        if args.plan and (not job.get("model") or not job.get("effort")):
            raise ValueError("Custom plans require explicit models and efforts")
    args.artifacts.mkdir(parents=True, exist_ok=False)
    config = WorkerConfig.model_validate_json(args.config.read_text())
    sources = frozen_sources()
    certificate = digest(Path(config.certification))
    batch = {"started_utc": datetime.now(timezone.utc).isoformat(), "attempts": [], "status": "running",
             "kind": "genuine_restricted_agent_rollouts", "golden": config.golden, "verifier": config.verifier,
             "certificate_sha256": certificate, "host_source_sha256": sources,
             "intervention": "No host/guest GUI input, SSH mutation or source changes during agent interaction.",
             "limits": {"actions": 250, "seconds": 3600}, "plan": plan}
    (args.artifacts / "batch.json").write_text(json.dumps(batch, indent=2))
    for job in plan:
        task, instance, client = job["task"], job["instance"], job["client"]
        directory = args.artifacts / instance
        started = time.monotonic()
        command = [sys.executable, "-m", "macos_agent_workbench", "rollout",
            "--config", str(args.config.resolve()), "--task", task, "--instance", instance,
            "--artifacts", str(directory), "--client", client, "--claude", args.claude, "--codex", args.codex]
        for name in ["model", "effort"]:
            if job.get(name):
                command += ["--" + name, job[name]]
        # The rollout owns cleanup even if its collector/terminal disappears.
        run = subprocess.run(command, start_new_session=True)
        entry = {**job, "directory": str(directory),
                 "launcher_exit_code": run.returncode, "seconds": time.monotonic() - started}
        entry["sources_unchanged"] = frozen_sources() == sources
        entry["certificate_unchanged"] = digest(Path(config.certification)) == certificate
        admission = directory / "client-admission.json"
        if admission.exists():
            entry["client_admission"] = json.loads(admission.read_text())
        transcript = directory / f"{client}-{task}-{instance}.jsonl"
        if transcript.exists() and client == "claude":
            with transcript.open() as stream:
                for line in stream:
                    event = json.loads(line)
                    if event.get("type") == "system" and event.get("subtype") == "init":
                        entry["model"] = event.get("model")
                        entry["client_tools"] = event.get("tools")
                        break
        results = list(directory.glob("*/result.json"))
        healthy_attempt = False
        if len(results) == 1:
            result = json.loads(results[0].read_text())
            entry["result"] = result
            analysis = analyze(results[0].parent)
            (results[0].parent / "analysis.json").write_text(json.dumps(analysis, indent=2))
            entry["recording"] = verify_recording(results[0].parent)
            healthy_attempt = (run.returncode == 0 and result["actions"] > 0
                               and result["infrastructure_error"] is None
                               and analysis["audit_chain_valid"] and entry["recording"]["decode_passed"]
                               and entry["sources_unchanged"] and entry["certificate_unchanged"])
        entry["worker_status"] = asyncio.run(worker_status(config))
        healthy_attempt = healthy_attempt and entry["worker_status"]["all_vms_stopped"]
        batch["attempts"].append(entry)
        # Retain task/policy failures. Infrastructure failures need diagnosis;
        # never automatically replay ambiguous input into another episode.
        batch["status"] = "running" if healthy_attempt else "needs_infrastructure_review"
        if healthy_attempt and len(batch["attempts"]) == len(plan):
            batch["status"] = "complete"
            batch["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (args.artifacts / "batch.json").write_text(json.dumps(batch, indent=2))
        print(json.dumps({"instance": instance, "status": batch["status"]}), flush=True)
        if not healthy_attempt:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
