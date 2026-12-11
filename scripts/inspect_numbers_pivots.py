"""Trusted read-only native pivot evidence; install only with native-verifier extra."""
import argparse
import json
from pathlib import Path

from macos_agent_workbench.numbers_pivots import inspect_pivots


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("workbook", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    evidence = inspect_pivots(args.workbook)
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(json.dumps(evidence, indent=2, default=str) + "\n")
    print(json.dumps({"sha256": evidence["sha256"],
                      "pivots": sum(x["native_pivot_flag"] for x in evidence["tables"])}))


if __name__ == "__main__":
    main()
