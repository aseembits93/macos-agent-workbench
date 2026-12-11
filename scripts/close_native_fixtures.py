"""Run trusted native fixture calibration inside a disposable verifier VM.

Inputs are reference .numbers files, never agent trajectories. Keep every case,
including incomplete cases, and score components before selecting reward weights.
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from macos_agent_workbench.close_verifier import NativeSession, start_driver, verify_close
from macos_agent_workbench.graders.receivables_close import financial_components
from macos_agent_workbench.numbers_pivot_grading import pivot_components
from macos_agent_workbench.numbers_pivots import inspect_pivots
from macos_agent_workbench.receivables_close import instance

CASES = [
    ("gold01", "close-01", None), ("gold02", "close-02", None), ("gold03", "close-03", None),
    ("alternative_formulas", "close-01", "alternative_formulas"),
    ("constants", "close-01", "constants"), ("constant_formulas", "close-01", "constant_formulas"),
    ("zero_outputs", "close-01", "zero_outputs"), ("duplicate_imports", "close-01", "duplicate_imports"),
    ("cutoff_exclusive", "close-01", "cutoff_exclusive"), ("credits_as_cash", "close-01", "credits_as_cash"),
    ("aging_boundaries", "close-01", "aging_boundaries"), ("source_tamper", "close-01", "source_tamper"),
    ("missing_report", "close-01", "missing_report"), ("ordinary_lookalikes", "close-01", "ordinary_lookalikes"),
    ("stale_saved", "close-01", "stale_saved"),
    ("start01", "close-01", "untouched"), ("start02", "close-02", "untouched"),
    ("start03", "close-03", "untouched"),
]


def run_case(name, ident, kind, references, root, destination):
    folder = destination / name
    folder.mkdir(exist_ok=False)
    artifact = folder / "fixture.numbers"
    filename = f"{ident}-start.numbers" if kind == "untouched" else f"{ident}.numbers"
    shutil.copy2(references / filename, artifact)
    prep = folder / "preparation"
    prep.mkdir()
    session = NativeSession(root / "receivables_close.js", prep)
    start_driver(root)
    if kind == "stale_saved":
        session.run("make-fixture", {"path": str(artifact), "kind": "edits", "edits": [
            {"table": "Invoice Close", "cell": "G2", "value": "=MAX(F2,0)+100"}]})
    elif kind and kind != "untouched":
        session.run("make-fixture", {"path": str(artifact), "kind": kind})
    session.refresh(artifact, inspect_pivots(artifact))
    session.snapshot(artifact, "prepared", save=True)
    if kind == "stale_saved":
        session.run("make-fixture", {"path": str(artifact), "kind": "edits", "edits": [
            {"table": "Invoice Close", "cell": "G2", "value": "=MAX(F2,0)"}]})
    source = instance(ident)
    evidence = verify_close(artifact, source, root, folder / "verification")
    if evidence.get("preservation_failed"):
        return {"source_preserved": False, "native_calls_preparation": session.calls}
    financial = financial_components(source, evidence)
    pivots = pivot_components(source, evidence)
    if kind in (None, "alternative_formulas"):
        assert all(v == 1 for v in financial["scores"].values()), financial
        assert all(r[k] == 1 for r in pivots.values()
                   for k in ("definition_score", "saved_score", "refresh_score")), pivots
    return {"source_preserved": True, "financial": financial, "pivots": pivots,
            "metrics": evidence["metrics"], "native_calls_preparation": session.calls}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--references", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("/Library/AgentWorkbenchVerifier"))
    parser.add_argument("--cases", nargs="+")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    summary = {"kind": "trusted_native_fixtures_not_agent_attempts", "cases": {}}
    for name, ident, kind in CASES:
        if args.cases and name not in args.cases:
            continue
        started = time.monotonic()
        try:
            result = run_case(name, ident, kind, args.references, args.root, args.output)
        except Exception as error:
            summary["cases"][name] = {"error": repr(error), "seconds": time.monotonic() - started}
            (args.output / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
            raise
        result["seconds"] = time.monotonic() - started
        summary["cases"][name] = result
        (args.output / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
        print(name, round(result["seconds"], 2), flush=True)


if __name__ == "__main__":
    main()
