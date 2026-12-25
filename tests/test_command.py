import unittest

from launcher.command import (LaunchOptions, build_command, offline_profile,
                              offline_uuid, suggested_graphics_backend)
from launcher.models import PlatformInfo, Version, resolve_version_from_dicts
from tests.helpers import load_fixture

ARM64 = PlatformInfo(os_name="linux", arch="arm64")


def legacy_version():
    by_id = {"9.9.9-testparent": load_fixture("parent.json"),
             "9.9.9-testparent-forge": load_fixture("child.json")}
    return resolve_version_from_dicts("9.9.9-testparent-forge", by_id)


def modern_version():
    return Version.from_dict(load_fixture("modern.json"))


class TestOfflineAuth(unittest.TestCase):
    def test_uuid_deterministic_and_version3(self):
        u1, u2 = offline_uuid("TriMesh"), offline_uuid("TriMesh")
        self.assertEqual(u1, u2)
        self.assertEqual(u1[14], "3")  # version nibble
        self.assertNotEqual(u1, offline_uuid("Other"))

    def test_offline_profile(self):
        p = offline_profile("TriMesh")
        self.assertEqual(p.user_type, "offline")
        self.assertEqual(p.access_token, "offline")
        self.assertEqual(p.uuid, offline_uuid("TriMesh"))


class TestLegacyCommand(unittest.TestCase):
    def test_legacy_argv(self):
        plan = build_command(legacy_version(), LaunchOptions(
            java_exe="/opt/jre8/bin/java", game_dir="/tmp/game",
            cache_root="/tmp/cache", auth=offline_profile("TriMesh"),
            width=854, height=480, jvm_profile="maxfps"), ARM64)
        argv = plan.argv
        self.assertEqual(argv[0], "/opt/jre8/bin/java")
        self.assertIn("-Xmx384M", argv)                 # 1GB profile heap
        self.assertIn("-XX:+UseSerialGC", argv)
        self.assertTrue(any(a.startswith("-Djava.library.path=") for a in argv))
        self.assertIn("net.minecraft.launchwrapper.Launch", argv)
        self.assertEqual(argv[argv.index("--username") + 1], "TriMesh")
        self.assertEqual(argv[argv.index("--uuid") + 1],
                         offline_uuid("TriMesh"))
        self.assertEqual(argv[argv.index("--accessToken") + 1], "offline")
        self.assertEqual(argv[argv.index("--width") + 1], "854")
        self.assertEqual(argv[argv.index("--assetIndex") + 1], "9")
        # no unresolved placeholders
        self.assertFalse(any("${" in a for a in argv))
        # classpath: plain + forge + client jar; natives/window libs excluded
        cp = argv[argv.index("-cp") + 1]
        self.assertIn("plainlib-1.0.jar", cp)
        self.assertIn("forge-9.9.9.jar", cp)
        self.assertIn("9.9.9-testparent-forge.jar", cp)
        self.assertNotIn("winonly", cp)
        self.assertNotIn("lwjgl-platform", cp)
        self.assertEqual(plan.cwd, "/tmp/game")


class TestModernCommand(unittest.TestCase):
    def test_modern_argv_rules_and_placeholders(self):
        plan = build_command(modern_version(), LaunchOptions(
            java_exe="/opt/jre25/bin/java", game_dir="/tmp/game2",
            cache_root="/tmp/cache2", auth=offline_profile("TriMesh"),
            width=854, height=480), ARM64)
        argv = plan.argv
        self.assertIn("-Dminecraft.launcher.brand=TrimCraft", argv)
        self.assertNotIn("-XX:HeapDumpPath=winonly", argv)   # windows rule
        self.assertNotIn("-Xss1M", argv)                     # x86 arch rule
        self.assertIn("net.minecraft.client.main.Main", argv)
        self.assertNotIn("--demo", argv)                     # feature false
        self.assertFalse(any("${" in a for a in argv))
        cp = argv[argv.index("-cp") + 1]
        self.assertIn("modernlib-3.0.jar", cp)
        self.assertIn("lwjgl-3.4.0.jar", cp)
        # Modern standalone natives JARs belong ON the classpath (LWJGL
        # self-extracts); regression: excluding them crashed 26.4.1 at
        # Library init ("Failed to locate library: liblwjgl.so").
        self.assertIn("natives-linux", cp)
        self.assertEqual(argv[argv.index("--username") + 1], "TriMesh")

    def test_feature_rule_included_when_enabled(self):
        plan = build_command(modern_version(), LaunchOptions(
            features={"is_demo_user": True}), ARM64)
        self.assertIn("--demo", plan.argv)


class TestGraphicsBackendSuggestion(unittest.TestCase):
    def test_suggestions(self):
        self.assertEqual(suggested_graphics_backend("26.4.1"),
                         "crusty_glx_core4es")
        self.assertEqual(suggested_graphics_backend("1.12.2"),
                         "crusty_glx_gl4es")
        self.assertEqual(suggested_graphics_backend("1.20.1"),
                         "crusty_glx_core4es")


if __name__ == "__main__":
    unittest.main()
