import unittest

from launcher.models import (Manifest, PlatformInfo, Version,
                             resolve_version_from_dicts, rules_allow)
from tests.helpers import load_fixture

LINUX_ARM64 = PlatformInfo(os_name="linux", arch="arm64")
LINUX_X86 = PlatformInfo(os_name="linux", arch="x86_64")
WINDOWS = PlatformInfo(os_name="windows", arch="x86_64")
OSX = PlatformInfo(os_name="osx", arch="arm64")


def merged():
    by_id = {
        "9.9.9-testparent": load_fixture("parent.json"),
        "9.9.9-testparent-forge": load_fixture("child.json"),
    }
    return resolve_version_from_dicts("9.9.9-testparent-forge", by_id)


class TestRules(unittest.TestCase):
    def test_no_rules_allow(self):
        self.assertTrue(rules_allow([], LINUX_ARM64))

    def test_last_match_wins(self):
        rules = [{"action": "allow"},
                 {"action": "disallow", "os": {"name": "osx"}}]
        self.assertTrue(rules_allow(rules, LINUX_ARM64))
        self.assertFalse(rules_allow(rules, OSX))

    def test_os_and_arch(self):
        rules = [{"action": "allow", "os": {"name": "linux", "arch": "x86"}}]
        self.assertFalse(rules_allow(rules, LINUX_ARM64))
        self.assertTrue(rules_allow(
            rules, PlatformInfo(os_name="linux", arch="x86")))

    def test_features(self):
        rules = [{"action": "allow",
                  "features": {"is_demo_user": True}}]
        self.assertTrue(rules_allow(rules, LINUX_ARM64,
                                    {"is_demo_user": True}))
        self.assertFalse(rules_allow(rules, LINUX_ARM64, {}))


class TestManifest(unittest.TestCase):
    def test_find_and_latest(self):
        man = Manifest.from_dict(load_fixture("manifest.json"))
        self.assertEqual(man.latest["release"], "26.9.9-testmodern")
        self.assertEqual(man.find("9.9.9-testparent")["id"],
                         "9.9.9-testparent")
        self.assertIsNone(man.find("does-not-exist"))


class TestInheritance(unittest.TestCase):
    def test_child_overrides_and_extends(self):
        ver = merged()
        self.assertEqual(ver.id, "9.9.9-testparent-forge")
        self.assertEqual(ver.main_class, "net.minecraft.launchwrapper.Launch")
        self.assertEqual(ver.java_major, 8)
        names = {l.name: l for l in ver.libraries}
        # child replaces parent's oldlib 1.0 with 2.0, keeps plainlib, adds forge
        self.assertIn("org.example:oldlib:2.0", names)
        self.assertNotIn("org.example:oldlib:1.0", names)
        self.assertIn("com.example:plainlib:1.0", names)
        self.assertIn("net.minecraftforge:forge:9.9.9", names)
        # inherited downloads / assets / legacy arguments
        self.assertIn("client", ver.downloads)
        self.assertEqual(ver.asset_index_id, "9")
        self.assertIn("${auth_player_name}", ver.minecraft_arguments)
        self.assertIsNone(ver.inherits_from)

    def test_allowed_libraries_filters_by_os(self):
        ver = merged()
        allowed = {l.name for l in ver.allowed_libraries(LINUX_ARM64)}
        self.assertNotIn("org.example:winonly:1.0", allowed)
        allowed_win = {l.name for l in ver.allowed_libraries(WINDOWS)}
        self.assertIn("org.example:winonly:1.0", allowed_win)

    def test_maven_path(self):
        ver = Version.from_dict(load_fixture("parent.json"))
        lib = [l for l in ver.libraries if l.artifact == "plainlib"][0]
        self.assertEqual(lib.maven_path(),
                         "com/example/plainlib/1.0/plainlib-1.0.jar")
        self.assertEqual(lib.maven_path("natives-linux"),
                         "com/example/plainlib/1.0/plainlib-1.0-natives-linux.jar")

    def test_cycle_rejected(self):
        by_id = {
            "a": {"id": "a", "inheritsFrom": "b", "libraries": []},
            "b": {"id": "b", "inheritsFrom": "a", "libraries": []},
        }
        with self.assertRaises(ValueError):
            resolve_version_from_dicts("a", by_id)


if __name__ == "__main__":
    unittest.main()
