"""Summarize a real episode without inventing actions or model reasoning."""
import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

from macos_agent_workbench.audit import verify_chain


def analyze(directory):
    result = json.loads((directory / "result.json").read_text())
    events = [json.loads(line) for line in (directory / "actions.jsonl").read_text().splitlines()]
    frames = [x for x in events if x["event"] == "frame"]
    actions = [x for x in events if x["event"] == "action_started"]
    completions = [x for x in events if x["event"] == "action_completed"]
    # Actions are serialized; a failed delivery terminates the episode. Pair
    # completions with their preceding action and exclude intentional waits.
    latencies = [done["latency_seconds"] for action, done in zip(actions, completions)
                 if action["action"]["kind"] != "wait"]
    repeated = sum(a["sha256"] == b["sha256"] for a, b in zip(frames, frames[1:]))
    saved = directory / "saved"
    resets = [x for x in events if x["event"] == "reset"]
    observations = [x for x in events if x["event"] == "observation"]
    reset_latency = ((observations[0]["monotonic_ns"] - resets[0]["monotonic_ns"]) / 1e9
                     if resets and observations else None)
    return {"episode_id": result["episode_id"], "result": result,
        "reset_seconds_to_first_observation": reset_latency,
        "metrics": json.loads((directory / "metrics.json").read_text()),
        "audit_chain_valid": verify_chain(directory / "actions.jsonl", (directory / "audit-root.txt").read_text().strip()),
        "action_kinds": dict(Counter(x["action"]["kind"] for x in actions)),
        "stale_action_rejections": sum(x["event"] == "stale_action" for x in events),
        "unfinished_input_calls": len(actions) - len(completions),
        "completed_input_calls": len(latencies),
        "native_event_counts": {
            "keyboard": max((x["guard_after"]["keyboard_events"] for x in completions), default=0),
            "mouse": max((x["guard_after"]["mouse_events"] for x in completions), default=0),
        },
        "median_input_seconds": statistics.median(latencies) if latencies else None,
        "max_input_seconds": max(latencies) if latencies else None,
        "identical_consecutive_frames": repeated,
        "max_recording_gap_seconds": max((b["elapsed"] - a["elapsed"] for a,b in zip(frames,frames[1:])), default=0),
        "saved_deliverables": sorted(x.name for x in saved.iterdir()) if saved.exists() else [],
        "saved_artifact_bytes": sum(x.stat().st_size for x in saved.rglob("*") if x.is_file()),
        "total_bytes": sum(x.stat().st_size for x in directory.rglob("*") if x.is_file()),
        "review_note": "Repeated frames can be waits, slow native updates, or loops. Inspect video and transcript before attributing a cause."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("episode", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.episode), indent=2))
