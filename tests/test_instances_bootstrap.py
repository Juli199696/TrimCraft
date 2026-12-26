import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from launcher import bootstrap as boot
from launcher.instances import (create_instance, list_instances,
                                load_instance)


class TestGameControls(unittest.TestCase):
    def test_mu_os_stick_orientation(self):
        from launcher.controller import TRIMUI_SDL_MAPPING
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            for name in ("libs/gptokeyb2", "controls/minecraft.gptk"):
                (home / name).parent.mkdir()
                (home / name).touch()
            paths = boot.TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": td}, candidates=[])
            legacy = TRIMUI_SDL_MAPPING.replace("lefty:a1,", "lefty:a1~,")
            for setting in ("", "other,pad,lefty:a1~,\n" + legacy):
                with patch.dict("os.environ", SDL_GAMECONTROLLERCONFIG=setting):
                    helper = boot._gptokeyb_prelaunch(paths)
                lines = helper.env["SDL_GAMECONTROLLERCONFIG"].splitlines()
                self.assertIn("leftx:a0,lefty:a1,rightx:a2,righty:a3,", lines[-1])
                if setting:
                    self.assertEqual(lines[0], "other,pad,lefty:a1~,")


class TestInstances(unittest.TestCase):
    def test_create_and_load(self):
        with tempfile.TemporaryDirectory() as td:
            inst = create_instance(td, "mc112", "1.12.2", loader="forge",
                                   loader_version="1.12.2-14.23.5.2864",
                                   jvm_profile="maxfps", width=854, height=480)
            game = Path(inst.game_dir)
            self.assertTrue((game / "saves").is_dir())
            self.assertTrue((game / "mods").is_dir())
            loaded = load_instance(td, "mc112")
            self.assertEqual(loaded.mc_version, "1.12.2")
            self.assertEqual(loaded.loader, "forge")
            self.assertEqual(loaded.jvm_profile, "maxfps")
            self.assertEqual(list_instances(td), ["mc112"])

    def test_bad_loader_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                create_instance(td, "x", "1.12.2", loader="optifine")


