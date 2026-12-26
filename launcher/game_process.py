"""Hold the accelerated Xwayland display and supervise one game JVM."""
from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time

from .controller import find_controller_event
from .hotkeywatch import stop_game, wait_for_game


def open_display(timeout: float = 25.0):
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    name = os.environ.get("DISPLAY", ":0").encode()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        display = x11.XOpenDisplay(name)
        if display:
            return x11, display
        time.sleep(0.1)
    raise TimeoutError(f"Xwayland display {os.fsdecode(name)} did not become ready")


def main(argv: list[str]) -> int:
    if not argv:
        return 2

    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    x11 = process = controller_fd = None
    try:
        x11, display = open_display()
        controller = find_controller_event()
        if controller:
            try:
                controller_fd = os.open(controller, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as exc:
                print(f"trimcraft: controller exit shortcuts unavailable ({exc})", file=sys.stderr)
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL)
        rc = wait_for_game(process, controller_fd)
        return rc if rc >= 0 else 128 - rc
    except TimeoutError as exc:
        print(f"trimcraft: {exc}", file=sys.stderr)
        return 124
    except (OSError, RuntimeError) as exc:
        print(f"trimcraft: {exc}", file=sys.stderr)
        return 1
    finally:
        if process is not None:
            stop_game(process)
        if controller_fd is not None:
            os.close(controller_fd)
        if x11 is not None:
            x11.XCloseDisplay(display)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
