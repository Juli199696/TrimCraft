import tempfile
import unittest
from pathlib import Path

from launcher.downloader import (DownloadItem, Downloader, InsufficientSpaceError,
                                 check_space, file_is_valid, plan_downloads,
                                 sha1_bytes)
from launcher.models import PlatformInfo, Version
from tests.helpers import load_fixture

ARM64 = PlatformInfo(os_name="linux", arch="arm64")
PAYLOAD = b"fake-jar-bytes-for-trimcraft-tests"


class TestDownloader(unittest.TestCase):
    def test_download_verify_and_skip(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "lib.jar"
            item = DownloadItem("fake://lib.jar", dest,
                                sha1_bytes(PAYLOAD), len(PAYLOAD))
            dl = Downloader(td, opener=lambda url: PAYLOAD)
            self.assertTrue(dl.download_one(item))          # downloads
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertFalse(list(Path(td).glob("*.part")))  # atomic, no .part left
            self.assertFalse(dl.download_one(item))          # valid -> skipped

    def test_corrupt_file_redownloaded(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "lib.jar"
            dest.write_bytes(b"corrupt")
            item = DownloadItem("fake://lib.jar", dest,
                                sha1_bytes(PAYLOAD), len(PAYLOAD))
            dl = Downloader(td, opener=lambda url: PAYLOAD)
            self.assertTrue(dl.download_one(item))
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_hash_mismatch_retries_then_fails(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "lib.jar"
            item = DownloadItem("fake://lib.jar", dest,
                                sha1_bytes(b"expected"), 8)
            dl = Downloader(td, retries=2, opener=lambda url: b"wrong!!!")
            with self.assertRaises(RuntimeError):
                dl.download_one(item)
            self.assertFalse(dest.exists())
            self.assertFalse(list(Path(td).glob("*.part")))

    def test_file_url_roundtrip(self):
        # exercises the real urllib path with a file:// URL
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.bin"
            src.write_bytes(PAYLOAD)
            dest = Path(td) / "out" / "dest.bin"
            item = DownloadItem(src.as_uri(), dest,
                                sha1_bytes(PAYLOAD), len(PAYLOAD))
            self.assertTrue(Downloader(td).download_one(item))
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_space_check(self):
        with self.assertRaises(InsufficientSpaceError):
            check_space(Path("/nonexistent-trimcraft-dir"), 10 ** 30)

    def test_file_is_valid_size_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "f"
            p.write_bytes(b"12345")
            self.assertTrue(file_is_valid(p, sha1="", size=5))
            self.assertFalse(file_is_valid(p, sha1="", size=6))


class TestPlan(unittest.TestCase):
    def test_plan_layout_shared_cache(self):
        ver = Version.from_dict(load_fixture("parent.json"))
        with tempfile.TemporaryDirectory() as td:
            items = plan_downloads(ver, Path(td), ARM64)
            dests = {str(i.dest.relative_to(td)): i for i in items}
            self.assertIn("versions/9.9.9-testparent/9.9.9-testparent.jar", dests)
            self.assertIn("libraries/com/example/plainlib/1.0/plainlib-1.0.jar", dests)
            self.assertIn("assets/indexes/9.json", dests)
            # x86 legacy natives stripped on arm64 -> not planned
            self.assertFalse(any("natives-linux" in d for d in dests))
            # windows-only library not planned on linux
            self.assertFalse(any("winonly" in d for d in dests))

    def test_plan_modern_includes_linux_native(self):
        ver = Version.from_dict(load_fixture("modern.json"))
        with tempfile.TemporaryDirectory() as td:
            items = plan_downloads(ver, Path(td), ARM64)
            urls = [i.url for i in items]
            self.assertTrue(any("lwjgl-natives-linux" in u for u in urls))
            self.assertFalse(any("natives-windows" in u for u in urls))


if __name__ == "__main__":
    unittest.main()
