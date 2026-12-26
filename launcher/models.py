"""Version manifest / version JSON parsing (piston-meta manifest v2).

Stdlib only. Platform rules follow the Mojang launcher semantics:
rules are evaluated in order, last matching rule wins; no match -> denied
unless the library has no rules at all (then allowed).
"""
from __future__ import annotations

import json
import os
import platform as _platform
import re
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PISTON_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
USER_AGENT = "TrimCraft/0.1.0 (stdlib; piston-meta client)"


def fetch_json(url: str, timeout: float = 30.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https)
        return json.loads(resp.read().decode("utf-8"))


def fetch_text(url: str, timeout: float = 30.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


Fetcher = Callable[[str], Any]


@dataclass(frozen=True)
class PlatformInfo:
    os_name: str = "linux"       # linux | osx | windows
    arch: str = "arm64"          # arm64 | x86_64 | x86 | ...
    os_version: str = ""

    @classmethod
    def host(cls) -> "PlatformInfo":
        return cls(os_name=normalize_os(), arch=normalize_arch(),
                   os_version=_platform.release() or "")

    def override(self, os_name: Optional[str] = None,
                 arch: Optional[str] = None) -> "PlatformInfo":
        return PlatformInfo(os_name=os_name or self.os_name,
                            arch=arch or self.arch, os_version=self.os_version)


def normalize_os(sys_platform: Optional[str] = None) -> str:
    import sys
    p = sys_platform if sys_platform is not None else sys.platform
    if p.startswith("darwin"):
        return "osx"
    if p.startswith("win"):
        return "windows"
    return "linux"


_ARCH_MAP = {
    "aarch64": "arm64", "arm64": "arm64", "armv8l": "arm64",
    "x86_64": "x86_64", "amd64": "x86_64",
    "i386": "x86", "i486": "x86", "i686": "x86", "x86": "x86",
}


def normalize_arch(machine: Optional[str] = None) -> str:
    m = (machine if machine is not None else _platform.machine()) or ""
    return _ARCH_MAP.get(m.lower(), m.lower() or "unknown")


@dataclass
class Artifact:
    url: str = ""
    sha1: str = ""
    size: int = 0
    path: str = ""          # maven-relative path from metadata, if given

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> Optional["Artifact"]:
        if not d:
            return None
        return cls(url=d.get("url", ""), sha1=d.get("sha1", ""),
                   size=int(d.get("size", 0) or 0), path=d.get("path", ""))


@dataclass
class Library:
    name: str = ""                       # group:artifact:version[:classifier]
    rules: List[dict] = field(default_factory=list)
    downloads: Dict[str, Any] = field(default_factory=dict)  # raw artifact/classifiers
    natives: Dict[str, str] = field(default_factory=dict)    # legacy classifier templates
    extract: Dict[str, Any] = field(default_factory=dict)
    url: Optional[str] = None            # legacy maven base override

    # -- coordinates -------------------------------------------------------
    @property
    def parts(self) -> List[str]:
        return self.name.split(":")

    @property
    def group(self) -> str:
        return self.parts[0] if len(self.parts) > 0 else ""

    @property
    def artifact(self) -> str:
        return self.parts[1] if len(self.parts) > 1 else ""

    @property
    def version(self) -> str:
        return self.parts[2] if len(self.parts) > 2 else ""

    @property
    def classifier(self) -> Optional[str]:
        return self.parts[3] if len(self.parts) > 3 else None

    def is_native_only(self) -> bool:
        """Standalone natives artifact (modern style: name ends :natives-*)."""
        c = self.classifier
        return bool(c and c.startswith("natives-"))

    def dedup_key(self):
        # classifier variants coexist; plain artifacts replace by group:artifact
        return (self.group, self.artifact, self.classifier or "")

    def maven_path(self, classifier: Optional[str] = None,
                   artifact: Optional[Artifact] = None) -> str:
        if artifact is not None and artifact.path:
            return artifact.path
        clf = classifier if classifier is not None else self.classifier
        fname = f"{self.artifact}-{self.version}"
        if clf:
            fname += f"-{clf}"
        fname += ".jar"
        return "/".join([self.group.replace(".", "/"), self.artifact,
                         self.version, fname])

    def artifact_obj(self) -> Optional[Artifact]:
        artifact = Artifact.from_dict(self.downloads.get("artifact"))
        if artifact is None and not self.downloads and self.url:
            path = self.maven_path()
            return Artifact(url=f"{self.url.rstrip('/')}/{path}", path=path)
        return artifact

    # -- rules --------------------------------------------------------------
    def is_allowed(self, plat: Optional[PlatformInfo] = None,
                   features: Optional[Dict[str, bool]] = None) -> bool:
        return rules_allow(self.rules, plat or PlatformInfo.host(), features or {})

    @classmethod
    def from_dict(cls, d: dict) -> "Library":
        return cls(name=d.get("name", ""), rules=d.get("rules", []) or [],
                   downloads=d.get("downloads", {}) or {},
                   natives=d.get("natives", {}) or {},
                   extract=d.get("extract", {}) or {}, url=d.get("url"))


def _rule_matches(rule: dict, plat: PlatformInfo,
                  features: Dict[str, bool]) -> bool:
    osr = rule.get("os") or {}
    if osr.get("name") and osr["name"] != plat.os_name:
        return False
    if osr.get("arch") and osr["arch"] != plat.arch:
        # metadata uses x86 / x86_64 spellings loosely; exact compare is spec
        return False
    if osr.get("version") and plat.os_version:
        try:
            if not re.search(osr["version"], plat.os_version):
                return False
        except re.error:
            return False
    for k, v in (rule.get("features") or {}).items():
        if bool(features.get(k, False)) != bool(v):
            return False
    return True


def rules_allow(rules: List[dict], plat: PlatformInfo,
                features: Optional[Dict[str, bool]] = None) -> bool:
    """Mojang semantics: no rules -> allow; else last matching rule decides."""
    if not rules:
        return True
    allowed: Optional[bool] = None
    for rule in rules:
        if _rule_matches(rule, plat, features or {}):
            allowed = (rule.get("action", "allow") == "allow")
    return bool(allowed)


@dataclass
class Version:
    id: str = ""
    type: str = "release"
    main_class: str = ""
    inherits_from: Optional[str] = None
    java_component: str = ""
    java_major: int = 0
    libraries: List[Library] = field(default_factory=list)
    downloads: Dict[str, Artifact] = field(default_factory=dict)
    asset_index: Dict[str, Any] = field(default_factory=dict)
    arguments: Dict[str, Any] = field(default_factory=dict)   # modern {jvm, game}
    minecraft_arguments: str = ""                              # legacy string
    minimum_launcher_version: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)
    is_merged: bool = False
    client_logging: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_modern(self) -> bool:
        return bool(self.arguments)

    @property
    def asset_index_id(self) -> str:
        return str(self.asset_index.get("id", "") or "")

    def allowed_libraries(self, plat: Optional[PlatformInfo] = None,
                          features: Optional[Dict[str, bool]] = None) -> List[Library]:
        plat = plat or PlatformInfo.host()
        return [l for l in self.libraries if l.is_allowed(plat, features)]

    @classmethod
    def from_dict(cls, d: dict) -> "Version":
        jv = d.get("javaVersion") or {}
        downloads = {k: Artifact.from_dict(v) for k, v in
                     (d.get("downloads") or {}).items() if Artifact.from_dict(v)}
        return cls(
            id=d.get("id", ""), type=d.get("type", "release"),
            main_class=d.get("mainClass", ""),
            inherits_from=d.get("inheritsFrom"),
            java_component=jv.get("component", ""),
            java_major=int(jv.get("majorVersion", 0) or 0),
            libraries=[Library.from_dict(x) for x in d.get("libraries", [])],
            downloads=downloads, asset_index=d.get("assetIndex") or {},
            arguments=d.get("arguments") or {},
            minecraft_arguments=d.get("minecraftArguments", "") or "",
            minimum_launcher_version=int(d.get("minimumLauncherVersion", 0) or 0),
            raw=d, client_logging=(d.get("logging") or {}).get("client") or {})


