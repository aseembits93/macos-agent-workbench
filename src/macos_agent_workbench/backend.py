from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .models import ArtifactGrade
from .tasks import Task


@dataclass(frozen=True)
class GuardStatus:
    healthy: bool
    policy_violation: str | None
    foreground: str
    sequence: int
    keyboard_events: int
    mouse_events: int
    attested: bool
    infrastructure_error: str | None = None
    input_ready: bool = True


class Backend(Protocol):
    """Trusted host interface. None of these methods is an agent tool."""
    async def reset(self, task: Task, episode_id: str, directory: Path) -> None: ...
    async def guard(self) -> GuardStatus: ...
    async def capture(self) -> bytes: ...
    async def dispatch(self, tool: str, arguments: dict) -> dict: ...
    async def seal(self) -> None: ...
    async def grade(self, task: Task, directory: Path) -> ArtifactGrade: ...
    async def close(self) -> None: ...

