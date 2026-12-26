import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from launcher.ui import SettingsScreen


class StickSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = SimpleNamespace(home=Path(tmp.name))
        self.mapping = self.paths.home / "controls/minecraft.gptk"
        self.mapping.parent.mkdir()
        original = Path(__file__).resolve().parents[1] / "controls/minecraft.gptk"
        self.mapping.write_bytes(original.read_bytes())
        self.screen = SettingsScreen(self.paths)

    def test_save_reload_and_reset(self):
        original = self.mapping.read_bytes()
        for action in ("right", "down", "left"):
            self.screen.on_action(action, None)
        reloaded = SettingsScreen(self.paths)
        self.assertEqual(reloaded.sticks, [6, 19])
        text = self.mapping.read_text()
        self.assertIn("deadzone_scale = 6", text)
        for axis in "xy":
            self.assertIn(f"deadzone_{axis} = 6226", text)
        for action in ("context", "down", "context"):
            reloaded.on_action(action, None)
        self.assertEqual(self.mapping.read_bytes(), original)

    def test_limits_and_existing_toggles(self):
        for action in ["left"] * 8 + ["down"] + ["right"] * 25:
            self.screen.on_action(action, None)
        self.assertEqual(SettingsScreen(self.paths).sticks, [2, 40])
        self.screen.on_action("down", None)
        self.screen.on_action("confirm", None)
        self.assertIn("Music OFF", self.screen.rows()[2])

    def test_incomplete_mapping_untouched(self):
        self.mapping.write_text("[config]\n[controls]\ndeadzone_scale = 3\n")
        self.screen.on_action("right", None)
        self.assertIn("Could not save", self.screen.status)
        self.assertEqual(self.screen.sticks[0], 5)
        self.assertIn("deadzone_scale = 3", self.mapping.read_text())