class TestBootstrapDetection(unittest.TestCase):
    """Native muOS app: fully self-contained, no external sourcing."""
    def test_env_home_wins(self):
        self.assertEqual(boot.detect_home({"TRIMCRAFT_HOME": "/opt/trimcraft"}),
                         Path("/opt/trimcraft"))

    def test_existing_candidate_wins(self):
        with tempfile.TemporaryDirectory() as td:
            cand = Path(td) / "mnt" / "TrimCraft"
            cand.mkdir(parents=True)
            # /opt/trimcraft does not exist on host -> next candidate used
            self.assertEqual(
                boot.detect_home({}, candidates=[str(Path(td) / "nope"), str(cand)]),
                cand)

    def test_fallback_when_nothing_exists(self):
        fb = Path("/tmp/nowhere-trimcraft/home")
        self.assertEqual(boot.detect_home({}, candidates=["/nope-surely"], fallback=fb), fb)

    def test_paths_resolve_from_fake_tree(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "TrimCraft"
            (home / "libs").mkdir(parents=True)
            squashfs = home / "libs" / boot.WESTON_SQUASHFS_NAME
            squashfs.write_bytes(b"fake-squashfs")
            paths = boot.TrimCraftPaths.resolve(
                env={"TRIMCRAFT_HOME": str(home)}, candidates=[])
            self.assertEqual(paths.home, home)
            self.assertEqual(paths.cache, home / "cache")
            self.assertEqual(paths.runtimes, home / "runtimes")
            self.assertEqual(paths.weston_squashfs, squashfs)
            # env override for cache
            paths2 = boot.TrimCraftPaths.resolve(
                env={"TRIMCRAFT_HOME": str(home),
                     "TRIMCRAFT_CACHE": "/opt/trimcraft/cache"}, candidates=[])
            self.assertEqual(paths2.cache, Path("/opt/trimcraft/cache"))

    def test_weston_found_only_when_bundled(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            (home / "libs").mkdir(parents=True)
            paths = boot.TrimCraftPaths.resolve(
                env={"TRIMCRAFT_HOME": str(home)}, candidates=[])
            # no bundled copy -> not found (self-contained: no external fallback)
            self.assertIsNone(boot.find_weston_squashfs(paths))
            bundled = home / "libs" / boot.WESTON_SQUASHFS_NAME
            bundled.write_bytes(b"bundled")
            self.assertEqual(boot.find_weston_squashfs(paths), bundled)

    def test_config_file_parsed(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "trimcraft.conf").write_text(
                "# comment\nTRIMCRAFT_SDL_VIDEODRIVER=x11\n", encoding="utf-8")
            self.assertEqual(boot.parse_config_file(home / "trimcraft.conf")
                             ["TRIMCRAFT_SDL_VIDEODRIVER"], "x11")


class TestBootstrapPlan(unittest.TestCase):
    def _fake_home(self, td):
        home = Path(td) / "TrimCraft"
        libs = home / "libs"
        libs.mkdir(parents=True)
        (libs / boot.WESTON_SQUASHFS_NAME).write_bytes(b"x")
        (libs / "libGL_core4es.so").write_bytes(b"fake-gl")
        return home

    def test_plan_mounts_and_env(self):
        with tempfile.TemporaryDirectory() as td:
            home = self._fake_home(td)
            mount = Path(td) / "weston-mnt"
            paths = boot.TrimCraftPaths.resolve(
                env={"TRIMCRAFT_HOME": str(home),
                     "TRIMCRAFT_WESTON_MOUNT": str(mount)}, candidates=[])
            plan = boot.build_bootstrap_plan(paths, backend="crusty_glx_core4es",
                                             env={})
            mount_steps = [m for m in plan.mounts if m.argv[:1] == ["mount"]]
            self.assertEqual(len(mount_steps), 2)
            self.assertEqual(mount_steps[0].argv[:2], ["mount", "-o"])
            self.assertIn("loop,ro", mount_steps[0].argv)
            self.assertEqual(mount_steps[1].argv[:3],
                             ["mount", "--bind", str(home / "libs" / "libGL_core4es.so")])
            self.assertNotIn("SDL_VIDEODRIVER", plan.env,
                             )  # must not force wayland (crashes SDL3)
            self.assertEqual(plan.env["TRIMCRAFT_GRAPHICS_BACKEND"],
                             "crusty_glx_core4es")
            self.assertEqual(plan.warnings, [])

    def test_plan_without_squashfs_warns(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            paths = boot.TrimCraftPaths.resolve(
                env={"TRIMCRAFT_HOME": str(home)}, candidates=[])
            paths.weston_squashfs = None
            plan = boot.build_bootstrap_plan(
                paths, backend="", env={})
            # legacy fallback file does not exist on host either
            self.assertTrue(plan.warnings)

    def test_cleanup_reverse_order_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            home = self._fake_home(td)
            mount = Path(td) / "weston-mnt"
            paths = boot.TrimCraftPaths.resolve(
                env={"TRIMCRAFT_HOME": str(home),
                     "TRIMCRAFT_WESTON_MOUNT": str(mount)}, candidates=[])
            plan = boot.build_bootstrap_plan(paths, backend="crusty_glx_core4es",
                                             env={})
            calls = []
            def runner(argv, **kw):
                calls.append(list(argv))
                return None
            b = boot.Bootstrap(plan, runner=runner)
            b.mount_all()
            b.cleanup()
            b.cleanup()  # idempotent
            self.assertEqual(len(calls), 6)  # sshd-step + clear-step + 2 mounts + 2 unmounts
            # libGL bind unmounted before squashfs
            mount_calls = [c for c in calls if c[:1] == ["umount"]]
            self.assertIn("libGL.so", mount_calls[0][-1])
            self.assertEqual(mount_calls[1], ["umount", str(mount)])


if __name__ == "__main__":
    unittest.main()
