"""Device-integration regressions: trimui JVM profile, cached resolve,
Core4ES bind target, westonwrap launch argv shape."""
import json
import tempfile
import unittest
from pathlib import Path

from launcher.bootstrap import TrimCraftPaths, build_bootstrap_plan
from launcher.models import resolve_version_cached
from launcher.optimizer import jvm_profile


class TestTrimuiProfile(unittest.TestCase):
    def test_trimui_args(self):
        args = jvm_profile("trimui").jvm_args()
        self.assertIn("-Xmx448M", args)
        self.assertIn("-Xms256M", args)
        self.assertIn("-XX:+UseSerialGC", args)
        self.assertIn("-XX:MaxMetaspaceSize=128M", args)
        self.assertIn("-Xss512k", args)


class TestCachedResolve(unittest.TestCase):
    def test_cached_inheritance(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "cache" / "versions"
            for vid, parent in (("1.0-parent", None), ("1.0-child", "1.0-parent")):
                d = root / vid
                d.mkdir(parents=True)
                doc = {"id": vid, "type": "release",
                       "mainClass": "net.minecraft.client.main.Main",
                       "libraries": [], "arguments": {"game": [], "jvm": []},
                       "javaVersion": {"component": "java-runtime-epsilon",
                                       "majorVersion": 25}}
                if parent:
                    doc["inheritsFrom"] = parent
                (d / f"{vid}.json").write_text(json.dumps(doc))
            ver = resolve_version_cached(Path(td) / "cache", "1.0-child")
            self.assertEqual(ver.id, "1.0-child")
            self.assertEqual(ver.java_major, 25)


class TestCore4esPlan(unittest.TestCase):
    def test_bind_target_and_env(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "libs").mkdir(parents=True)
            (home / "libs" / "weston_pkg_0.2.squashfs").write_bytes(b"x")
            (home / "libs" / "libGL_core4es.so").write_bytes(b"x")
            paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": str(home)},
                                           candidates=[])
            plan = build_bootstrap_plan(paths, backend="crusty_glx_core4es",
                                        env={})
            bind = [m for m in plan.mounts if "--bind" in m.argv]
            self.assertEqual(len(bind), 1)
            self.assertTrue(bind[0].argv[-1].endswith(
                "lib_aarch64/graphics/core4es_glxpass/libGL.so"))
            self.assertIn("core4es_glxpass", bind[0].argv[-1])
            self.assertEqual(plan.env["CRUSTY_SHOW_CURSOR"], "1")
            self.assertIn("libs/x11", plan.env["WRAPPED_LIBRARY_PATH"])


if __name__ == "__main__":
    unittest.main()
