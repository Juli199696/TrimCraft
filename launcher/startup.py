"""Small Xwayland loading window for the gap between Weston and game's first frame."""
from __future__ import annotations

import ctypes as c
from pathlib import Path
import time


# Five columns per glyph, low bit at the top. Xwayland has no guaranteed fonts.
_FONT = {
    "A": (126, 9, 9, 9, 126), "B": (127, 73, 73, 73, 54),
    "C": (62, 65, 65, 65, 34), "D": (127, 65, 65, 34, 28),
    "E": (127, 73, 73, 73, 65), "F": (127, 9, 9, 9, 1),
    "G": (62, 65, 73, 73, 122), "H": (127, 8, 8, 8, 127),
    "I": (0, 65, 127, 65, 0), "J": (32, 64, 65, 63, 1),
    "K": (127, 8, 20, 34, 65), "L": (127, 64, 64, 64, 64),
    "M": (127, 2, 12, 2, 127), "N": (127, 4, 8, 16, 127),
    "O": (62, 65, 65, 65, 62), "P": (127, 9, 9, 9, 6),
    "R": (127, 9, 25, 41, 70), "S": (70, 73, 73, 73, 49),
    "T": (1, 1, 127, 1, 1), "U": (63, 64, 64, 64, 63),
    "V": (31, 32, 64, 32, 31), "W": (63, 64, 56, 64, 63),
    "X": (99, 20, 8, 20, 99), "Y": (3, 4, 120, 4, 3), "Z": (97, 81, 85, 89, 97),
    "Q": (62, 81, 85, 69, 46),
    "0": (62, 81, 73, 65, 62), "1": (32, 96, 127, 96, 32),
    "2": (66, 97, 85, 77, 70), "3": (34, 65, 65, 65, 54),
    "4": (24, 20, 18, 127, 16), "5": (47, 69, 69, 69, 50),
    "6": (62, 69, 73, 73, 46), "7": (3, 97, 81, 73, 71),
    "8": (54, 73, 73, 73, 54), "9": (46, 73, 73, 73, 62),
    "%": (99, 20, 24, 36, 99), ":": (0, 54, 0, 54, 0),
    "-": (8, 8, 8, 8, 8), ".": (0, 96, 96, 0, 0),
    " ": (),
}

# Determinate fill per loading stage (log-marker driven); a bright
# pulse segment rides the fill boundary so the bar still animates.
_STAGE_FRACTION = {
    "STARTING JAVA": 0.15,
    "PREPARING GAME DATA": 0.5,
    "LOADING MINECRAFT": 0.85,
}


class Rectangle(c.Structure):
    _fields_ = [("x", c.c_short), ("y", c.c_short),
                ("width", c.c_ushort), ("height", c.c_ushort)]


class StartupWindow:
    def __init__(self, x11, display, log: Path):
        self.log = log
        self.last = self._stamp()
        # Bytes already consumed from the log; only new data is scanned
        # for stage markers (stale content from a previous run is ignored).
        self._log_size = self.last[1] if self.last else 0
        self.start = time.monotonic()
        self.next_frame = self.start
        self.label = "STARTING JAVA"
        self.display = display
        self.window = None
        self.x11 = x11
        pointer, xid, integer = c.c_void_p, c.c_ulong, c.c_int

        def bind(name, result, *args):
            func = getattr(x11, name)
            func.argtypes = [pointer, *args]
            func.restype = result
            return func

        root = bind("XDefaultRootWindow", xid)(display)
        screen = bind("XDefaultScreen", integer)(display)
        self.width = bind("XDisplayWidth", integer, integer)(display, screen)
        self.height = bind("XDisplayHeight", integer, integer)(display, screen)
        create = bind("XCreateSimpleWindow", xid, xid, integer, integer,
                      c.c_uint, c.c_uint, c.c_uint, xid, xid)
        self.gc = bind("XDefaultGC", pointer, integer)(display, screen)
        self.color = bind("XSetForeground", integer, pointer, xid)
        self.fill = bind("XFillRectangles", integer, xid, pointer, c.POINTER(Rectangle), integer)
        self.destroy = bind("XDestroyWindow", integer, xid)
        self.flush = bind("XFlush", integer)
        show = bind("XMapWindow", integer, xid)
        self.window = create(display, root, 0, 0, self.width, self.height, 0, 0, 0x101C22)
        show(display, self.window)
        self.draw(0)

    def _stamp(self):
        try:
            info = self.log.stat()
            return info.st_ino, info.st_size, info.st_mtime_ns
        except OSError:
            return None

    def _paint(self, color, rectangles):
        self.color(self.display, self.gc, color)
        batch = (Rectangle * len(rectangles))(*rectangles)
        self.fill(self.display, self.window, self.gc, batch, len(batch))

    def _caption(self, text, y, scale, color):
        left = (self.width - (len(text) * 6 - 1) * scale) // 2
        pixels = [Rectangle(left + (index * 6 + column) * scale, y + row * scale,
                            scale, scale)
                  for index, letter in enumerate(text)
                  for column, mask in enumerate(_FONT.get(letter, ()))
                  for row in range(7) if mask & (1 << row)]
        self._paint(color, pixels)

    def draw(self, elapsed):
        scale = max(1, min(self.width // 320, self.height // 180))
        middle = self.height // 2
        left = self.width // 2 - 80 * scale
        self._paint(0x101C22, [Rectangle(left, middle - 26 * scale, 160 * scale, 52 * scale)])
        self._caption("TRIMCRAFT", middle - 24 * scale, scale * 2, 0x75E59A)
        self._caption(self.label, middle + 14 * scale, scale, 0xDCEBE8)
        filled = int(round(_STAGE_FRACTION.get(self.label, 0.15) * 24))
        pulse = min(23, filled + int(elapsed * 3) % 3)
        for color, indices in ((0x284146, range(filled, 24)),
                               (0x3E7D52, range(filled)),
                               (0x75E59A, (pulse,))):
            rects = [Rectangle(left + 8 * scale + i * 6 * scale, middle,
                               5 * scale, 5 * scale) for i in indices]
            if rects:
                self._paint(color, rects)
        self.flush(self.display)

    def tick(self):
        # Never raise into the game supervisor: a broken splash must
        # not kill the game. On any error, just drop the window.
        try:
            self._tick_inner()
        except Exception:
            try:
                self.close()
            except Exception:
                self.window = None

    def _tick_inner(self):
        now = time.monotonic()
        if not self.window or now < self.next_frame:
            return
        self.next_frame = now + 0.1
        elapsed = now - self.start
        if elapsed > 180:
            self.close()
            return
        stamp = self._stamp()
        if stamp and stamp != self.last:
            self.last = stamp
            size = stamp[1]
            # Read only new data (64-byte overlap for split markers);
            # a shrinking file means rotation/truncation -> restart at 0.
            start = self._log_size if size >= self._log_size else 0
            self._log_size = size
            start = max(0, min(start, size) - 64, size - 16384)
            try:
                with self.log.open("rb") as stream:
                    stream.seek(start)
                    tail = stream.read(size - start)
            except OSError:
                tail = b""
            if any(marker in tail for marker in (b"Reloading ResourceManager", b"Sound engine started",
                                                  b"SDL window after showing", b"OpenAL initialized")):
                self.close()
                return
            if b"Datafixer" in tail or b"Setting user:" in tail:
                self.label = "PREPARING GAME DATA"
            elif stamp[1]:
                self.label = "LOADING MINECRAFT"
        self.draw(elapsed)

    def close(self):
        if self.window:
            self.destroy(self.display, self.window)
            self.flush(self.display)
            self.window = None
