"""Audit the exact upstream source bytes used to justify desktop-only routes."""
import hashlib
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
lock = json.loads((ROOT / "provision/driver-source-lock.json").read_text())
for entry in lock["files"]:
    url = f"https://raw.githubusercontent.com/trycua/cua/{lock['commit']}/{entry['path']}"
    data = urllib.request.urlopen(url, timeout=30).read()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise RuntimeError(f"Source checksum mismatch: {entry['path']}")
print(f"Verified {len(lock['files'])} pinned driver source files. Native event certification is still required.")
