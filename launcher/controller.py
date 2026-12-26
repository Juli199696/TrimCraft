"""Controller mapping layer for TrimCraft.

Abstracts physical input into UI actions so screens never touch pygame/SDL
key codes directly:

    confirm, back, context, options, tabL, tabR, up, down, left, right

Sources, in priority order:
  * pygame KEYDOWN events (keyboard fallback; also what a USB keyboard does)
  * pygame JOYBUTTONDOWN / JOYHATMOTION (gamepad buttons + D-pad hat)
  * left-stick axes, polled with an initial-delay + auto-repeat helper

The mapping itself lives in ``controls/mapping.json`` (defaults are the
standard SDL2/Xbox-style indices and are *probe-based assumptions* for the
TrimUI 'mali' SDL2 driver, not verified on device -- see that file and
docs/UI.md). Remapping is a data change, never a code change.

This module is pure stdlib: pygame is imported lazily, only inside the
``*_from_pygame_event`` helper, so it imports and unit-tests on hosts with
no pygame and no display.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

ACTIONS = (
    "confirm", "back", "context", "options",
    "tabL", "tabR", "up", "down", "left", "right",
)

DEFAULT_MAPPING = {
    "keyboard": {
        "confirm": ["return", "kp_enter", "space"],
        "back": ["escape", "backspace"],
        "context": ["x"],
        "options": ["y"],
        "tabL": ["tab", "q"],
        "tabR": ["e"],
        "up": ["up", "w"],
        "down": ["down", "s"],
        "left": ["left", "a"],
        "right": ["right", "d"],
        "quit": ["f4"],
    },
    "gamepad_buttons": {
        "confirm": 0, "back": 1, "context": 2, "options": 3,
        "tabL": 4, "tabR": 5,
        "up": 11, "down": 12, "left": 13, "right": 14, "quit": 10,
    },
    "hat": {"up": 1, "down": 4, "left": 8, "right": 2},
    "stick": {"deadzone": 0.5, "initial_delay_ms": 350, "repeat_ms": 120,
              "axes": {"x": 0, "y": 1}},
}


def default_mapping_path() -> str:
    """controls/mapping.json relative to the trimcraft/ package root."""
    here = os.path.dirname(os.path.abspath(__file__))          # launcher/
    root = os.path.dirname(here)                                # trimcraft/
    return os.path.join(root, "controls", "mapping.json")


def load_mapping(path: str | None = None) -> dict:
    """Load mapping JSON; fall back to built-in defaults if absent/invalid.

    Missing file is not an error (first run on a fresh install): defaults
    apply and the caller may persist them. Invalid JSON raises ValueError so
    a hand-edited broken file is loud rather than silently ignored.
    """
    path = path or default_mapping_path()
    if not os.path.isfile(path):
        return json.loads(json.dumps(DEFAULT_MAPPING))  # deep copy
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)  # may raise json.JSONDecodeError (subclass ValueError)
    merged = json.loads(json.dumps(DEFAULT_MAPPING))
    merged.update({k: v for k, v in data.items() if not k.startswith("_")})
    return merged


@dataclass(frozen=True)
class InputEvent:
    action: str            # one of ACTIONS (or "quit")
    source: str = "synthetic"   # keyboard | gamepad | stick | synthetic
    kind: str = "press"    # press | release | repeat (stick auto-repeat)


@dataclass
class ControllerMapper:
    mapping: dict = field(default_factory=lambda: json.loads(json.dumps(DEFAULT_MAPPING)))
    _stick_state: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_file(cls, path: str | None = None) -> "ControllerMapper":
        return cls(mapping=load_mapping(path))

    # -- discrete sources -------------------------------------------------
    def action_for_key(self, key_name: str) -> str | None:
        for action, names in self.mapping.get("keyboard", {}).items():
            if key_name in names:
                return action
        return None

    def action_for_button(self, index: int) -> str | None:
        for action, idx in self.mapping.get("gamepad_buttons", {}).items():
            if idx == index:
                return action
        return None

    def action_for_hat(self, value: int) -> str | None:
        # value is a bitmask (1=up 2=right 4=down 8=left); single dirs only here.
        for action, bits in self.mapping.get("hat", {}).items():
            if value == bits:
                return action
        return None

    def event(self, key_name: str) -> InputEvent | None:
        action = self.action_for_key(key_name)
        return InputEvent(action, "keyboard") if action else None

    # -- stick with repeat delay ------------------------------------------
    def poll_stick(self, axis_x: float, axis_y: float, now_ms: int) -> list[InputEvent]:
        """Feed current left-stick axes; returns directional events to fire now.

        First push past the deadzone fires immediately. Holding fires again
        after ``initial_delay_ms``, then every ``repeat_ms``. Releasing (or
        crossing back inside the deadzone) resets the timer. Pure function of
        (axes, now_ms) given internal state -> trivially testable headlessly.
        """
        cfg = self.mapping.get("stick", {})
        if cfg.get("invert_y"):
            axis_y = -axis_y
        dead = float(cfg.get("deadzone", 0.5))
        direction = None
        if axis_y <= -dead:
            direction = "up"
        elif axis_y >= dead:
            direction = "down"
        elif axis_x <= -dead:
            direction = "left"
        elif axis_x >= dead:
            direction = "right"

        if direction is None:
            self._stick_state.clear()
            return []

        st = self._stick_state.get(direction)
        if st is None:  # fresh press (or changed direction)
            self._stick_state.clear()
            self._stick_state[direction] = {
                "since": now_ms, "last": now_ms, "fired_initial": True}
            return [InputEvent(direction, "stick", "press")]

        initial = int(cfg.get("initial_delay_ms", 350))
        repeat = int(cfg.get("repeat_ms", 120))
        if now_ms - st["since"] < initial:
            return []
        if now_ms - st["last"] >= repeat:
            st["last"] = now_ms
            return [InputEvent(direction, "stick", "repeat")]
        return []


def pygame_event_to_action(event, mapper: ControllerMapper) -> InputEvent | None:
    """Translate one pygame event (if pygame exists) to an InputEvent.

    Import is local: on a host without pygame this function is simply never
    called (headless mode feeds synthetic events instead).
    """
    import pygame  # noqa: F401  (only reachable on device / pygame hosts)

    if event.type == pygame.KEYDOWN:
        name = pygame.key.name(event.key)
        action = mapper.action_for_key(name)
        return InputEvent(action, "keyboard") if action else None
    if event.type == pygame.JOYBUTTONDOWN:
        action = mapper.action_for_button(event.button)
        return InputEvent(action, "gamepad") if action else None
    if event.type == pygame.JOYHATMOTION:
        action = mapper.action_for_hat(event.value)
        return InputEvent(action, "gamepad") if action else None
    return None