def merge_versions(parent: Version, child: Version) -> Version:
    """Resolve inheritsFrom: child wins scalar/arguments/downloads-per-key;
    libraries: parent order kept, child entries replace same dedup_key."""
    merged_libs: List[Library] = list(parent.libraries)
    index = {l.dedup_key(): i for i, l in enumerate(merged_libs)}
    for lib in child.libraries:
        k = lib.dedup_key()
        if k in index:
            merged_libs[index[k]] = lib
        else:
            index[k] = len(merged_libs)
            merged_libs.append(lib)
    downloads = dict(parent.downloads)
    downloads.update(child.downloads)
    return Version(
        id=child.id or parent.id, type=child.type or parent.type,
        main_class=child.main_class or parent.main_class,
        inherits_from=None,
        java_component=child.java_component or parent.java_component,
        java_major=child.java_major or parent.java_major,
        libraries=merged_libs, downloads=downloads,
        asset_index=child.asset_index or parent.asset_index,
        arguments=child.arguments if child.arguments else parent.arguments,
        minecraft_arguments=(child.minecraft_arguments
                             if child.minecraft_arguments
                             else parent.minecraft_arguments),
        minimum_launcher_version=max(parent.minimum_launcher_version,
                                     child.minimum_launcher_version),
        raw=child.raw, is_merged=True,
        client_logging=child.client_logging or parent.client_logging)


