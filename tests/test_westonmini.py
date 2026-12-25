"""MiniWeston (westonwrap replacement) pure-logic tests."""
import unittest
from pathlib import Path

from launcher.westonmini import MiniWeston, gllib_for


class TestGllibFor(unittest.TestCase):
    def test_core4es_paths(self):
        path, preload, gl4es = gllib_for(Path("/tmp/weston"),
                                         "crusty_glx_core4es")
        self.assertIn("core4es_glxpass/", path)
        self.assertTrue(path.index("core4es_glxpass") <
                        path.index("crusty_glx/"))
        self.assertTrue(preload.endswith("crusty_glx/libcrusty.so"))
        self.assertEqual(gl4es, "1")

    def test_gl4es_paths(self):
        path, preload, gl4es = gllib_for(Path("/tmp/weston"),
                                         "crusty_glx_gl4es")
        self.assertIn("gl4es_glxpass/", path)
        self.assertEqual(gl4es, "1")

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            gllib_for(Path("/tmp/weston"), "llvmpipe")


class TestAppEnv(unittest.TestCase):
    def test_app_env_composition(self):
        mini = MiniWeston("/tmp/weston", "crusty_glx_core4es")
        env = mini.app_env({"WRAPPED_LIBRARY_PATH": "/home/libs/x11:/home/libs",
                            "WAYLAND_DISPLAY": ""})
        self.assertEqual(env["DISPLAY"], ":0")
        self.assertEqual(env["CRUSTY_WLMODE"], "0")
        self.assertEqual(env["CRUSTY_WLDISP"], "wayland-5")
        self.assertEqual(env["CRUSTY_GL4ES"], "1")
        self.assertEqual(env["XDG_SESSION_TYPE"], "x11")
        self.assertIn("core4es_glxpass", env["LD_LIBRARY_PATH"])
        self.assertIn("/home/libs/x11", env["LD_LIBRARY_PATH"])
        self.assertIn("libcrusty.so", env["LD_PRELOAD"])
        self.assertEqual(env["WAYLAND_DISPLAY"], "")


if __name__ == "__main__":
    unittest.main()
