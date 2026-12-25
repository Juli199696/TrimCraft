import tempfile
import unittest
from pathlib import Path

from launcher.optimizer import (OptimizeOptions, apply_profile,
                                jvm_profile, min_simulation_distance,
                                profile_options, validate_options)


class TestSimulationDistanceFloor(unittest.TestCase):
    def test_min_5_for_modern(self):
        self.assertEqual(min_simulation_distance("26.4.1"), 5)
        self.assertEqual(min_simulation_distance("1.20.1"), 5)
        self.assertEqual(min_simulation_distance("1.18.2"), 5)
        self.assertEqual(min_simulation_distance("1.12.2"), 2)

    def test_profiles_respect_floor(self):
        for ver in ("26.4.1", "1.20.1", "1.12.2"):
            for prof in ("maxfps", "balanced", "quality"):
                opts = profile_options(prof, ver)
                self.assertGreaterEqual(opts.simulation_distance, 5)

    def test_below_floor_rejected_for_26x(self):
        with self.assertRaises(ValueError):
            validate_options(OptimizeOptions(simulation_distance=2), "26.4.1")
        with self.assertRaises(ValueError):
            validate_options(OptimizeOptions(simulation_distance=4), "1.20.1")

    def test_range_validation(self):
        for bad in (OptimizeOptions(render_distance=99),
                    OptimizeOptions(max_fps=5),
                    OptimizeOptions(mipmap_levels=9),
                    OptimizeOptions(clouds="sometimes"),
                    OptimizeOptions(particles=7)):
            with self.assertRaises(ValueError):
                validate_options(bad, "26.4.1")

    def test_unknown_profile(self):
        with self.assertRaises(ValueError):
            profile_options("ultra", "26.4.1")


class TestJvmProfile(unittest.TestCase):
    def test_heap_384_serial(self):
        for prof in ("maxfps", "balanced"):
            args = jvm_profile(prof).jvm_args()
            self.assertIn("-Xmx384M", args)
            self.assertIn("-XX:+UseSerialGC", args)


class TestApplyProfile(unittest.TestCase):
    def test_writes_and_preserves_unknown_keys(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "options.txt").write_text(
                "fullscreen:true\ncustomKey:keepme\nrenderDistance:12\n",
                encoding="utf-8")
            kv = apply_profile(game, "maxfps", "26.4.1")
            self.assertEqual(kv["customKey"], "keepme")
            self.assertEqual(kv["fullscreen"], "true")
            self.assertEqual(kv["renderDistance"], "4")
            self.assertEqual(kv["simulationDistance"], "5")
            self.assertEqual(kv["maxFps"], "30")
            self.assertEqual(kv["mipmapLevels"], "0")
            self.assertEqual(kv["clouds"], "off")
            self.assertEqual(kv["particles"], "2")
            self.assertEqual(kv["glDebugVerbosity"], "0")
            text = (game / "options.txt").read_text(encoding="utf-8")
            self.assertIn("customKey:keepme", text)


if __name__ == "__main__":
    unittest.main()
