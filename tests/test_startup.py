import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from launcher.startup import StartupWindow


class TestStartupWindow(unittest.TestCase):
    def test_waits_for_current_log_and_releases_window(self):
        with tempfile.TemporaryDirectory() as td, patch("launcher.startup.time.monotonic") as clock:
            clock.return_value = 10
            log = Path(td) / "latest.log"
            log.write_text("Reloading ResourceManager: vanilla")
            x11 = Mock()
            x11.XDisplayWidth.return_value = 1280
            x11.XDisplayHeight.return_value = 720
            x11.XCreateSimpleWindow.return_value = 42
            splash = StartupWindow(x11, 1, log)
            splash.tick()
            self.assertEqual(splash.window, 42)
            log.write_text("Datafixer Bootstrap")
            clock.return_value = 12
            splash.tick()
            self.assertEqual(splash.label, "PREPARING GAME DATA")
            log.write_text("Reloading ResourceManager: vanilla, vanilla")
            clock.return_value = 14
            splash.tick()
            splash.close()
            x11.XDestroyWindow.assert_called_once_with(1, 42)

    def test_unknown_glyphs_and_digits_do_not_crash(self):
        with tempfile.TemporaryDirectory() as td, patch("launcher.startup.time.monotonic") as clock:
            clock.return_value = 10
            log = Path(td) / "latest.log"
            log.write_text("boot")
            x11 = Mock()
            x11.XDisplayWidth.return_value = 1280
            x11.XDisplayHeight.return_value = 720
            x11.XCreateSimpleWindow.return_value = 42
            splash = StartupWindow(x11, 1, log)
            splash.label = "LOADING 42% ~OK~"  # '~' has no glyph; digits/% do
            splash.draw(1.0)
            splash.close()

    def test_tick_swallows_x11_errors(self):
        with tempfile.TemporaryDirectory() as td, patch("launcher.startup.time.monotonic") as clock:
            clock.return_value = 10
            log = Path(td) / "latest.log"
            log.write_text("boot")
            x11 = Mock()
            x11.XDisplayWidth.return_value = 1280
            x11.XDisplayHeight.return_value = 720
            x11.XCreateSimpleWindow.return_value = 42
            splash = StartupWindow(x11, 1, log)
            x11.XFillRectangles.side_effect = RuntimeError("x gone")
            splash.tick()  # must not raise
            self.assertIsNone(splash.window)
