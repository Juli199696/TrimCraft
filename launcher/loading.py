"""TrimCraft loading splash shown during bootstrap (mounts, controller,
graphics prep), before Weston/Minecraft takes over the display.

Sequential by design: the splash SDL window is fully closed before
westonwrap starts, so there is never display contention with the
Crusty backend. If SDL/display is unavailable (e.g. SSH dry runs),
the splash silently no-ops. Disable with TRIMCRAFT_SPLASH=0.
"""
from __future__ import annotations

import os
import time


class SplashScreen:
    def __init__(self, min_seconds: float = 2.5):
        self.renderer = None
        self._t0 = time.monotonic()
        self._min = min_seconds
        self._stage = "Starting TrimCraft..."
        if os.environ.get("TRIMCRAFT_SPLASH") == "0":
            return
        try:
            from .ui import Frame, Sdl2Renderer, TAB_TITLES
            self.renderer = Sdl2Renderer(fullscreen=True)
            self._frame_cls = Frame
            self._tabs = TAB_TITLES
        except Exception:
            self.renderer = None

    @property
    def active(self) -> bool:
        return self.renderer is not None

    def show(self, stage: str, spinner: int = 0) -> None:
        self._stage = stage
        if not self.active:
            return
        dots = "." * (spinner % 4)
        frame = self._frame_cls(
            title="TrimCraft", tabs=self._tabs, active_tab=0,
            rows=[f"{stage}{dots}"],
            selected=0,
            big_text="TRIMCRAFT",
            footer="Starting Minecraft - please wait...",
            status="Handheld optimized edition")
        try:
            self.renderer.draw(frame)
        except Exception:
            pass

    def wait_minimum(self) -> None:
        """Keep the splash up at least min_seconds (with a spinner),
        so the transition to the game window doesn't feel abrupt."""
        if not self.active:
            return
        i = 0
        while time.monotonic() - self._t0 < self._min:
            self.show(self._stage, spinner=i)
            i += 1
            time.sleep(0.35)

    def close(self) -> None:
        if self.active:
            try:
                self.renderer.close()
            except Exception:
                pass
            self.renderer = None

    def __enter__(self):
        if self.active:
            self.show(self._stage)
        return self

    def __exit__(self, *exc):
        self.close()
        return False
