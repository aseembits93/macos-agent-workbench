"""Rescore retained native fixtures and compare transparent reward allocations."""
import argparse
import json
from pathlib import Path

from close_native_fixtures import CASES
from macos_agent_workbench.graders.receivables_close import WEIGHTS, financial_components, grade_close
from macos_agent_workbench.numbers_pivot_grading import pivot_components
from macos_agent_workbench.receivables_close import instance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summaries", type=Path, nargs="+", required=True, help="Oldest first; retries remain indexed")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    latest, attempts = {}, []
    for path in args.summaries:
        for name, result in json.loads(path.read_text())["cases"].items():
            attempts.append({"case": name, "summary": str(path), "error": result.get("error")})
            latest[name] = (path.parent / name, result)
    candidates = {"financial55_reuse20_pivots25": (.55, .20, .25),
                  "financial50_reuse25_pivots25": (.50, .25, .25),
                  "financial45_reuse25_pivots30": (.45, .25, .30)}
    selected = "financial50_reuse25_pivots25"
    report = {"kind": "trusted_native_fixture_calibration_not_agent_results", "attempts": attempts,
              "weights": WEIGHTS, "selected": selected, "cases": {}, "rationale":
              "Native valid alternatives must earn 1; immutable source changes earn 0. "
              "Equal 25% allocations to formula reuse and native pivots make either omitted capability material. "
              "The other 50% measures present financial accuracy, with component/residual and category balancing. "
              "The matrix informs this value judgment; it is not a statistical fit or a score cap."}
    for name, ident, kind in CASES:
        folder, result = latest[name]
        if result.get("error"):
            raise RuntimeError(f"Unresolved native calibration failure: {name}: {result['error']}")
        evidence_file = folder / "verification/close-evidence.json"
        evidence = (json.loads(evidence_file.read_text()) if evidence_file.exists() else
                    {"baseline": json.loads((folder / "verification/baseline-cells.json").read_text())})
        source = instance(ident)
        grade = grade_close(source, evidence)
        expected_success = kind in (None, "alternative_formulas")
        assert grade.success == expected_success, (name, grade)
        scores = {c.name: c.score for c in grade.criteria}
        finance = sum(WEIGHTS[key] * scores[key] for key in ["cash_and_credit", "exceptions", "invoice_close", "aging", "controls"]) / .5
        pivots = sum(WEIGHTS[key] * scores[key] for key in WEIGHTS if "_pivot_" in key) / .25
        outcomes = {key: round((finance * f + scores["formula_reuse"] * r + pivots * p) if grade.valid else 0, 8)
                    for key, (f, r, p) in candidates.items()}
        assert outcomes[selected] == grade.score
        detail = {"instance": ident, "native_folder": str(folder), "artifact_score": grade.score,
                  "strict_success": grade.success, "valid": grade.valid, "candidate_scores": outcomes,
                  "grade": grade.model_dump(), "seconds_including_preparation": result["seconds"],
                  "verification_seconds": evidence.get("metrics", {}).get("seconds")}
        if grade.valid:
            detail["financial"] = financial_components(source, evidence)
            detail["pivots"] = pivot_components(source, evidence)
        report["cases"][name] = detail
    assert report["cases"]["constants"]["artifact_score"] == report["cases"]["constant_formulas"]["artifact_score"] == .75
    assert report["cases"]["ordinary_lookalikes"]["artifact_score"] == .75
    assert report["cases"]["source_tamper"]["artifact_score"] == 0
    report["status"] = "passed"
    (args.output / "calibration.json").write_text(json.dumps(report, indent=2))
    lines = ["# Native Numbers reward calibration", "", report["rationale"], "",
             "These are trusted fixtures, not agent trajectories. Earlier errors remain in the attempt index.", "",
             "| Fixture | Selected score | Strict success | Native verification seconds |",
             "|---|---:|---|---:|"]
    for name, result in report["cases"].items():
        seconds = result["verification_seconds"]
        timing = f"{seconds:.1f}" if seconds is not None else "Source rejected before probes"
        lines.append(f"| {name} | {result['artifact_score']:.4f} | {result['strict_success']} | {timing} |")
    (args.output / "calibration.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({"status": "passed", "cases": len(report["cases"]), "selected": selected}))


if __name__ == "__main__":
    main()
