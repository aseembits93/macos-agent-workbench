"""Trusted native Numbers asset/fixture generation. Never an agent trajectory."""
import argparse
import json
import subprocess
from pathlib import Path

from macos_agent_workbench.tasks import numbers_instance


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=Path("assets/receivables"))
    p.add_argument("--instances", nargs="+", default=[f"ar-{i:02d}" for i in range(1, 7)])
    p.add_argument("--gold", action="store_true")
    args = p.parse_args()
    script = Path(__file__).with_name("numbers.js").resolve()
    for instance in args.instances:
        folder = args.output.resolve() / instance
        folder.mkdir(parents=True, exist_ok=True)
        config = {"source": numbers_instance(instance), "gold": args.gold,
                  "destination": str(folder / ("gold.numbers" if args.gold else "receivables.numbers"))}
        path = folder / ("gold-build.json" if args.gold else "source.json")
        path.write_text(json.dumps(config, indent=2))
        subprocess.run(["osascript", "-l", "JavaScript", str(script), "create", str(path)],
                       check=True, timeout=300)
        print(config["destination"], flush=True)


if __name__ == "__main__":
    main()
