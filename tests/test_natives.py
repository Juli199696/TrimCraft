import io
import unittest
import zipfile
from pathlib import Path
import tempfile

from launcher.models import PlatformInfo, Version
from launcher.natives import (elf_machine, extract_native_jar,
                              select_native_artifacts)
from tests.helpers import load_fixture

ARM64 = PlatformInfo(os_name="linux", arch="arm64")
X86 = PlatformInfo(os_name="linux", arch="x86_64")
WIN = PlatformInfo(os_name="windows", arch="x86_64")


def _lib(ver, artifact):
    return [l for l in ver.libraries if l.artifact == artifact][0]


class TestClassifierSelection(unittest.TestCase):
    def test_legacy_linux_x86_selected_on_x86(self):
        ver = Version.from_dict(load_fixture("parent.json"))
        lib = _lib(ver, "lwjgl-platform")
        sels = select_native_artifacts(lib, X86)
        self.assertEqual([s.classifier for s in sels], ["natives-linux"])
        self.assertTrue(sels[0].is_native)

    def test_legacy_linux_stripped_on_arm64(self):
        ver = Version.from_dict(load_fixture("parent.json"))
        lib = _lib(ver, "lwjgl-platform")
        sels = select_native_artifacts(lib, ARM64)
        self.assertEqual(len(sels), 1)
        self.assertFalse(sels[0].is_native)  # stripped, not usable
        self.assertTrue(any("stripped x86" in w for w in sels[0].warnings))

    def test_modern_standalone_native_linux_arm64(self):
        ver = Version.from_dict(load_fixture("modern.json"))
        natives = [l for l in ver.libraries if l.is_native_only()]
        sels = []
        for lib in natives:
            sels += select_native_artifacts(lib, ARM64)
        self.assertEqual([s.classifier for s in sels], ["natives-linux"])

    def test_arm64_skips_optional_jtracy_native(self):
        from launcher.command import build_command
        from launcher.downloader import plan_downloads

        ver = Version.from_dict({"id": "test", "libraries": [
            {"name": "com.mojang:jtracy:1.14.42",
             "downloads": {"artifact": {"url": "https://example.invalid/jtracy.jar"}}},
            {"name": "com.mojang:jtracy:1.14.42:natives-linux",
             "downloads": {"artifact": {"url": "https://example.invalid/native.jar"}}},
        ]})
        items = plan_downloads(ver, Path("cache"), ARM64)
        self.assertEqual([item.kind for item in items], ["library"])
        args = build_command(ver, plat=ARM64).argv
        classpath = args[args.index("-cp") + 1]
        self.assertIn("jtracy-1.14.42.jar", classpath)
        self.assertNotIn("jtracy-1.14.42-natives-linux.jar", classpath)
        self.assertEqual(len(plan_downloads(ver, Path("cache"), X86)), 2)

    def test_modern_windows_native_excluded_on_linux(self):
        ver = Version.from_dict(load_fixture("modern.json"))
        natives = [l for l in ver.libraries if l.is_native_only()]
        sels = []
        for lib in natives:
            sels += select_native_artifacts(lib, ARM64)
        self.assertNotIn("natives-windows", [s.classifier for s in sels])


class TestElfAndExtract(unittest.TestCase):
    def _elf(self, machine):
        # minimal ELF header: magic, class, data(1=LE), version, pad, type, machine
        return b"\x7fELF" + bytes([2, 1, 1]) + b"\x00" * 9 + \
            (2).to_bytes(2, "little") + machine.to_bytes(2, "little")

    def test_elf_machine(self):
        self.assertEqual(elf_machine(self._elf(183)), "arm64")
        self.assertEqual(elf_machine(self._elf(62)), "x86_64")
        self.assertIsNone(elf_machine(b"not an elf file........"))

    def test_local_lwjgl_override_used_by_both_arm64_install_and_launch(self):
        from launcher.command import LaunchOptions, build_command
        from launcher.downloader import Downloader, plan_downloads
        from launcher.install import check_native_jars

        ver = Version.from_dict({"id": "test", "libraries": [{
            "name": "org.lwjgl:lwjgl-freetype:3.4.3-mojang:natives-linux",
            "downloads": {"artifact": {"url": "https://example.invalid/x64.jar"}},
        }]})
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            original, = plan_downloads(ver, cache, ARM64)
            override = cache / "arm64-natives" / original.dest.relative_to(cache / "libraries")
            override.parent.mkdir(parents=True)
            with zipfile.ZipFile(override, "w") as jar:
                jar.writestr("linux/arm64/org/lwjgl/freetype/libfreetype.so", self._elf(183))

            items = plan_downloads(ver, cache, ARM64)
            self.assertEqual(items[0].dest, override)
            self.assertEqual(Downloader(cache).install(items).skipped, items)
            check_native_jars(items, ARM64)
            args = build_command(ver, LaunchOptions(cache_root=td), ARM64).argv
            classpath = args[args.index("-cp") + 1]
            self.assertIn(str(override), classpath)
            self.assertNotIn(str(original.dest), classpath)
            self.assertEqual(plan_downloads(ver, cache, X86), [original])

    def test_extract_strips_x86_so_on_arm64(self):
        with tempfile.TemporaryDirectory() as td:
            jar = Path(td) / "natives.jar"
            with zipfile.ZipFile(jar, "w") as zf:
                zf.writestr("libx86.so", self._elf(62) + b"x86-bytes")
                zf.writestr("libarm.so", self._elf(183) + b"arm-bytes")
                zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
            out = Path(td) / "natives"
            rep = extract_native_jar(jar, out, ignore=("META-INF/",),
                                     expected_arch="arm64")
            self.assertEqual(rep.extracted, ["libarm.so"])
            self.assertIn("libx86.so", rep.skipped)
            self.assertTrue(any("x86_64" in w for w in rep.warnings))
            self.assertTrue((out / "libarm.so").is_file())


if __name__ == "__main__":
    unittest.main()
