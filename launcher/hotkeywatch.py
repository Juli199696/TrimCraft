"""Start+Select instant-quit watcher (evdev).

Reads the TrimUI controller evdev node directly and, when the
Start+Select chord is held together briefly, terminates the running
game JVM (SIGTERM, then SIGKILL). The launcher (Bootstrap.launch)
notices the JVM exit and runs normal cleanup (mounts, weston, ...).

Kernel evdev codes (probe-verified categories on device):
  BTN_SOUTH=304 A, BTN_EAST=305 B, BTN_NORTH=307 Y, BTN_WEST=308 X,
  BTN_TL=310 L1, BTN_TR=311 R1, BTN_TL2=312, BTN_TR2=313,
  KEY_SELECT=314, KEY_START=315.
The probe capture contained 312/313 but not 314/315, so both pairs are
treated as the chord candidate set; adjust CHORD_PAIRS if the physical
Start/Select turn out to be only one pair (see controls/mapping.json).
gptokeyb2 (invoked with app name "java") also has a built-in
Start+Select kill switch; this watcher is the guaranteed fallback.
"""
from __future__ import annotations

import os
import signal
import struct
import sys
import time

CHORD_PAIRS = ((314, 315), (312, 313))
# MENU/home button (BTN_MODE=316 / KEY_HOME=158): quit game -> launcher UI.
MENU_CODES = (316, 158)
HOLD_SECONDS = 0.15
EVENT_SIZE = 24  # struct input_event on arm64: 2x long + u16 + u16 + s32


def chord_triggered(pressed: set) -> bool:
    return any(a in pressed and b in pressed for a, b in CHORD_PAIRS)


def find_controller_event() -> str | None:
    try:
        text = open("/proc/bus/input/devices").read()
    except Exception:
        return None
    import re
    m = re.search(r'Name="TRIMUI[^"]*"[^H]*Handlers=[^\n]*event(\d+)',
                  text, re.S)
    if m:
        return f"/dev/input/event{m.group(1)}"
    return None


def find_java_pids():
    pids = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(
                    "utf-8", "replace")
        except Exception:
            continue
        if "/bin/java" in cmd and "hotkeywatch" not in cmd:
            pids.append(int(name))
    return pids


def kill_game():
    for pid in find_java_pids():
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
    time.sleep(1.5)
    for pid in find_java_pids():
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:
            pass


def main() -> int:
    path = find_controller_event()
    if not path:
        return 0
    try:
        fd = os.open(path, os.O_RDONLY)
    except Exception:
        return 0
    pressed = set()
    chord_since = None
    while True:
        try:
            data = os.read(fd, EVENT_SIZE * 16)
        except OSError:
            break
        if not data:
            continue
        for off in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
            _sec, _usec, typ, code, val = struct.unpack_from(
                "<qqHHi", data, off)
            if typ != 1:  # EV_KEY
                continue
            if val == 1 and code in MENU_CODES:
                kill_game()
                return 0
            if val == 1:
                pressed.add(code)
            elif val == 0:
                pressed.discard(code)
        if chord_triggered(pressed):
            if chord_since is None:
                chord_since = time.monotonic()
            elif time.monotonic() - chord_since >= HOLD_SECONDS:
                kill_game()
                return 0
        else:
            chord_since = None
    return 0


if __name__ == "__main__":
    sys.exit(main())
