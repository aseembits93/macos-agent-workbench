from __future__ import annotations

import io
import tarfile
from pathlib import Path, PurePosixPath

MAX_ARTIFACT_BYTES = 128 * 1024 * 1024


def extract_artifacts(data: bytes, destination: Path, allowed: tuple[str, ...]) -> None:
    """Reject links, devices, traversal, unexpected paths, and expansion bombs."""
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ValueError("Artifact archive too large")
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        members = archive.getmembers()
        if len(members) > 2000 or sum(m.size for m in members) > MAX_ARTIFACT_BYTES:
            raise ValueError("Artifact expansion limit")
        names = set()
        for item in members:
            path = PurePosixPath(item.name)
            if (path.is_absolute() or not path.parts or ".." in path.parts
                    or path.parts[0] not in allowed or item.name in names
                    or not (item.isfile() or item.isdir())):
                raise ValueError("Unsafe artifact archive")
            names.add(item.name)
        archive.extractall(destination, members=members, filter="data")
