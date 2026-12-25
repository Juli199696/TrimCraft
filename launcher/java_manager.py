"""Java runtime selection by version metadata `javaVersion`.

Maps a required major version to the on-device runtime directory name
(jre8/jre17/jre21/jre25, mirroring the existing /opt/minecraft26 and
PortMaster layouts) and builds Adoptium (Temurin) aarch64-glibc download
URLs. This module never downloads a JRE itself during tests; provisioning
is a separate, explicit step (`adoptium_download_url` + Downloader).
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

# Mojang component -> major, for metadata too old/new to carry majorVersion
COMPONENT_MAJOR = {
    "jre-legacy": 8,
    "java-runtime-alpha": 16,
    "java-runtime-beta": 17,
    "java-runtime-gamma": 17,
    "java-runtime-delta": 21,
    "java-runtime-epsilon": 25,
}

SUPPORTED_MAJORS = (8, 16, 17, 21, 25)


def major_for(component: str = "", major: int = 0) -> int:
    if major:
        return int(major)
    return COMPONENT_MAJOR.get(component, 0)


def runtime_dir_name(major: int) -> str:
    """8 -> jre8, 17 -> jre17, 21 -> jre21, 25 -> jre25 (16 -> jre16)."""
    if not major:
        raise ValueError("unknown Java major version (0)")
    return f"jre{int(major)}"


def java_executable(runtime_root: Path, major: int) -> Path:
    return Path(runtime_root) / runtime_dir_name(major) / "bin" / "java"


def find_java(major: int, search_roots: List[Path]) -> Optional[Path]:
    """Locate an existing runtime under any root: <root>/jre<N>/bin/java,
    <root>/java<N>/bin/java, or <root>/bin/java when root itself is jre<N>."""
    name = runtime_dir_name(major)
    for root in search_roots:
        root = Path(root)
        for cand in (root / name / "bin" / "java",
                     root / f"java{major}" / "bin" / "java",
                     root / "bin" / "java" if root.name == name else root / name / "bin" / "java"):
            try:
                if cand.is_file():
                    return cand
            except OSError:
                continue
    return None


def adoptium_binary_url(major: int, os_name: str = "linux", arch: str = "aarch64",
                        image_type: str = "jre", jvm_impl: str = "hotspot",
                        api: str = "adoptium") -> str:
    """Direct 'latest release' binary URL (redirects to the asset).

    aarch64 = ARM64; on muOS (glibc) this is the correct Temurin flavour.
    """
    return (f"https://api.adoptium.net/v3/binary/latest/{int(major)}/ga/"
            f"{os_name}/{arch}/{image_type}/{jvm_impl}/normal/{api}")


def adoptium_assets_url(major: int, os_name: str = "linux", arch: str = "aarch64",
                        image_type: str = "jre") -> str:
    """JSON API listing releases/assets (pick the .tar.gz asset from here)."""
    return (f"https://api.adoptium.net/v3/assets/feature_releases/{int(major)}/ga"
            f"?architecture={arch}&os={os_name}&image_type={image_type}"
            f"&jvm_impl=hotspot&heap_size=normal")


def temurin_archive_url(major: int, version: str, os_name: str = "linux",
                        arch: str = "aarch64", image_type: str = "jre") -> str:
    """Pinned GitHub-release archive URL for a concrete Temurin version,
    e.g. temurin_archive_url(21, '21.0.5+11') ->
    .../jdk21.0.5%2B11/OpenJDK21U-jre_aarch64_linux_hotspot_21.0.5_11.tar.gz
    (kept as a builder only; tests must not download it)."""
    tag = version.replace("+", "%2B")
    suffix = version.replace("+", "_")
    return (f"https://github.com/adoptium/temurin{int(major)}-binaries/releases/"
            f"download/jdk{tag}/OpenJDK{major}U-{image_type}_{arch}_{os_name}"
            f"_hotspot_{suffix}.tar.gz")


def parse_java_version_output(text: str) -> int:
    """Parse `java -version` stderr ('openjdk version "17.0.12" ...') -> major."""
    import re
    m = re.search(r'version\s+"(\d+)', text or "")
    if not m:
        return 0
    return int(m.group(1))
