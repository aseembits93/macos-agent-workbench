"""Host launcher for trusted fixture creation, with a dedicated GIMP process."""
import argparse
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gimp", default="/Applications/GIMP.app/Contents/MacOS/gimp-console-3.2")
    parser.add_argument("--output", type=Path, default=Path("assets/campaign"))
    args = parser.parse_args()
    source = Path(__file__).with_name("gimp_native.py").resolve()
    batch = f"exec(compile(open({str(source)!r}).read(), {str(source)!r}, 'exec')); main('build', {str(args.output.resolve())!r})"
    subprocess.run([args.gimp, "-n", "-d", "-s", "--batch-interpreter=python-fu-eval",
                    "-b", batch, "--quit"], check=True, timeout=180)
    if not (args.output / "gold-inspection.json").is_file():
        raise RuntimeError("GIMP returned without creating inspection evidence")


if __name__ == "__main__":
    main()
