from __future__ import annotations

from .models import Action, Key


class PolicyViolation(RuntimeError):
    pass


class InfrastructureError(RuntimeError):
    pass


def check_action(action: Action, width: int, height: int) -> None:
    for x, y in [("x", "y"), ("to_x", "to_y")]:
        if hasattr(action, x) and not (
            0 <= getattr(action, x) < width and 0 <= getattr(action, y) < height
        ):
            raise PolicyViolation("Coordinates outside the current screenshot")
    if isinstance(action, Key):
        mods, key = set(action.keys[:-1]), action.keys[-1]
        # Block launch/switch/lock/system UI routes; native editing remains available.
        if (("cmd" in mods and key in {"space", "tab", "`", "q", "h"})
                or ("ctrl" in mods and key in {"space", "up", "down", "left", "right"})
                or (key == "escape" and {"cmd", "option"} <= mods)):
            raise PolicyViolation("System launch, switch, hide, quit, or lock shortcut")


def driver_call(action: Action) -> tuple[str, dict]:
    """Construct, never forward, driver arguments. No target or semantic addressing."""
    p = {"scope": "desktop"}
    match action.kind:
        case "click" | "double_click":
            return "click", p | {"x": action.x, "y": action.y, "button": action.button,
                                  "count": 2 if action.kind == "double_click" else 1}
        case "move":
            return "move_cursor", p | {"x": action.x, "y": action.y}
        case "drag":
            return "drag", p | {"from_x": action.x, "from_y": action.y,
                                 "to_x": action.to_x, "to_y": action.to_y,
                                 "duration_ms": action.duration_ms, "steps": 20}
        case "scroll":
            return "scroll", p | {"x": action.x, "y": action.y,
                                   "direction": action.direction, "amount": action.amount}
        case "type":
            return "type_text", p | {"text": action.text, "delay_ms": 5}
        case "key":
            return ("press_key", p | {"key": action.keys[0]}) if len(action.keys) == 1 else (
                "hotkey", p | {"keys": action.keys})
        case _:
            raise ValueError("Wait has no driver route")


def verify_delivery(tool: str, response: dict) -> dict:
    if response.get("isError"):
        # Delivery may have partially happened. Never retry, even if driver suggests it.
        raise InfrastructureError("Driver error; input delivery is ambiguous")
    data = response.get("structuredContent", {})
    if data.get("effect") != "unverifiable":
        raise PolicyViolation("Unexpected pinned-driver input effect")
    # The pinned runtime normalizes its platform-specific HID acknowledgement
    # before either transport returns it. On macOS, global_input projects
    # MacosCgEventHid; desktop scope projects not_applicable delivery mode.
    # These acknowledgements do not prove an application effect: the independent
    # native monitor and screenshots supply that evidence.
    expected = {"route": "global_input", "effect": "unverifiable",
                "delivery": {"mode": "not_applicable"}}
    if data != expected or tool not in {
        "click", "move_cursor", "drag", "scroll", "type_text", "press_key", "hotkey"
    }:
        raise PolicyViolation("Unexpected input route; desktop keyboard/mouse events required")
    return data

