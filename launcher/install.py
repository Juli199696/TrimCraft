"""Catalog and installation entry points shared by the device UI."""
from __future__ import annotations

import json
import os
import tempfile
import zipfile
from dataclasses import dataclass

from .downloader import Downloader, file_is_valid, plan_downloads, read_asset_downloads
from .instances import create_instance, instance_dir, list_instances, load_instance
from .java_manager import major_for
from .models import Manifest, PlatformInfo, load_manifest, resolve_version_for_cache
from .natives import native_jar_supports


@dataclass(frozen=True)
class VersionChoice:
    version: str
    group: str
    instance: str | None = None

    @property
    def label(self) -> str:
        return f"{self.version} ({self.instance})" if self.instance else self.version


def load_catalog(paths) -> tuple[list[VersionChoice], str]:
    choices = []
    for name in list_instances(paths.home):
        try:
            inst = load_instance(paths.home, name)
        except (OSError, ValueError, KeyError):
            continue
        choices.append(VersionChoice(inst.mc_version, "Instances", name))
    cache = paths.cache / "version-manifest.json"
    try:
        manifest = load_manifest()
    except (OSError, ValueError):
        try:
            manifest = Manifest.from_dict(json.loads(cache.read_text(encoding="utf-8")))
            status = "Using cached version list. X refreshes it."
        except (OSError, ValueError, AttributeError):
            return choices, "Version list unavailable. Check Wi-Fi and press X."
    else:
        status = ""
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cache.parent, suffix=".part",
                                             delete=False) as handle:
                temp = handle.name
                try:
                    handle.write(json.dumps({"versions": manifest.versions,
                                             "latest": manifest.latest}).encode())
                    handle.flush()
                    os.replace(temp, cache)
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
        except OSError:
            status = "Version list loaded. Could not save the offline copy."

    groups = {"release": "Releases", "snapshot": "Snapshots",
              "old_alpha": "Classic", "old_beta": "Classic"}
    seen = set()
    for entry in manifest.versions:
        version = entry.get("id")
        group = groups.get(entry.get("type"), "Other")
        if isinstance(version, str) and version and version not in seen:
            choices.append(VersionChoice(version, group))
            seen.add(version)
    return choices, status


def install_choice(paths, choice: VersionChoice, progress, *, verify=False) -> tuple[str, str]:
    version = resolve_version_for_cache(paths.cache, choice.version)
    target = PlatformInfo.host().override(arch="arm64", os_name="linux")
    items = plan_downloads(version, paths.cache, target)
    if not any(item.kind == "client" for item in items):
        raise RuntimeError(f"No downloadable Java client is listed for {version.id}.")

    name = choice.instance
    if name is None:
        for candidate in list_instances(paths.home):
            try:
                existing = load_instance(paths.home, candidate)
            except (OSError, ValueError, KeyError):
                continue
            if existing.mc_version == choice.version and existing.loader == "vanilla":
                name = candidate
                break
    if name and not verify:
        try:
            check_game_files(version, paths.cache, target, items=items)
        except IncompleteInstallError:
            pass
        else:
            return name, f"{name}: {choice.version}"

    Downloader(paths.cache).install(items, progress=progress)
    check_native_jars(items, target)
    if name:
        return name, f"{name}: {choice.version}"

    base = f"vanilla-{choice.version}"
    name = base
    suffix = 2
    while instance_dir(paths.home, name).exists():
        name = f"{base}-{suffix}"
        suffix += 1
    major = major_for(version.java_component, version.java_major)
    create_instance(paths.home, name, choice.version, width=640,
                    height=360 if version.is_modern else 480,
                    jvm_profile="trimui" if major >= 25 else "maxfps")
    return name, f"{name}: {choice.version}"


class IncompleteInstallError(RuntimeError):
    pass


def check_game_files(version, cache, target: PlatformInfo, *, items=None) -> None:
    client = cache / "versions" / version.id / f"{version.id}.jar"
    repair = f"Select {version.id} in Downloads to repair it."
    if not file_is_valid(client):
        raise IncompleteInstallError(f"Missing {client.name}. {repair}")
    if items is None:
        items = plan_downloads(version, cache, target)
    for item in items:
        if not file_is_valid(item.dest, size=item.size):
            raise IncompleteInstallError(f"Missing or incomplete {item.dest.name}. {repair}")
        if item.kind == "asset-index":
            try:
                assets = read_asset_downloads(cache, item)
            except (OSError, ValueError) as exc:
                raise IncompleteInstallError(f"Invalid asset index. {repair}") from exc
            if any(not file_is_valid(asset.dest, asset.sha1 if not asset.size else "", asset.size)
                   for asset in assets):
                raise IncompleteInstallError(f"Assets incomplete. {repair}")
    check_native_jars(items, target)


def check_native_jars(items, target: PlatformInfo) -> None:
    if target.os_name != "linux" or target.arch != "arm64":
        return
    for item in items:
        if item.kind != "native":
            continue
        try:
            supported = native_jar_supports(item.dest, "arm64")
        except zipfile.BadZipFile as exc:
            raise IncompleteInstallError(f"Damaged native jar {item.dest.name}. Repair it in Downloads.") from exc
        if not supported:
            if not item.url:
                raise RuntimeError(f"Local native jar {item.dest.name} has no ARM64 library.")
            raise RuntimeError(f"{item.dest.name} needs a matching Linux ARM64 native jar.")
