import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from launcher.optimizer import (OptimizeOptions, apply_profile,
                                initialize_options, jvm_profile,
                                min_simulation_distance, profile_options,
                                read_options, validate_options)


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
            self.assertIn("-Xms128M", args)
            self.assertIn("-Xmx384M", args)
            self.assertIn("-XX:+UseSerialGC", args)

    def test_java_25_tuning_does_not_break_older_runtimes(self):
        for major in (8, 17, 21, 24):
            args = jvm_profile("trimui", java_major=major).jvm_args()
            self.assertNotIn("-XX:+UseCompactObjectHeaders", args)
            self.assertIn("-Xmx384M", args)
        self.assertIn("-XX:+UseCompactObjectHeaders",
                      jvm_profile("trimui", java_major=25).jvm_args())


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
            self.assertEqual(kv["forceUnicodeFont"], "false")
            self.assertEqual(kv["preferredGraphicsBackend"], '"opengl"')
            self.assertEqual(kv["menuBackgroundBlurriness"], "0")
            self.assertEqual(kv["renderDistance"], "2")
            self.assertEqual(kv["simulationDistance"], "5")
            self.assertEqual(kv["maxFps"], "30")
            self.assertEqual(kv["mipmapLevels"], "0")
            self.assertEqual(kv["renderClouds"], '"false"')
            self.assertEqual(kv["particles"], "2")
            self.assertEqual(kv["glDebugVerbosity"], "0")
            text = (game / "options.txt").read_text(encoding="utf-8")
            self.assertIn("customKey:keepme", text)


class TestInitializeOptions(unittest.TestCase):
    def test_modern_defaults_use_client_data_version_and_preserve_user_options(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / "game"
            jar = Path(td) / "client.jar"
            with ZipFile(jar, "w") as fixture:
                fixture.writestr("version.json", '{"world_version":10001}')
            self.assertTrue(initialize_options(game, "balanced", "26.4.1", client_jar=jar))
            path = game / "options.txt"
            kv = read_options(path)
            self.assertEqual(kv["version"], "10001")
            self.assertEqual(kv["maxFps"], "30")
            self.assertEqual(kv["simulationDistance"], "5")
            self.assertEqual(kv["entityDistanceScaling"], "0.5")
            self.assertEqual(kv["graphicsPreset"], '"custom"')
            self.assertEqual(kv["preferredGraphicsBackend"], '"opengl"')
            original = b"# User options\r\nrenderDistance:9\r\n"
            path.write_bytes(original)
            self.assertFalse(initialize_options(game, "quality", "26.4.1", client_jar=jar))
            self.assertEqual(path.read_bytes(), original)

    def test_legacy_defaults_match_forge_options_format(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(initialize_options(td, "trimui", "1.12.2-Forge"))
            kv = read_options(Path(td) / "options.txt")
            self.assertEqual(kv["version"], "1343")
            self.assertEqual(kv["fancyGraphics"], "false")
            self.assertEqual(kv["ao"], "0")
            self.assertEqual(kv["renderClouds"], "false")
            self.assertNotIn("simulationDistance", kv)


if __name__ == "__main__":
    unittest.main()
