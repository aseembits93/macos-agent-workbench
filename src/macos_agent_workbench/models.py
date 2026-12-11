from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ActionBase(StrictModel):
    observation_id: str = Field(min_length=1, max_length=80)


class PointAction(ActionBase):
    x: int = Field(ge=0, le=16383)
    y: int = Field(ge=0, le=16383)


class Click(PointAction):
    kind: Literal["click", "double_click"]
    button: Literal["left", "right"] = "left"


class Move(PointAction):
    kind: Literal["move"]


class Drag(PointAction):
    kind: Literal["drag"]
    to_x: int = Field(ge=0, le=16383)
    to_y: int = Field(ge=0, le=16383)
    duration_ms: int = Field(default=500, ge=100, le=2000)


class Scroll(PointAction):
    kind: Literal["scroll"]
    direction: Literal["up", "down", "left", "right"]
    amount: int = Field(default=3, ge=1, le=20)


class TypeText(ActionBase):
    kind: Literal["type"]
    text: str = Field(min_length=1, max_length=512, pattern=r"^[^\x00-\x1f\x7f-\x9f]+$",
        description="Printable text only. Use separate key actions for tabs, returns, and other control keys.")

    @field_validator("text")
    @classmethod
    def printable(cls, text: str) -> str:
        # Key actions, not control characters embedded in Unicode event payloads.
        if any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in text):
            raise ValueError("Use key actions for tabs, returns, and other controls")
        return text


class Key(ActionBase):
    kind: Literal["key"]
    keys: list[str] = Field(min_length=1, max_length=4, description=(
        "Lowercase modifiers cmd, shift, option, ctrl precede one key. "
        "Keys: a-z, 0-9, +-=,./[]\\`, return, escape, tab, space, backspace, delete, "
        "left, right, up, down, home, end, pageup, pagedown. Example: [cmd, s]."))

    @field_validator("keys")
    @classmethod
    def canonical_keys(cls, keys: list[str]) -> list[str]:
        modifiers = {"cmd", "shift", "option", "ctrl"}
        special = {"return", "escape", "tab", "space", "backspace", "delete", "left",
                   "right", "up", "down", "home", "end", "pageup", "pagedown"}
        if len(keys) != len(set(keys)) or not set(keys[:-1]) <= modifiers:
            raise ValueError("Canonical modifiers precede exactly one key")
        if keys[-1] not in special and keys[-1] not in "abcdefghijklmnopqrstuvwxyz0123456789+-=,./[]\\`":
            raise ValueError("Unsupported key")
        if len(keys[-1]) != 1 and keys[-1] not in special:
            raise ValueError("Unsupported key")
        return keys


class Wait(ActionBase):
    kind: Literal["wait"]
    seconds: float = Field(ge=0.1, le=5.0, allow_inf_nan=False)


Action = Annotated[Click | Move | Drag | Scroll | TypeText | Key | Wait, Field(discriminator="kind")]
ACTION_ADAPTER = TypeAdapter(Action)


class Observation(StrictModel):
    observation_id: str
    instruction: str
    width: int
    height: int
    png_base64: str
    action_status: Literal["ready", "delivered", "waited", "rejected", "terminated"]


class Criterion(StrictModel):
    name: str
    weight: float
    score: float = Field(ge=0, le=1, allow_inf_nan=False)
    evidence: str


class ArtifactGrade(StrictModel):
    criteria: list[Criterion]
    valid: bool = True
    preservation: list[str] = Field(default_factory=list)

    @property
    def score(self) -> float:
        return round(sum(c.weight * c.score for c in self.criteria), 8) if self.valid else 0.0

    @property
    def success(self) -> bool:
        return self.valid and bool(self.criteria) and all(math.isclose(c.score, 1) for c in self.criteria)


class Evaluation(StrictModel):
    episode_id: str
    artifact_score: float
    reward: float
    strict_success: bool
    interaction_policy: Literal["passed", "violated", "unverified"]
    termination_reason: str
    grade: ArtifactGrade
    actions: int
    elapsed_seconds: float
    infrastructure_error: str | None = None

