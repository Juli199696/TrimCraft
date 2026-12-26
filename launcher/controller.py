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
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

ACTIONS = (
    "confirm", "back", "context", "options",
    "tabL", "tabR", "up", "down", "left", "right", "quit",
)
DIRECTIONS = ("up", "down", "left", "right")

TRIMUI_SDL_MAPPING = (
    "03000000000000000000000001000000,TRIMUI Smart Pro Controller,"
    "x:b2,a:b0,b:b1,y:b3,back:b8,guide:b10,start:b9,"
    "dpleft:h0.8,dpdown:h0.4,dpright:h0.2,dpup:h0.1,"
    "leftshoulder:b4,lefttrigger:b6,rightshoulder:b5,"
    "righttrigger:b7,leftx:a0,lefty:a1,rightx:a2,righty:a3,platform:Linux,"
)
INPUT_EVENT = struct.Struct("@llHHi")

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
        "tabL": 9, "tabR": 10,
        "up": 11, "down": 12, "left": 13, "right": 14, "quit": 5,
    },
    "joystick_buttons": {
        "confirm": 0, "back": 1, "context": 2, "options": 3,
        "tabL": 4, "tabR": 5, "quit": 10,
    },
    "evdev": {
        "304": "confirm", "305": "back", "308": "context", "307": "options",
        "310": "tabL", "311": "tabR", "312": "tabL", "313": "tabR",
        "314": "back", "315": "options", "316": "quit", "158": "quit",
        "hat_axis_x": 16, "hat_axis_y": 17, "stick_axes": [0, 1],
        "invert_y": True,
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
    for key, value in data.items():
        if not key.startswith("_") and isinstance(value, dict):
            merged.setdefault(key, {}).update(value)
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

    def action_for_button(self, index: int, raw: bool = False) -> str | None:
        section = "joystick_buttons" if raw else "gamepad_buttons"
        for action, idx in self.mapping.get(section, {}).items():
            if idx == index:
                return action
        return None

    def event(self, key_name: str) -> InputEvent | None:
        action = self.action_for_key(key_name)
        return InputEvent(action, "keyboard") if action else None

    # -- stick with repeat delay ------------------------------------------
    def poll_stick(self, axis_x: float, axis_y: float, now_ms: int,
                   dpad: str | None = None) -> list[InputEvent]:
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
        direction = dpad
        if direction is None and max(abs(axis_x), abs(axis_y)) >= dead:
            if abs(axis_y) >= abs(axis_x):
                direction = "up" if axis_y < 0 else "down"
            else:
                direction = "left" if axis_x < 0 else "right"

        if direction is None:
            self._stick_state.clear()
            return []

        st = self._stick_state.get(direction)
        if st is None:  # fresh press (or changed direction)
            self._stick_state.clear()
            self._stick_state[direction] = {"since": now_ms, "last": now_ms}
            return [InputEvent(direction, "dpad" if dpad else "stick", "press")]

        initial = int(cfg.get("initial_delay_ms", 350))
        repeat = int(cfg.get("repeat_ms", 120))
        if now_ms - st["since"] < initial:
            return []
        if now_ms - st["last"] >= repeat:
            st["last"] = now_ms
            return [InputEvent(direction, "dpad" if dpad else "stick", "repeat")]
        return []

    def hat_direction(self, x, y) -> str | None:
        bits = ((1 if y < 0 else 4 if y > 0 else 0)
                | (8 if x < 0 else 2 if x > 0 else 0))
        hat = self.mapping.get("hat", {})
        return next((d for d in DIRECTIONS if bits & hat.get(d, 0)), None)


def controller_event_paths():
    override = os.environ.get("TRIMCRAFT_INPUT_DEVICE")
    if override:
        yield override
        return
    try:
        devices = Path("/proc/bus/input/devices").read_text(errors="replace")
    except OSError:
        return
    candidates = []
    for block in re.split(r"\n\s*\n", devices):
        name = re.search(r'^N: Name="([^"]+)"', block, re.M)
        handlers = re.search(r"^H: Handlers=(.*)$", block, re.M)
        if not name or not handlers:
            continue
        label = name[1].lower()
        nodes = handlers[1].split()
        joystick = any(re.fullmatch(r"js\d+", node) for node in nodes)
        trimui = "trimui" in label
        if not trimui or not (joystick or any(
                word in label for word in ("controller", "gamepad", "joystick", "joypad"))):
            continue
        for node in nodes:
            if re.fullmatch(r"event\d+", node):
                candidates.append((not joystick, f"/dev/input/{node}"))
    for _, path in sorted(candidates):
        yield path


def find_controller_event() -> str | None:
    return next(controller_event_paths(), None)


class InputMux:
    """Suppress duplicate actions when evdev and SDL report one button."""

    def __init__(self):
        self._last = {}

    def events(self, events, now, backend):
        for event in events:
            key = (("vertical" if event.action in {"up", "down"} else "horizontal")
                   if event.action in DIRECTIONS else event.action)
            previous = self._last.get(key)
            if previous is not None:
                source, timestamp = previous
                if source != backend and 0 <= now - timestamp < 100:
                    continue
            self._last[key] = (backend, now)
            yield event


class TrimuiInput:
    """Read the built-in controller once, independently of SDL digital mappings."""

    def __init__(self, path: str, mapper: ControllerMapper):
        self.mapper = ControllerMapper(mapper.mapping)
        self.dpad = set()
        self.config = mapper.mapping["evdev"]
        self.x, self.y = self.config["stick_axes"]
        self.hx = self.config["hat_axis_x"]
        self.hy = self.config["hat_axis_y"]
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self.axes = {self.hx: 0, self.hy: 0}
        self.ranges = {}
        self._read_axis_info()

    @classmethod
    def open(cls, mapper):
        debug = os.environ.get("TRIMCRAFT_INPUT_DEBUG") == "1"
        for path in controller_event_paths():
            try:
                pad = cls(path, mapper)
                if debug:
                    print(f"TrimCraft input: opened {path}", flush=True)
                return pad
            except OSError as exc:
                if debug:
                    print(f"TrimCraft input: {path}: {exc}", flush=True)
        if debug:
            print("TrimCraft input: no readable built-in evdev device", flush=True)
        return None

    def _read_axis_info(self):
        import fcntl
        absinfo = struct.Struct("@6i")
        for code in (self.x, self.y, self.hx, self.hy):
            try:
                # EVIOCGABS(code) returns the calibrated kernel range.
                data = fcntl.ioctl(self.fd, 0x80000000 | absinfo.size << 16
                                   | ord("E") << 8 | (0x40 + code), bytes(absinfo.size))
                value, lo, hi, *_ = absinfo.unpack(data)
            except OSError:
                value, lo, hi = 0, -32768, 32767
            self.axes[code] = value
            self.ranges[code] = (lo, hi)

    def _normalized_axis(self, code):
        lo, hi = self.ranges[code]
        center = (hi + lo) / 2
        half_range = (hi - lo) / 2
        return (self.axes[code] - center) / half_range if half_range > 0 else 0.0

    def _direction_events(self, now):
        x = self._normalized_axis(self.x)
        y = self._normalized_axis(self.y)
        if self.config.get("invert_y"):
            y = -y
        direction = next((item for item in DIRECTIONS if item in self.dpad), None)
        direction = direction or self.mapper.hat_direction(self.axes[self.hx],
                                                          self.axes[self.hy])
        return self.mapper.poll_stick(x, y, now, direction)

    def poll(self, now):
        try:
            data = os.read(self.fd, INPUT_EVENT.size * 128)
        except BlockingIOError:
            data = None
        if data == b"":
            raise OSError("controller disconnected")
        for _, _, kind, code, value in INPUT_EVENT.iter_unpack(data or b""):
            if kind == 1:
                action = self.config.get(str(code)) or {
                    544: "up", 545: "down", 546: "left", 547: "right",
                    103: "up", 108: "down", 105: "left", 106: "right",
                }.get(code)
                if action in DIRECTIONS:
                    if value == 1:
                        self.dpad.add(action)
                    elif value == 0:
                        self.dpad.discard(action)
                elif value == 1 and action in ACTIONS:
                    yield InputEvent(action, "evdev")
            elif kind == 3 and code in self.axes:
                self.axes[code] = value
            elif kind == 0 and code == 0:  # EV_SYN/SYN_REPORT: apply a full sample
                yield from self._direction_events(now)
        yield from self._direction_events(now)

    def close(self):
        os.close(self.fd)


def pygame_event_to_action(event, mapper: ControllerMapper) -> InputEvent | None:
    """Translate one pygame event (if pygame exists) to an InputEvent.

    Import is local: on a host without pygame this function is simply never
    called (headless mode feeds synthetic events instead).
    """
    import pygame  # noqa: F401  (only reachable on device / pygame hosts)

    if event.type == pygame.KEYDOWN:
        name = pygame.key.name(event.key)
        name = {"enter": "return", "[enter]": "kp_enter"}.get(name, name)
        action = mapper.action_for_key(name)
        return InputEvent(action, "keyboard") if action else None
    if event.type == pygame.JOYBUTTONDOWN:
        action = mapper.action_for_button(event.button, raw=True)
        return InputEvent(action, "gamepad") if action else None
    return None


# gptokeyb2 uses one threshold for movement and mouse input on each axis.
# A scale of 1 truncates nearly all mouse deltas to zero.
STICK_SETTINGS = (
    ("Camera sensitivity (right stick)", 2, 15, 5),
    ("Dead zone (both sticks)", 5, 40, 20),
)
_STICK_LINE = re.compile(r"^([ \t]*(deadzone_scale|deadzone_x|deadzone_y)[ \t]*=[ \t]*)(\d+)", re.M)


def _stick_config(text):
    section = re.search(r"(?ms)^\[config\][^\n]*\n(.*?)(?=^\[|\Z)", text)
    if not section:
        raise ValueError("Missing controller config")
    return section


def stick_values(path):
    defaults = [setting[3] for setting in STICK_SETTINGS]
    if path is None:
        return defaults
    try:
        config = _stick_config(path.read_text(encoding="utf-8")).group(1)
        fields = {key: int(value) for _, key, value in _STICK_LINE.findall(config)}
        return [fields["deadzone_scale"], round(fields["deadzone_x"] * 100 / 32768)]
    except (OSError, KeyError, ValueError):
        return defaults


def save_stick_value(path, index, value):
    """Update just the selected setting in the mapping used by the next Play."""
    import tempfile

    _, low, high, default = STICK_SETTINGS[index]
    if not low <= value <= high:
        raise ValueError("Outside stick range")
    if index == 0:
        changes = {"deadzone_scale": value}
    else:
        threshold = 6500 if value == default else round(value * 32768 / 100)
        changes = {"deadzone_x": threshold, "deadzone_y": threshold}
    text = path.read_bytes().decode("utf-8")
    section = _stick_config(text)
    config = section.group(1)
    if not changes.keys() <= {key for _, key, _ in _STICK_LINE.findall(config)}:
        raise ValueError("Incomplete controller config")
    updated = _STICK_LINE.sub(
        lambda m: m[1] + str(changes.get(m[2], m[3])), config)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write((text[:section.start(1)] + updated + text[section.end(1):]).encode())
            out.close()
            tmp.chmod(path.stat().st_mode & 0o777)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
