"""Package full retained evidence for private release assets, with file hashes.

Source, assets and compact evidence remain in Git. Large frames, native raster
inspection data and raw model streams are retained in these lossless archives.
"""
import argparse
import asyncio
import gzip
import hashlib
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from collect_rollouts import worker_status
from macos_agent_workbench.lume import WorkerConfig


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    args.output = args.output.resolve()
    root = Path(__file__).resolve().parents[1]
    if args.output.is_relative_to(root / "evidence"):
        parser.error("Archive output must be outside evidence")
    status = asyncio.run(worker_status(WorkerConfig.model_validate_json(args.config.read_text())))
    if not status["all_vms_stopped"]:
        raise RuntimeError("Evidence packaging requires all VMs stopped and the worker lease free")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"created_utc": datetime.now(timezone.utc).isoformat(), "status": "building",
              "worker_status": status, "archives": {}, "files": {}}
    manifest = args.output / "evidence-manifest.json"
    for category in ["history", "integration", "native", "vm", "trajectories"]:
        paths = sorted((root / "evidence" / category).rglob("*"))
        files = []
        for path in paths:
            if path.is_symlink():
                raise RuntimeError(f"Evidence contains a symlink: {path}")
            if not path.is_file():
                continue
            relative = str(path.relative_to(root))
            report["files"][relative] = {"bytes": path.stat().st_size, "sha256": digest(path)}
            files.append(path)
        name = f"evidence-{category}.tar.gz"
        target = args.output / name
        with target.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=3, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|") as archive:
                for path in files:
                    info = archive.gettarinfo(str(path), arcname=str(path.relative_to(root)))
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    with path.open("rb") as stream:
                        archive.addfile(info, stream)
        report["archives"][name] = {"bytes": target.stat().st_size, "sha256": digest(target), "files": len(files)}
        manifest.write_text(json.dumps(report, indent=2))
        print(name, report["archives"][name], flush=True)
    # Assert the package was built from a stable tree; packaging never rewrites
    # action logs, trajectories, failures, or native artifacts.
    for relative, item in report["files"].items():
        if digest(root / relative) != item["sha256"]:
            raise RuntimeError(f"Evidence changed during packaging: {relative}")
    report["status"] = "complete"
    manifest.write_text(json.dumps(report, indent=2))
    print(manifest)


if __name__ == "__main__":
    main()
