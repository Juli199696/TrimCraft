import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from launcher.downloader import (DownloadItem, Downloader, InsufficientSpaceError,
                                 cached_assets_complete, check_space, file_is_valid, plan_downloads,
                                 sha1_bytes)
from launcher.main import main
from launcher.models import (Manifest, PISTON_MANIFEST_URL, PlatformInfo, Version,
                             resolve_version_cached, resolve_version_for_cache)
from launcher.ui import DownloadsScreen
from launcher.install import VersionChoice, install_choice, load_catalog
from launcher.bootstrap import TrimCraftPaths
from tests.helpers import load_fixture

ARM64 = PlatformInfo(os_name="linux", arch="arm64")
PAYLOAD = b"fake-jar-bytes-for-trimcraft-tests"


class TestDownloader(unittest.TestCase):
    def test_play_checks_cached_assets_without_download_plan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            digest = sha1_bytes(PAYLOAD)
            obj = root / "assets" / "objects" / digest[:2] / digest
            obj.parent.mkdir(parents=True)
            index = root / "index.json"
            for size in (0, len(PAYLOAD)):
                meta = {"hash": digest, "size": size}
                index.write_text(json.dumps({"objects": {"a": meta, "b": meta}}))
                item = DownloadItem("fake://index", index, sha1_bytes(index.read_bytes()))
                self.assertFalse(cached_assets_complete(root, item))
                obj.write_bytes(PAYLOAD)
                self.assertTrue(cached_assets_complete(root, item))
                obj.write_bytes(b"x" * len(PAYLOAD) if not size else b"x")
                self.assertFalse(cached_assets_complete(root, item))
                obj.unlink()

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

    def test_short_unhashed_response_preserves_destination(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "lib.jar"
            dest.write_bytes(b"old")
            item = DownloadItem("fake://lib.jar", dest, size=6)
            dl = Downloader(td, retries=1, opener=lambda url: b"short")
            with self.assertRaisesRegex(RuntimeError, "unexpected download size"):
                dl.download_one(item)
            self.assertEqual(dest.read_bytes(), b"old")
            self.assertFalse(list(dest.parent.glob("*.part")))

    def test_concurrent_downloads_use_independent_partial_files(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "lib.jar"
            item = DownloadItem("fake://lib.jar", dest, sha1_bytes(PAYLOAD),
                                len(PAYLOAD))
            writing = threading.Barrier(2)
            errors = []

            def opener(url):
                writing.wait(timeout=5)
                return PAYLOAD

            def download():
                try:
                    Downloader(td, retries=1, opener=opener).download_one(item)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=download) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertFalse(list(dest.parent.glob("*.part")))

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

    def test_cached_child_fetches_missing_parent_and_keeps_loader_metadata(self):
        child = load_fixture("child.json")
        parent = load_fixture("parent.json")
        parent_id = parent["id"]
        child_id = child["id"]
        parent_url = "https://example.invalid/parent"
        responses = {
            PISTON_MANIFEST_URL: {"versions": [{"id": parent_id, "url": parent_url}]},
            parent_url: parent,
        }
        with tempfile.TemporaryDirectory() as td:
            child_path = Path(td) / "versions" / child_id / f"{child_id}.json"
            child_path.parent.mkdir(parents=True)
            child_path.write_text(json.dumps(child))
            version = resolve_version_for_cache(td, child_id, fetcher=responses.__getitem__)
            self.assertEqual(version.main_class, child["mainClass"])
            self.assertEqual(resolve_version_cached(td, child_id), version)
            self.assertEqual(json.loads(child_path.read_text()), child)


class TestFreshInstall(unittest.TestCase):
    def test_catalog_lists_release_snapshot_and_classic_and_survives_offline(self):
        manifest = Manifest(versions=[
            {"id": "test-release", "type": "release"},
            {"id": "test-snapshot", "type": "snapshot"},
            {"id": "test-classic", "type": "old_beta"},
        ])
        with tempfile.TemporaryDirectory() as td:
            paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": td})
            with patch("launcher.install.load_manifest", return_value=manifest):
                choices, status = load_catalog(paths)
            self.assertEqual(status, "")
            self.assertEqual([choice.group for choice in choices],
                             ["Releases", "Snapshots", "Classic"])
            with patch("launcher.install.load_manifest", side_effect=OSError):
                cached, status = load_catalog(paths)
            self.assertEqual(cached, choices)
            self.assertIn("cached", status)

    def test_cli_and_downloads_screen_fetch_objects_after_fresh_index(self):
        asset = b"synthetic asset"
        digest = sha1_bytes(asset)
        index_bytes = json.dumps({
            "objects": {
                "first": {"hash": digest, "size": len(asset)},
                "duplicate": {"hash": digest, "size": len(asset)},
            },
        }).encode()
        index_url = "https://example.invalid/assets.json"
        asset_url = f"https://resources.download.minecraft.net/{digest[:2]}/{digest}"
        client_url = "https://example.invalid/client.jar"
        payloads = {index_url: index_bytes, asset_url: asset, client_url: PAYLOAD}
        version_data = {
            "id": "test-version",
            "mainClass": "example.Test",
            "downloads": {"client": {"url": client_url, "size": len(PAYLOAD),
                                     "sha1": sha1_bytes(PAYLOAD)}},
            "assetIndex": {"id": "test", "url": index_url, "size": len(index_bytes)},
        }
        version = Version.from_dict(version_data)
        seen = []

        def urlopen(request, timeout):
            url = request.full_url
            seen.append(url)
            response = io.BytesIO(payloads[url])
            response.headers = {"Content-Length": str(len(payloads[url]))}
            return response

        with patch("launcher.downloader.urllib.request.urlopen", urlopen):
            for entrypoint in ("cli", "ui"):
                with self.subTest(entrypoint=entrypoint), tempfile.TemporaryDirectory() as td:
                    seen.clear()
                    cache = Path(td)
                    if entrypoint == "cli":
                        metadata = cache / "versions" / version.id / f"{version.id}.json"
                        metadata.parent.mkdir(parents=True)
                        metadata.write_text(json.dumps(version_data))
                        with contextlib.redirect_stdout(io.StringIO()):
                            self.assertEqual(main(["download", version.id, "--execute",
                                                   "--cache", td]), 0)
                    else:
                        metadata = cache / "versions" / version.id / f"{version.id}.json"
                        metadata.parent.mkdir(parents=True)
                        metadata.write_text(json.dumps(version_data))
                        paths = TrimCraftPaths.resolve(env={"TRIMCRAFT_HOME": td,
                                                           "TRIMCRAFT_CACHE": td})
                        choice = VersionChoice(version.id, "Releases")
                        installed = []
                        screen = DownloadsScreen(lambda: ([choice], ""),
                            lambda selected, update, **kwargs: install_choice(paths, selected, update, **kwargs),
                            installed)
                        screen.rows()
                        screen._planning.join(timeout=5)
                        screen.tick()
                        self.assertEqual(screen.rows(), [version.id])
                        screen.activate(None)
                        screen._thread.join(timeout=5)
                        screen.tick()
                        self.assertEqual(screen.progress(), 1)
                        self.assertEqual(len(installed), 1)
                    self.assertEqual(seen, [index_url, client_url, asset_url])
                    asset_path = cache / "assets" / "objects" / digest[:2] / digest
                    self.assertEqual(asset_path.read_bytes(), asset)
                    if entrypoint == "ui":
                        seen.clear()
                        app = Mock()
                        screen.activate(app)
                        app.launch_instance.assert_called_once_with(*installed[0])
                        self.assertEqual(seen, [])
                        # A fresh UI session recognizes the existing instance
                        # without reading the whole client or the assets.
                        screen._ready.clear()
                        with patch.object(Downloader, "install", side_effect=AssertionError("reverified")):
                            screen.activate(None)
                            screen._thread.join(timeout=5)
                            screen.tick()
                        self.assertEqual(seen, [])
                        self.assertIsNone(screen.progress())
                        self.assertIn("already installed", screen.status)
                        self.assertEqual(len(installed), 1)

                        # A damaged asset can have the correct size. Keep
                        # the client and other verified files during repair.
                        asset_path.write_bytes(b"!" * len(asset))
                        screen.options_action(None)
                        screen._thread.join(timeout=5)
                        screen.tick()
                        self.assertEqual(seen, [asset_url])
                        self.assertEqual(asset_path.read_bytes(), asset)
                        self.assertEqual(screen.progress(), 1)
                        self.assertEqual(len(installed), 1)


if __name__ == "__main__":
    unittest.main()
