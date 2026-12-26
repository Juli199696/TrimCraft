"""Device-integration regressions: trimui JVM profile, cached resolve,
Core4ES bind target, westonwrap launch argv shape."""
import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from launcher.bootstrap import (Bootstrap, BootstrapPlan, MountStep,
                                TrimCraftPaths, build_bootstrap_plan)
from launcher.instances import create_instance
from launcher.run import build_launch
from launcher.models import resolve_version_cached
from launcher.optimizer import jvm_profile
from launcher.ui import HeadlessTextRenderer, JavaScreen, TrimCraftApp


class TestTrimuiProfile(unittest.TestCase):
    def test_trimui_args(self):
        args = jvm_profile("trimui").jvm_args()
        self.assertIn("-Xmx448M", args)
        self.assertIn("-Xms256M", args)
        self.assertIn("-XX:+UseSerialGC", args)
        self.assertIn("-XX:MaxMetaspaceSize=256M", args)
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


class TestLaunchRegression(unittest.TestCase):
    def test_ui_passes_download_paths_to_play(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "launcher"
            cache = Path(td) / "shared-cache"
            paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": str(home),
                                               "TRIMCRAFT_CACHE": str(cache)})
            handoff = []
            app = TrimCraftApp(HeadlessTextRenderer(), runtime_paths=paths,
                               exec_fn=lambda _prog, _args, env: handoff.append(env))
            app.launch_instance("test", "Test")
            self.assertEqual(handoff[0]["TRIMCRAFT_HOME"], str(home))
            self.assertEqual(handoff[0]["TRIMCRAFT_CACHE"], str(cache))

    def test_play_offline_reuses_download_cache_and_names_missing_client(self):
        with tempfile.TemporaryDirectory() as td:
            paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": td})
            version = "test-modern"
            inst = create_instance(paths.home, "test", version)
            folder = paths.cache / "versions" / version
            folder.mkdir(parents=True)
            (folder / f"{version}.json").write_text(json.dumps({
                "id": version, "mainClass": "example.Main", "arguments": {"game": []},
                "downloads": {"client": {"url": "https://example.invalid/client.jar", "size": 3}},
                "javaVersion": {"majorVersion": 21},
            }))
            paths.weston_squashfs = paths.home / "weston.squashfs"
            paths.weston_squashfs.touch()
            java = paths.runtimes / "jre21" / "bin" / "java"
            java.parent.mkdir(parents=True)
            java.touch(mode=0o755)
            scripts = paths.home / "scripts"
            scripts.mkdir()
            (scripts / "run26.sh").touch()

            jar = folder / f"{version}.jar"
            with patch("urllib.request.urlopen", side_effect=AssertionError("Play used network")):
                with self.assertRaisesRegex(RuntimeError, r"Missing test-modern\.jar"):
                    build_launch(paths, inst.name, preflight=True)
                jar.write_bytes(b"jar")
                _, argv, cwd = build_launch(paths, inst.name, preflight=True)
                self.assertIn(str(jar), shlex.split(" ".join(argv[5:])))
                self.assertEqual(Path(cwd), paths.instances / inst.name)

    def test_partial_mount_failure_cleans_up(self):
        plan = BootstrapPlan(paths=TrimCraftPaths.resolve(), mounts=[
            MountStep(["first"], ["undo-first"]),
            MountStep(["second"], ["undo-second"]),
        ])
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            if argv == ["second"]:
                raise subprocess.CalledProcessError(1, argv)

        with self.assertRaises(subprocess.CalledProcessError):
            Bootstrap(plan, runner=runner).launch(["game"])
        self.assertEqual(calls, [["first"], ["second"], ["undo-first"]])

    def test_launch_uses_hardware_profile_and_preserves_weston_arguments(self):
        with tempfile.TemporaryDirectory(prefix="trimcraft install ") as td:
            paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": td})
            inst = create_instance(paths.home, "test", "1.12.2")
            version_dir = paths.cache / "versions" / inst.mc_version
            version_dir.mkdir(parents=True)
            (version_dir / "1.12.2.json").write_text(json.dumps({
                "id": "1.12.2", "mainClass": "example.Main",
                "minecraftArguments": "--gameDirectory ${game_directory}",
            }))
            with patch.dict("os.environ", {}, clear=True):
                _, argv, cwd = build_launch(paths, inst.name)
            self.assertEqual(argv[4], "crusty_glx_gl4es")
            decoded = shlex.split(" ".join(argv[5:]))
            self.assertEqual(decoded[decoded.index("--gameDirectory") + 1], inst.game_dir)
            self.assertEqual(Path(cwd), paths.instances / inst.name)
            self.assertFalse((Path(inst.game_dir) / "options.txt").exists())


class TestJavaTab(unittest.TestCase):
    def test_downloads_selected_missing_runtime_and_refreshes(self):
        with tempfile.TemporaryDirectory() as td:
            paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": td})
            screen = JavaScreen(paths)
            screen.selected = next(i for i, (major, _) in enumerate(screen.runtimes) if major == 21)
            exe = paths.runtimes / "jre21" / "bin" / "java"

            def install(major, root, *, progress):
                self.assertEqual(major, 21)
                self.assertEqual(root, paths.runtimes)
                progress("Downloading Java 21...", 0.5)
                exe.parent.mkdir(parents=True)
                exe.touch(mode=0o755)
                return exe

            self.assertEqual(screen.hints()["confirm"], "Download")
            with patch("launcher.java_manager.install_runtime", side_effect=install) as installer:
                screen.activate(None)
                screen._thread.join(timeout=5)
                screen.tick()
                screen.activate(None)
                installer.assert_called_once()
            self.assertEqual(screen.hints()["confirm"], "Location")
            self.assertEqual(screen.status, str(exe))


if __name__ == "__main__":
    unittest.main()
