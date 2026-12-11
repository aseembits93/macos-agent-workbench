from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class AuditLog:
    """Host-owned, fsynced hash chain. Its root is stored with the episode result.

    This detects accidental edits relative to the host-owned root; it is not a
    signature and does not protect against a compromised host administrator.
    """
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=False)
        directory.chmod(0o700)
        self.directory = directory
        self.path = directory / "actions.jsonl"
        self.head = "0" * 64
        self.sequence = 0

    def append(self, event: str, **fields: object) -> None:
        if {"sequence", "monotonic_ns", "previous", "hash"} & fields.keys():
            raise ValueError("Audit metadata fields are reserved")
        row = {"sequence": self.sequence, "monotonic_ns": time.monotonic_ns(),
               "event": event, "previous": self.head, **fields}
        self.head = hashlib.sha256(canonical(row)).hexdigest()
        row["hash"] = self.head
        with self.path.open("ab") as stream:
            stream.write(canonical(row) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.sequence += 1


def verify_chain(path: Path, expected_head: str) -> bool:
    head = "0" * 64
    try:
        for sequence, line in enumerate(path.read_bytes().splitlines()):
            row = json.loads(line)
            digest = row.pop("hash")
            if row["sequence"] != sequence or row["previous"] != head:
                return False
            head = hashlib.sha256(canonical(row)).hexdigest()
            if digest != head:
                return False
        return head == expected_head
    except (OSError, ValueError, KeyError, TypeError):
        return False

