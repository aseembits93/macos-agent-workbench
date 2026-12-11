"""Build the harder campaign's native master and trusted reference package."""
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def native(mode, destination, kind=None, *, spec_path=None):
    spec = Path(spec_path or ROOT / "src/macos_agent_workbench/task_specs/campaign_release.json").resolve()
    script = ROOT / "scripts/campaign_release_native.py"
    batch = (f"import sys; sys.path.insert(0, {str(script.parent)!r}); "
             f"from campaign_release_native import main; main({mode!r}, {str(spec)!r}, "
             f"{str(Path(destination).resolve())!r}, {kind!r})")
    subprocess.run(["/Applications/GIMP.app/Contents/MacOS/gimp-console-3.2", "-n", "-d", "-s",
                    "--batch-interpreter=python-fu-eval", "-b", batch, "--quit"],
                   check=True, timeout=240)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "assets/campaign-release")
    parser.add_argument("--spec", type=Path)
    args = parser.parse_args()
    native("build", args.output, spec_path=args.spec)
    if not (args.output / "reference.json").is_file():
        raise RuntimeError("Native build did not finish")
