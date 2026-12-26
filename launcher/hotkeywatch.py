"""Read the TrimUI game's controller exit shortcuts from evdev."""
from __future__ import annotations

import os
import select
import struct
from subprocess import TimeoutExpired
import time

CHORD_PAIRS = ((314, 315),)  # Select + Start, kept separate from L2 + R2
MENU_CODES = (316, 158)
HOLD_SECONDS = 0.15
INPUT_EVENT = struct.Struct("@llHHi")


def chord_triggered(pressed: set[int]) -> bool:
    return any(a in pressed and b in pressed for a, b in CHORD_PAIRS)


def wait_for_game(process, controller_fd: int | None, startup=None) -> int:
    """Wait for JVM exit or terminate that JVM on MENU / Start+Select."""

    pressed = set()
    chord_since = None
    while process.poll() is None:
        if startup and startup.window:
            startup.tick()
        if controller_fd is None:
            if not startup or not startup.window:
                return process.wait()
            time.sleep(0.1)
            continue
        readable, _, _ = select.select([controller_fd], [], [], 0.1)
        if readable:
            try:
                data = os.read(controller_fd, INPUT_EVENT.size * 16)
            except BlockingIOError:
                continue
            except OSError:
                controller_fd = None
                continue
            if not data:
                controller_fd = None
                continue
            for _, _, event_type, code, value in INPUT_EVENT.iter_unpack(data):
                if event_type == 0 and code == 3:  # EV_SYN/SYN_DROPPED
                    pressed.clear()
                    chord_since = None
                if event_type != 1:
                    continue
                if value == 1 and code in MENU_CODES:
                    stop_game(process)
                    return 0
                if value == 1:
                    pressed.add(code)
                elif value == 0:
                    pressed.discard(code)

        now = time.monotonic()
        if not chord_triggered(pressed):
            chord_since = None
        elif chord_since is None:
            chord_since = now
        elif now - chord_since >= HOLD_SECONDS:
            stop_game(process)
            return 0
    return process.returncode


def stop_game(process) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except TimeoutExpired:
        process.kill()
        process.wait()
