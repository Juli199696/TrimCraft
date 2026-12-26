"""Shared-cache downloader.

Layout (shared by all instances):
  <cache>/versions/<id>/<id>.jar          (+ resolved json kept by caller)
  <cache>/libraries/<maven path>
  <cache>/assets/indexes/<assetIndexId>.json
  <cache>/assets/objects/<hh>/<sha1>

Downloads go to `<dest>.part`, are SHA1-verified, then atomically renamed.
Valid existing files (SHA1 match, or size match when no SHA1 known) are
skipped. Stdlib urllib only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .models import Library, PlatformInfo, Version
from .natives import preferred_libraries, select_native_artifacts

_CHUNK_SIZE = 256 * 1024


def sha1_of(path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_bytes(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def file_is_valid(path: Path, sha1: str = "", size: int = 0) -> bool:
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or (size and info.st_size != size):
            return False
        if sha1:
            return sha1_of(path) == sha1.lower()
        return info.st_size > 0
    except OSError:
        return False


@dataclass
class DownloadItem:
    url: str
    dest: Path
    sha1: str = ""
    size: int = 0
    kind: str = "file"          # client | library | native | logging | asset-index | asset
    label: str = ""

    def as_dict(self) -> dict:
        return {"url": self.url, "dest": str(self.dest), "sha1": self.sha1,
                "size": self.size, "kind": self.kind, "label": self.label}


def library_dest(cache_root: Path, lib: Library,
                 classifier: Optional[str] = None) -> Path:
    if classifier is not None and classifier != lib.classifier:
        artifact = (lib.downloads.get("classifiers") or {}).get(classifier) or {}
        path = artifact.get("path", "")
    else:
        artifact = lib.artifact_obj()
        path = artifact.path if artifact else ""
    relative = Path(path or lib.maven_path(classifier))
    if relative.is_absolute() or ".." in relative.parts or "\\" in str(relative):
        raise ValueError(f"invalid library path for {lib.name}: {relative}")
    return cache_root / "libraries" / relative


def native_override_path(cache: Path, lib: Library, classifier: str,
                         plat: PlatformInfo) -> Optional[Path]:
    """Use a locally provisioned LWJGL jar for the exact upstream coordinate."""
    if (plat.os_name, plat.arch, lib.group, classifier) != (
            "linux", "arm64", "org.lwjgl", "natives-linux"):
        return None
    relative = library_dest(cache, lib, classifier).relative_to(cache / "libraries")
    override = cache / "arm64-natives" / relative
    return override if override.is_file() else None


def logging_download(version: Version, cache_root) -> Optional[DownloadItem]:
    config = version.client_logging.get("file") or {}
    if not config.get("url"):
        return None
    filename = config.get("id", "")
    if not filename or filename in {".", ".."} or any(
            c in filename for c in "/\\\0"):
        raise ValueError(f"invalid logging configuration filename {filename!r}")
    dest = Path(cache_root) / "versions" / version.id / filename
    return DownloadItem(config["url"], dest, config.get("sha1", ""),
                        int(config.get("size", 0) or 0), "logging", filename)


def plan_downloads(version: Version, cache_root, plat: Optional[PlatformInfo] = None,
                   include_assets_index: bool = True,
                   asset_index_data: Optional[dict] = None) -> List[DownloadItem]:
    """Build the download plan for a resolved version without network or writes.
    Asset objects are only planned when
    asset_index_data is supplied (the index itself is one small download)."""
    plat = plat or PlatformInfo.host()
    cache = Path(cache_root)
    items: List[DownloadItem] = []
    client = version.downloads.get("client")
    if client and client.url:
        items.append(DownloadItem(client.url,
                                  cache / "versions" / version.id / f"{version.id}.jar",
                                  client.sha1, client.size, "client", version.id))
    for lib in preferred_libraries(version, plat):
        native_sels = select_native_artifacts(lib, plat)
        plain = lib.artifact_obj()
        if plain and plain.url and not lib.is_native_only():
            items.append(DownloadItem(plain.url, library_dest(cache, lib),
                                      plain.sha1, plain.size, "library", lib.name))
        for sel in native_sels:
            if not sel.is_native:
                continue  # stripped x86 native on arm64: do not download
            override = native_override_path(cache, lib, sel.classifier, plat)
            if override is not None:
                items.append(DownloadItem("", override, kind="native", label=lib.name))
                continue
            if not sel.artifact or not sel.artifact.url:
                continue
            dest = library_dest(cache, lib, sel.classifier)
            items.append(DownloadItem(sel.artifact.url, dest, sel.artifact.sha1,
                                      sel.artifact.size, "native",
                                      f"{lib.name}:{sel.classifier}"))
    logging_item = logging_download(version, cache)
    if logging_item is not None:
        items.append(logging_item)
    if include_assets_index and version.asset_index.get("url"):
        index_id = version.asset_index_id
        if not index_id or index_id in {".", ".."} or any(
                c in index_id for c in "/\\\0"):
            raise ValueError(f"invalid asset index ID {index_id!r}")
        items.append(DownloadItem(
            version.asset_index["url"],
            cache / "assets" / "indexes" / f"{index_id}.json",
            version.asset_index.get("sha1", ""),
            int(version.asset_index.get("size", 0) or 0),
            "asset-index", version.asset_index_id))
    if asset_index_data:
        items.extend(asset_objects(cache, asset_index_data))
    # dedup by dest (forge child may repeat parent libraries)
    seen: Dict[str, DownloadItem] = {}
    for it in items:
        seen.setdefault(str(it.dest), it)
    return list(seen.values())


def asset_objects(cache_root: Path, index_data: dict) -> List[DownloadItem]:
    """Expand an asset index ({objects: {name: {hash,size}}}) to items."""
    cache = Path(cache_root)
    out = []
    for name, h, size in _asset_entries(index_data):
        out.append(DownloadItem(
            f"https://resources.download.minecraft.net/{h[:2]}/{h}",
            cache / "assets" / "objects" / h[:2] / h,
            h, size, "asset", name))
    return out


def _asset_entries(index_data):
    objects = index_data.get("objects") if isinstance(index_data, dict) else None
    if not isinstance(objects, dict):
        raise ValueError("asset index has no objects dictionary")
    seen = set()
    for name, meta in objects.items():
        h = str(meta.get("hash", "")).lower() if isinstance(meta, dict) else ""
        if not re.fullmatch(r"[a-f0-9]{40}", h):
            raise ValueError(f"invalid asset hash for {name!r}")
        if h in seen:
            continue
        seen.add(h)
        yield name, h, int(meta.get("size", 0) or 0)


def read_asset_downloads(cache_root, index_item: DownloadItem, *,
                         verify: bool = True) -> List[DownloadItem]:
    """Build the object plan from the shared, on-disk asset index."""
    return asset_objects(Path(cache_root), _read_index(index_item, verify))


def _read_index(index_item, verify=True):
    if verify and not file_is_valid(index_item.dest, index_item.sha1, index_item.size):
        raise ValueError(f"missing or invalid asset index {index_item.label}")
    return json.loads(index_item.dest.read_text(encoding="utf-8"))


def cached_assets_complete(cache, index_item):
    """Check files in place without allocating a download plan on every Play."""
    root = os.fspath(cache / "assets" / "objects")
    for _, digest, size in _asset_entries(_read_index(index_item)):
        filename = f"{root}/{digest[:2]}/{digest}"
        try:
            info = os.stat(filename)
            if not stat.S_ISREG(info.st_mode):
                return False
            if size and info.st_size != size:
                return False
            if not size and sha1_of(filename) != digest:
                return False
        except OSError:
            return False
    return True



@dataclass
class DownloadResult:
    downloaded: List[DownloadItem] = field(default_factory=list)
    skipped: List[DownloadItem] = field(default_factory=list)
    total_bytes: int = 0


class InsufficientSpaceError(RuntimeError):
    pass


def check_space(path: Path, needed_bytes: int) -> None:
    if needed_bytes <= 0:
        return
    p = Path(path)
    drive = p if p.exists() else next((a for a in p.parents if a.exists()),
                                       Path("."))
    free = shutil.disk_usage(str(drive)).free
    if free < needed_bytes:
        raise InsufficientSpaceError(
            f"need {needed_bytes} bytes free under {drive}, only {free} available")


class Downloader:
    def __init__(self, cache_root, retries: int = 3, timeout: float = 60.0,
                 opener: Optional[Callable] = None):
        self.cache_root = Path(cache_root)
        self.retries = max(1, retries)
        self.timeout = timeout
        self._opener = opener  # injectable for tests: opener(url)->bytes

    def _chunks(self, url: str):
        if self._opener is not None:
            yield self._opener(url)
            return
        req = urllib.request.Request(url, headers={"User-Agent": "TrimCraft/0.1.0"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
            length = resp.headers.get("Content-Length")
            received = 0
            for chunk in iter(lambda: resp.read(_CHUNK_SIZE), b""):
                received += len(chunk)
                yield chunk
            if length and length.isdecimal() and received != int(length):
                raise ValueError(f"incomplete response ({received}/{length} bytes)")

    def download_one(self, item: DownloadItem,
                     progress: Optional[Callable[[int], None]] = None) -> bool:
        """Returns True if downloaded, False if skipped as already-valid."""
        if file_is_valid(item.dest, item.sha1, item.size):
            return False
        if not item.url:
            raise RuntimeError(f"Local native jar missing or empty: {item.dest}")
        item.dest.parent.mkdir(parents=True, exist_ok=True)
        check_space(item.dest.parent, item.size)
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries):
            part = None
            try:
                digest = hashlib.sha1() if item.sha1 else None
                size = 0
                with tempfile.NamedTemporaryFile(
                        dir=item.dest.parent, prefix=f".{item.dest.name}.",
                        suffix=".part", delete=False) as handle:
                    part = Path(handle.name)
                    for chunk in self._chunks(item.url):
                        size += len(chunk)
                        if item.size and size > item.size:
                            raise ValueError(f"size exceeds expected {item.size} bytes")
                        if digest is not None:
                            digest.update(chunk)
                        handle.write(chunk)
                        if progress is not None:
                            progress(size)
                if digest is not None and digest.hexdigest() != item.sha1.lower():
                    raise ValueError(f"SHA1 mismatch for {item.url}")
                if (item.size and size != item.size) or not (item.sha1 or size):
                    raise ValueError(f"unexpected download size ({size} bytes)")
                os.replace(part, item.dest)
                return True
            except Exception as exc:  # retry transient + hash failures
                last_exc = exc
            finally:
                if part is not None:
                    part.unlink(missing_ok=True)
            if isinstance(last_exc, urllib.error.HTTPError) and last_exc.code in {
                    400, 401, 403, 404, 410}:
                break
            if self._opener is None and attempt + 1 < self.retries:
                time.sleep(0.5 * (2 ** min(attempt, 3)))
        name = item.label or item.dest.name
        raise RuntimeError(f"{name}: {last_exc} ({item.url})") from last_exc

    def install(self, items: List[DownloadItem], progress=None) -> DownloadResult:
        """Verify the shared cache and report progress for the transfers needed."""
        index = next((item for item in items if item.kind == "asset-index"), None)
        result = DownloadResult()
        if index is not None:
            # Discover the full byte count before displaying a percentage.
            if self.download_one(index):
                result.downloaded.append(index)
                result.total_bytes += index.dest.stat().st_size
            else:
                result.skipped.append(index)
            remaining = {item.dest: item for item in items if item is not index}
            for item in read_asset_downloads(self.cache_root, index):
                remaining.setdefault(item.dest, item)
            remaining = remaining.values()
        else:
            remaining = items

        pending = []
        for item in remaining:
            if file_is_valid(item.dest, item.sha1, item.size):
                result.skipped.append(item)
            else:
                pending.append(item)
        check_space(self.cache_root, sum(item.size for item in pending))
        completed = 0
        total = sum(item.size or 1 for item in pending)
        for item in pending:
            weight = item.size or 1
            high_water = 0

            def update(received):
                nonlocal high_water
                if item.size and received > high_water:
                    high_water = min(weight, received)
                    progress(min(0.99, (completed + high_water) / total))

            if self.download_one(item, progress=update if progress else None):
                result.downloaded.append(item)
                result.total_bytes += item.dest.stat().st_size
                if progress is not None:
                    progress(min(0.99, (completed + weight) / total))
            else:
                result.skipped.append(item)
            completed += weight
        if progress is not None and result.downloaded:
            progress(1.0)
        return result

    def download_all(self, items: List[DownloadItem],
                     check_free_space: bool = True) -> DownloadResult:
        result = DownloadResult()
        if check_free_space:
            needed = sum(i.size for i in items
                         if not file_is_valid(i.dest, size=i.size))
            check_space(self.cache_root, needed)
        for item in items:
            if self.download_one(item):
                result.downloaded.append(item)
                result.total_bytes += item.dest.stat().st_size \
                    if item.dest.is_file() else item.size
            else:
                result.skipped.append(item)
        return result
