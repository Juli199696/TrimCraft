"""Forge metadata resolution (no installer execution on device).

The Forge installer jar must be *generated* by running its processors,
which is heavy (Java + file transformers) and is done PC-side ahead of
time; the generated version JSON + libraries then resolve through the
normal models/downloader/command path. This module implements the
metadata half, stub-free:

* maven-metadata.xml parsing -> builds for a given MC version
* promotions_slim.json (recommended/latest flags) when available
* installer / universal jar URLs
* parsing+validating the generated version JSON (inheritsFrom vanilla)
* building (not running) the PC-side installer command
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from .models import Version

FORGE_MAVEN = "https://files.minecraftforge.net/maven"
FORGE_METADATA_URL = f"{FORGE_MAVEN}/net/minecraftforge/forge/maven-metadata.xml"
FORGE_PROMOTIONS_URL = f"{FORGE_MAVEN}/net/minecraftforge/forge/promotions_slim.json"


@dataclass
class ForgeBuild:
    mc_version: str
    build: str                       # e.g. "14.23.5.2864"
    version: str                     # e.g. "1.12.2-14.23.5.2864"
    recommended: bool = False

    @property
    def installer_url(self) -> str:
        return (f"{FORGE_MAVEN}/net/minecraftforge/forge/{self.version}/"
                f"forge-{self.version}-installer.jar")

    @property
    def universal_url(self) -> str:
        return (f"{FORGE_MAVEN}/net/minecraftforge/forge/{self.version}/"
                f"forge-{self.version}-universal.jar")

    @property
    def installer_filename(self) -> str:
        return f"forge-{self.version}-installer.jar"


def _build_sort_key(build: str):
    key = []
    for tok in build.replace("-", ".").split("."):
        key.append((0, int(tok)) if tok.isdigit() else (1, tok))
    return key


def parse_maven_metadata(xml_text: str) -> List[str]:
    """All <version> strings from a maven-metadata.xml document."""
    root = ET.fromstring(xml_text)
    return [v.text.strip() for v in root.iter("version") if v.text]


def parse_promotions(text: str) -> Dict[str, str]:
    """promotions_slim.json -> {"1.12.2": "14.23.5.2864", ...} (recommended).
    Format: {"promos": {"1.12.2-recommended": "1.12.2-14.23.5.2864", ...}}"""
    data = json.loads(text)
    promos = data.get("promos") or data
    out: Dict[str, str] = {}
    for key, val in promos.items():
        if key.endswith("-recommended"):
            out[key[:-len("-recommended")]] = str(val).split("-", 1)[-1]
    return out


def list_forge_builds(metadata_xml: str, mc_version: str,
                      promotions: Optional[Dict[str, str]] = None) -> List[ForgeBuild]:
    builds: List[ForgeBuild] = []
    prefix = f"{mc_version}-"
    for ver in parse_maven_metadata(metadata_xml):
        if ver.startswith(prefix):
            build = ver[len(prefix):]
            builds.append(ForgeBuild(
                mc_version=mc_version, build=build, version=ver,
                recommended=bool(promotions and promotions.get(mc_version) == build)))
    builds.sort(key=lambda b: _build_sort_key(b.build))
    return builds


def resolve_forge(mc_version: str, fetcher: Optional[Callable[[str], str]] = None,
                  build: Optional[str] = None) -> ForgeBuild:
    """Latest (or pinned) Forge build for an MC version.
    `fetcher(url) -> text` is injectable for tests/offline use."""
    from .models import fetch_text
    fetch = fetcher or fetch_text
    builds = list_forge_builds(fetch(FORGE_METADATA_URL), mc_version)
    if not builds:
        raise KeyError(f"no Forge builds found for Minecraft {mc_version!r}")
    promotions: Dict[str, str] = {}
    try:
        promotions = parse_promotions(fetch(FORGE_PROMOTIONS_URL))
    except Exception:
        promotions = {}  # promotions endpoint optional; latest is the fallback
    for b in builds:
        b.recommended = promotions.get(mc_version) == b.build
    if build:
        for b in builds:
            if b.build == build or b.version == build:
                return b
        raise KeyError(f"Forge build {build!r} not found for {mc_version!r}")
    for b in builds:
        if b.recommended:
            return b
    return builds[-1]


def parse_forge_version_json(text: str, mc_version: str = "") -> Version:
    """Parse + validate a generated Forge version JSON. It must declare
    inheritsFrom (the vanilla version it extends) and libraries."""
    data = json.loads(text)
    ver = Version.from_dict(data)
    if not ver.inherits_from:
        raise ValueError("Forge version JSON has no inheritsFrom; "
                         "was it produced by the installer processors?")
    if mc_version and mc_version not in (ver.id, ver.inherits_from) \
            and mc_version not in ver.id:
        raise ValueError(f"Forge version JSON id {ver.id!r} does not look like "
                         f"a {mc_version!r} build")
    if not ver.libraries:
        raise ValueError("Forge version JSON declares no libraries")
    return ver


def build_installer_command(java_exe: str, installer_jar: str,
                            install_dir: str) -> List[str]:
    """PC-side generation step (documented, not run on device by default):
    `java -jar forge-...-installer.jar --installClient <dir>` runs the
    processors and writes the version JSON the device consumes."""
    return [java_exe, "-jar", installer_jar, "--installClient", install_dir]
