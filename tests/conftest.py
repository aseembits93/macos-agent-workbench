import asyncio
import io

import pytest
from PIL import Image

from macos_agent_workbench.backend import GuardStatus
from macos_agent_workbench.models import ArtifactGrade, Criterion


class FakeBackend:
    """Unit-test double only. This is deliberately not exposed by any runtime CLI."""
    def __init__(self):
        stream = io.BytesIO()
        Image.new("RGB", (1440, 900), "#183d3a").save(stream, "PNG")
        self.png = stream.getvalue()
        self.calls = []
        self.closed = 0
        self.seals = 0
        self.grades = 0
        self.healthy = True
        self.violation = None
        self.events = 0
        self.sequence = 0
        self.route = None
        self.failure = None
        self.attested = True
        self.dirty = False
        self.inflight = 0
        self.max_inflight = 0

    async def reset(self, task, episode_id, directory):
        self.task = task
        self.dirty = False
        self.sequence = 0
        self.calls = []

    async def guard(self):
        self.sequence += 1
        return GuardStatus(self.healthy, self.violation, self.task.application, self.sequence,
                           self.events, self.events, self.attested)

    async def capture(self):
        return self.png

    async def dispatch(self, tool, arguments):
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        self.calls.append((tool, arguments))
        await asyncio.sleep(.005)
        self.inflight -= 1
        self.events += 1
        self.dirty = True
        if self.failure:
            raise self.failure
        data = {"effect": "unverifiable", "route": "global_input",
                "delivery": {"mode": "not_applicable"}}
        if self.route:
            data["route"] = self.route
        return {"structuredContent": data}

    async def seal(self):
        self.seals += 1

    async def grade(self, task, directory):
        self.grades += 1
        return ArtifactGrade(criteria=[Criterion(name="gold_fixture", weight=1.0, score=1.0,
                                                 evidence="UNIT TEST DOUBLE, not native evidence")])

    async def close(self):
        self.closed += 1


@pytest.fixture
def backend():
    return FakeBackend()

