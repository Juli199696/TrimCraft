"""Fabric / NeoForge metadata resolvers (metadata + URLs; installer
execution, like Forge, is a PC-side generation step -- see forge.py)."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, List, Optional

from .models import fetch_json, fetch_text, Version

FABRIC_META = "https://meta.fabricmc.net/v2"
FABRIC_MAVEN = "https://maven.fabricmc.net"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases"
NEOFORGE_METADATA_URL = f"{NEOFORGE_MAVEN}/net/neoforged/neoforge/maven-metadata.xml"


@dataclass
class FabricBuild:
    mc_version: str
    loader_version: str
    intermediary_version: str
    profile_url: str
    loader_jar_url: str

    @property
    def version_id(self) -> str:
        return f"fabric-loader-{self.loader_version}-{self.mc_version}"


def parse_fabric_loader_list(data) -> List[FabricBuild]:
    """Parse the JSON array from GET /v2/versions/loader/<mc>."""
    out: List[FabricBuild] = []
    for entry in data or []:
        loader = entry.get("loader") or {}
        inter = entry.get("intermediary") or {}
        lv, iv = loader.get("version", ""), inter.get("version", "")
        if not lv:
            continue
        out.append(FabricBuild(
            mc_version=iv, loader_version=lv, intermediary_version=iv,
            profile_url=(f"{FABRIC_META}/versions/loader/{iv}/{lv}/{iv}/profile/json"),
            loader_jar_url=(f"{FABRIC_MAVEN}/net/fabricmc/fabric-loader/"
                            f"{lv}/fabric-loader-{lv}.jar")))
    return out


def resolve_fabric(mc_version: str,
                   fetcher: Optional[Callable[[str], object]] = None) -> FabricBuild:
    fetch = fetcher or fetch_json
    builds = parse_fabric_loader_list(
        fetch(f"{FABRIC_META}/versions/loader/{mc_version}"))
    if not builds:
        raise KeyError(f"no Fabric loader builds for Minecraft {mc_version!r}")
    return builds[0]  # meta returns newest/stable first


def parse_fabric_profile(text: str) -> Version:
    ver = Version.from_dict(json.loads(text))
    if not ver.inherits_from:
        raise ValueError("Fabric profile JSON has no inheritsFrom")
    return ver


@dataclass
class NeoForgeBuild:
    mc_version: str
    build: str                       # e.g. "21.1.200"
    version: str                     # e.g. "21.1.200" (neoforge versioning)

    @property
    def installer_url(self) -> str:
        return (f"{NEOFORGE_MAVEN}/net/neoforged/neoforge/{self.version}/"
                f"neoforge-{self.version}-installer.jar")


def list_neoforge_builds(metadata_xml: str, mc_version: str) -> List[NeoForgeBuild]:
    root = ET.fromstring(metadata_xml)
    versions = [v.text.strip() for v in root.iter("version") if v.text]
    out = []
    prefixes = [mc_version]
    if mc_version.startswith("1."):  # 1.20.1 -> NeoForge epoch form 20.1.x
        prefixes.append(mc_version[2:])
    for ver in versions:
        # NeoForge versions are `<mc>-<build>` in early schemes and bare
        # `<mc>.<build>` (21.1.200) in the maven metadata. Match on a
        # dotted boundary so "21.1" does not match "21.11.x".
        for pref in prefixes:
            if ver == pref or ver.startswith(pref + ".") or \
                    ver.startswith(pref + "-"):
                out.append(NeoForgeBuild(mc_version=mc_version,
                                         build=ver[len(pref):].lstrip("-."),
                                         version=ver))
                break
    def key(b: NeoForgeBuild):
        return [(0, int(t)) if t.isdigit() else (1, t)
                for t in b.version.replace("-", ".").split(".")]
    out.sort(key=key)
    return out


def resolve_neoforge(mc_version: str,
                     fetcher: Optional[Callable[[str], str]] = None) -> NeoForgeBuild:
    fetch = fetcher or fetch_text
    builds = list_neoforge_builds(fetch(NEOFORGE_METADATA_URL), mc_version)
    if not builds:
        raise KeyError(f"no NeoForge builds for Minecraft {mc_version!r}")
    return builds[-1]
