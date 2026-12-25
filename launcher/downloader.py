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
import os
import shutil
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .models import Library, PlatformInfo, Version
from .natives import select_native_artifacts


def sha1_of(path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_bytes(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def file_is_valid(path: Path, sha1: str = "", size: int = 0) -> bool:
    if not path.is_file():
        return False
    if sha1:
        try:
            return sha1_of(path) == sha1.lower()
        except OSError:
            return False
    if size:
        return path.stat().st_size == size
    return path.stat().st_size > 0


@dataclass
class DownloadItem:
    url: str
    dest: Path
    sha1: str = ""
    size: int = 0
    kind: str = "file"          # client | library | native | asset-index | asset
    label: str = ""

    def as_dict(self) -> dict:
        return {"url": self.url, "dest": str(self.dest), "sha1": self.sha1,
                "size": self.size, "kind": self.kind, "label": self.label}


def library_dest(cache_root: Path, lib: Library,
                 classifier: Optional[str] = None) -> Path:
    return cache_root / "libraries" / lib.maven_path(classifier)


def plan_downloads(version: Version, cache_root, plat: Optional[PlatformInfo] = None,
                   include_assets_index: bool = True,
                   asset_index_data: Optional[dict] = None) -> List[DownloadItem]:
    """Build the download plan for a resolved version (no network, no writes
    except pure path computation). Asset objects are only planned when
    asset_index_data is supplied (the index itself is one small download)."""
    plat = plat or PlatformInfo.host()
    cache = Path(cache_root)
    items: List[DownloadItem] = []
    client = version.downloads.get("client")
    if client and client.url:
        items.append(DownloadItem(client.url,
                                  cache / "versions" / version.id / f"{version.id}.jar",
                                  client.sha1, client.size, "client", version.id))
    for lib in version.allowed_libraries(plat):
        native_sels = select_native_artifacts(lib, plat)
        plain = lib.artifact_obj()
        if plain and plain.url and not lib.is_native_only():
            items.append(DownloadItem(plain.url, library_dest(cache, lib),
                                      plain.sha1, plain.size, "library", lib.name))
        for sel in native_sels:
            if not sel.is_native:
                continue  # stripped x86 native on arm64: do not download
            if not sel.artifact or not sel.artifact.url:
                continue
            dest = Path(sel.artifact.path) if sel.artifact.path and \
                sel.artifact.path.startswith("/") else None
            if dest is None:
                dest = library_dest(cache, lib, sel.classifier) \
                    if not lib.is_native_only() else \
                    cache / "libraries" / lib.maven_path()
            items.append(DownloadItem(sel.artifact.url, dest, sel.artifact.sha1,
                                      sel.artifact.size, "native",
                                      f"{lib.name}:{sel.classifier}"))
    if include_assets_index and version.asset_index.get("url"):
        items.append(DownloadItem(
            version.asset_index["url"],
            cache / "assets" / "indexes" / f"{version.asset_index_id}.json",
            version.asset_index.get("sha1", ""),
            int(version.asset_index.get("totalSize", 0) or 0),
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
    objects = index_data.get("objects") or {}
    out: List[DownloadItem] = []
    for name in sorted(objects):
        meta = objects[name]
        h = meta.get("hash", "")
        if not h:
            continue
        out.append(DownloadItem(
            f"https://resources.download.minecraft.net/{h[:2]}/{h}",
            cache / "assets" / "objects" / h[:2] / h,
            h, int(meta.get("size", 0) or 0), "asset", name))
    return out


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

    def _fetch(self, url: str) -> bytes:
        if self._opener is not None:
            return self._opener(url)
        req = urllib.request.Request(url, headers={"User-Agent": "TrimCraft/0.1.0"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
            return resp.read()

    def download_one(self, item: DownloadItem) -> bool:
        """Returns True if downloaded, False if skipped as already-valid."""
        if file_is_valid(item.dest, item.sha1, item.size):
            return False
        item.dest.parent.mkdir(parents=True, exist_ok=True)
        part = item.dest.with_suffix(item.dest.suffix + ".part") \
            if item.dest.suffix else Path(str(item.dest) + ".part")
        last_exc: Optional[Exception] = None
        for _attempt in range(self.retries):
            try:
                data = self._fetch(item.url)
                part.write_bytes(data)
                if item.sha1 and sha1_bytes(data) != item.sha1.lower():
                    raise ValueError(f"SHA1 mismatch for {item.url}")
                if item.size and len(data) != item.size and item.kind == "client":
                    # library sizes in metadata are exact too, but some CDNs
                    # differ; only hard-fail on sha1 (above) generally
                    pass
                os.replace(str(part), str(item.dest))
                return True
            except Exception as exc:  # retry transient + hash failures
                last_exc = exc
                try:
                    if part.is_file():
                        part.unlink()
                except OSError:
                    pass
        raise RuntimeError(f"failed to download {item.url} -> {item.dest}: {last_exc}")

    def download_all(self, items: List[DownloadItem],
                     check_free_space: bool = True) -> DownloadResult:
        result = DownloadResult()
        if check_free_space:
            needed = sum(i.size for i in items
                         if not file_is_valid(i.dest, i.sha1, i.size))
            check_space(self.cache_root, needed)
        for item in items:
            if self.download_one(item):
                result.downloaded.append(item)
                result.total_bytes += item.dest.stat().st_size \
                    if item.dest.is_file() else item.size
            else:
                result.skipped.append(item)
        return result
