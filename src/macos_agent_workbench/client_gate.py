"""Host-only client attestation. The model has no file access to this gate."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from .policy import PolicyViolation

TOOLS = {"mcp__episode__observe", "mcp__episode__step", "mcp__episode__finish"}


def inspect_event(row: dict, allowed: set[str] = TOOLS) -> bool:
    """Validate before admitting any input; return True only for a clean init."""
    if row.get("type") == "system":
        if row.get("subtype", "").startswith("hook_"):
            raise PolicyViolation("Claude transcript contains an unexpected hook")
        if row.get("subtype") == "init":
            if set(row.get("tools", [])) != allowed:
                raise PolicyViolation("Claude tool inventory did not match the episode-only boundary")
            return True
    if row.get("type") == "assistant":
        for content in row.get("message", {}).get("content", []):
            if content.get("type") == "tool_use" and content.get("name") not in allowed:
                raise PolicyViolation("Claude attempted a tool outside the episode boundary")
    return False


class ClientGate:
    def __init__(self, path: Path):
        self.path = path

    def check(self) -> None:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError) as error:
            raise PolicyViolation("Client boundary attestation unavailable") from error
        if data != {"allowed": True}:
            raise PolicyViolation("Client boundary attestation rejected")

    async def wait(self, timeout: float = 120) -> None:
        deadline = time.monotonic() + timeout
        while not self.path.exists() and time.monotonic() < deadline:
            await asyncio.sleep(.05)
        self.check()


def write_gate(path: Path, allowed: bool) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"allowed": allowed}))
    temporary.replace(path)