@dataclass
class Manifest:
    latest: Dict[str, str] = field(default_factory=dict)
    versions: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Manifest":
        return cls(latest=d.get("latest") or {}, versions=d.get("versions") or [])

    def find(self, version_id: str) -> Optional[Dict[str, Any]]:
        for v in self.versions:
            if v.get("id") == version_id:
                return v
        return None

    def ids(self) -> List[str]:
        return [v.get("id", "") for v in self.versions]


def load_manifest(url: str = PISTON_MANIFEST_URL,
                  fetcher: Optional[Fetcher] = None) -> Manifest:
    data = (fetcher or fetch_json)(url)
    return Manifest.from_dict(data)


def resolve_version(version_id: str, manifest: Optional[Manifest] = None,
                    fetcher: Optional[Fetcher] = None,
                    manifest_url: str = PISTON_MANIFEST_URL,
                    _seen: Optional[set] = None) -> Version:
    """Fetch manifest -> version JSON -> (recursively) inheritsFrom parents."""
    fetch = fetcher or fetch_json
    man = manifest or load_manifest(manifest_url, fetch)
    entry = man.find(version_id)
    if entry is None:
        raise KeyError(f"version {version_id!r} not in manifest "
                       f"(latest release: {man.latest.get('release')})")
    data = fetch(entry["url"])
    ver = Version.from_dict(data)
    seen = set(_seen or set()) | {version_id}
    if ver.inherits_from:
        if ver.inherits_from in seen:
            raise ValueError(f"inheritsFrom cycle at {version_id!r}")
        parent = resolve_version(ver.inherits_from, man, fetch,
                                 manifest_url, seen)
        ver = merge_versions(parent, ver)
    return ver


def resolve_version_cached(cache_root, version_id: str) -> Version:
    """Offline resolution from a downloaded cache tree.

    Layout: <cache>/versions/<id>/<id>.json (inheritsFrom parents must
    also be present). Used on device where network may be unavailable
    at launch time. Raises FileNotFoundError if the JSON is missing.
    """
    return _resolve_version_tree(cache_root, version_id)


def resolve_version_for_cache(cache_root, version_id: str, *,
                              fetcher: Optional[Fetcher] = None) -> Version:
    """Resolve local metadata and cache any missing official parents or releases."""
    return _resolve_version_tree(cache_root, version_id, fetcher or fetch_json)


def _resolve_version_tree(cache_root, version_id: str,
                          fetcher: Optional[Fetcher] = None) -> Version:
    root = Path(cache_root) / "versions"
    dicts: Dict[str, dict] = {}
    fetched = {}
    manifest = None
    cur = version_id
    while cur:
        if not isinstance(cur, str) or cur in {".", ".."} or any(
                c in cur for c in "/\\\0"):
            raise ValueError(f"invalid version ID {cur!r}")
        if cur in dicts:
            raise ValueError(f"inheritsFrom cycle at {cur!r}")
        path = root / cur / f"{cur}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            metadata_id = data.get("id") if isinstance(data, dict) else None
            if not isinstance(metadata_id, str) or not metadata_id or \
                    metadata_id in {".", ".."} or any(c in metadata_id for c in "/\\\0"):
                raise ValueError(f"invalid version metadata in {path}")
        except (FileNotFoundError, ValueError) as exc:
            if fetcher is None:
                raise
            if manifest is None:
                manifest = load_manifest(fetcher=fetcher)
            entry = manifest.find(cur)
            if entry is None:
                if path.exists():
                    raise ValueError(f"cannot read local version metadata {path}") from exc
                raise FileNotFoundError(
                    f"version {cur!r} is not in the official manifest. "
                    f"Install its loader-generated JSON at {path}.") from exc
            data = fetcher(entry["url"])
            if not isinstance(data, dict) or data.get("id") != cur:
                raise ValueError(f"invalid metadata response for version {cur!r}")
            fetched[path] = data
        dicts[cur] = data
        cur = data.get("inheritsFrom")
    version = resolve_version_from_dicts(version_id, dicts)
    for path, data in fetched.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part",
                                             delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(json.dumps(data).encode("utf-8"))
            os.replace(temp_path, path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
    return version


def resolve_version_from_dicts(version_id: str,
                               versions_by_id: Dict[str, dict]) -> Version:
    """Offline resolution from already-fetched JSON dicts (tests / local cache)."""
    def _rec(vid: str, seen: set) -> Version:
        if vid in seen:
            raise ValueError(f"inheritsFrom cycle at {vid!r}")
        if vid not in versions_by_id:
            raise KeyError(f"unknown version dict: {vid!r}")
        v = Version.from_dict(versions_by_id[vid])
        if v.inherits_from:
            return merge_versions(_rec(v.inherits_from, seen | {vid}), v)
        return v
    return _rec(version_id, set())
