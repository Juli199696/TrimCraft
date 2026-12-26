import hashlib
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from launcher.java_manager import install_runtime


def runtime_archive(*, extra_entry=None):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        # A minimal ARM64 ELF header. The installer checks the architecture
        # before publishing, so tests can run on a different host.
        header = bytearray(b"\x7fELF\x02\x01" + b"\0" * 14)
        header[18:20] = (183).to_bytes(2, "little")
        java = tarfile.TarInfo("jdk-test/bin/java")
        java.mode = 0o755
        java.size = len(header)
        archive.addfile(java, io.BytesIO(header))
        link = tarfile.TarInfo("jdk-test/bin/launcher")
        link.type = tarfile.SYMTYPE
        link.linkname = "java"
        archive.addfile(link)
        if extra_entry is not None:
            archive.addfile(extra_entry)
    return buffer.getvalue()


def mock_package(data, checksum=None):
    return [{"binaries": [{"package": {
        "link": "https://example.test/temurin.tar.gz",
        "name": "temurin.tar.gz",
        "checksum": checksum or hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }}]}]


class DownloadResponse(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


class TestInstallRuntime(unittest.TestCase):
    def test_extracts_only_verified_package_and_keeps_existing_runtime(self):
        data = runtime_archive()
        with tempfile.TemporaryDirectory() as td, \
                patch("launcher.java_manager.fetch_json", return_value=mock_package(data)) as metadata, \
                patch("urllib.request.urlopen", return_value=DownloadResponse(data)) as fetch:
            runtime_root = Path(td)
            (runtime_root / "jre25").mkdir()  # May exist as an empty mount target.
            updates = []
            java = install_runtime(25, runtime_root,
                                   progress=lambda *update: updates.append(update))
            self.assertEqual(java, runtime_root / "jre25/bin/java")
            self.assertTrue(os.access(java, os.X_OK))
            self.assertEqual((java.parent / "launcher").resolve(), java)
            self.assertEqual(updates[-1], ("Java 25 installed.", 1.0))
            self.assertEqual(install_runtime(25, runtime_root), java)
            metadata.assert_called_once()
            fetch.assert_called_once()
            self.assertEqual(list(runtime_root.iterdir()), [runtime_root / "jre25"])

    def test_java_16_uses_jdk_if_jre_is_unavailable(self):
        data = runtime_archive()
        missing = HTTPError("https://example.test", 404, "Not Found", None, None)
        with tempfile.TemporaryDirectory() as td, \
                patch("launcher.java_manager.fetch_json",
                      side_effect=[missing, mock_package(data)]) as metadata, \
                patch("urllib.request.urlopen", return_value=DownloadResponse(data)):
            self.assertEqual(install_runtime(16, Path(td)), Path(td) / "jre16/bin/java")
            urls = [call.args[0] for call in metadata.call_args_list]
            self.assertIn("image_type=jre", urls[0])
            self.assertIn("image_type=jdk", urls[1])

    def test_bad_checksum_and_escaping_symlink_leave_no_install(self):
        escaping = tarfile.TarInfo("jdk-test/bin/escape")
        escaping.type = tarfile.SYMTYPE
        escaping.linkname = "../../outside"
        for data, checksum, error in (
            (runtime_archive(), "0" * 64, "Checksum mismatch"),
            (runtime_archive(extra_entry=escaping), None, "Unsafe runtime archive link"),
        ):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as td, \
                    patch("launcher.java_manager.fetch_json",
                          return_value=mock_package(data, checksum)), \
                    patch("urllib.request.urlopen", return_value=DownloadResponse(data)):
                root = Path(td)
                with self.assertRaisesRegex(ValueError, error):
                    install_runtime(21, root)
                self.assertEqual(list(root.iterdir()), [])

