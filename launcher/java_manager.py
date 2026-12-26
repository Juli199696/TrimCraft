"""Select Minecraft's Java runtime and install ARM64 Linux Temurin releases."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Callable, List, Optional
from urllib.error import HTTPError

from .downloader import DownloadItem, Downloader, check_space
from .models import fetch_json
from .natives import elf_machine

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
JAVA8_SQUASHFS = "zulu8.86.0.25-ca-jdk8.0.452-linux.squashfs"


def find_java8_squashfs(libs: Path) -> Optional[Path]:
    for directory in (libs, Path("/mnt/mmc/MUOS/PortMaster/libs")):
        candidate = directory / JAVA8_SQUASHFS
        if candidate.is_file():
            return candidate
    return None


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
    m = re.search(r'version\s+"(\d+)', text or "")
    if not m:
        return 0
    return int(m.group(1))


def _temurin_package(major: int) -> tuple[str, str, int]:
    # Adoptium's final ARM64 Java 16 release is also available as a JDK.
    # Keep the exact major for Minecraft versions selecting Java 16.
    image_types = ("jre", "jdk") if major == 16 else ("jre",)
    for image_type in image_types:
        try:
            releases = fetch_json(adoptium_assets_url(major, image_type=image_type)
                                  + "&page_size=1")
        except HTTPError as exc:
            if exc.code != 404:
                raise
            continue
        if not isinstance(releases, list):
            raise ValueError(f"Unexpected Adoptium metadata for Java {major}")
        for release in releases:
            for binary in release.get("binaries", []):
                package = binary.get("package") or {}
                url = package.get("link", "")
                checksum = package.get("checksum", "")
                size = package.get("size", 0)
                if (url.startswith("https://") and package.get("name", "").endswith(".tar.gz")
                        and re.fullmatch(r"[a-fA-F0-9]{64}", checksum)
                        and type(size) is int and size > 0):
                    return url, checksum.lower(), size
    raise RuntimeError(f"No ARM64 Linux Temurin package found for Java {major}.")


def _archive_path(root: Path, name: str) -> Path:
    target = root / name
    if Path(name).is_absolute() or not target.resolve().is_relative_to(root):
        raise ValueError(f"Unsafe runtime archive entry: {name}")
    return target


def _extract_runtime(archive_path: Path, staging: Path) -> Path:
    staging.mkdir()
    staging = staging.resolve()
    with tarfile.open(archive_path, "r:gz") as archive:
        entries = archive.getmembers()
        check_space(staging, sum(member.size for member in entries if member.isfile()))
        # Write regular files before creating links. Archive entries cannot
        # redirect file writes through a symlink.
        for member in entries:
            destination = _archive_path(staging, member.name)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, destination.open("xb") as target:
                    shutil.copyfileobj(source, target, 256 * 1024)
                destination.chmod(0o644 | (member.mode & 0o111))
            elif not (member.issym() or member.islnk()):
                raise ValueError(f"Unsupported runtime archive entry: {member.name}")

        children = list(staging.iterdir())
        if len(children) != 1 or not children[0].is_dir():
            raise ValueError("Temurin archive has an unexpected layout.")
        runtime = children[0]
        for member in entries:
            if member.issym() or member.islnk():
                destination = _archive_path(staging, member.name)
                # Link targets must remain inside the directory after it is
                # moved from its temporary location to its installed path.
                base = destination.parent if member.issym() else staging
                linked = (base / member.linkname).resolve()
                if Path(member.linkname).is_absolute() or not linked.is_relative_to(runtime):
                    raise ValueError(f"Unsafe runtime archive link: {member.name}")
                destination.parent.mkdir(parents=True, exist_ok=True)
                if member.issym():
                    destination.symlink_to(os.path.relpath(linked, destination.parent.resolve()))
                else:
                    os.link(linked, destination)
    return runtime


def install_runtime(major: int, runtime_root: Path, *,
                    progress: Optional[Callable[[str, Optional[float]], None]] = None) -> Path:
    """Download, verify and publish Java under `runtime_root/jre<N>`."""
    if major not in SUPPORTED_MAJORS:
        raise ValueError(f"Java {major} is unsupported.")
    root = Path(runtime_root)
    java = java_executable(root, major)
    destination = java.parent.parent

    def report(message: str, fraction: Optional[float] = None) -> None:
        if progress is not None:
            progress(message, fraction)

    if java.is_file() and os.access(java, os.X_OK):
        report(f"Java {major} is already installed.", 1.0)
        return java
    if destination.is_symlink() or (destination.exists() and
                                   (not destination.is_dir() or any(destination.iterdir()))):
        raise RuntimeError(f"Java {major} directory already exists at {destination}.")

    report(f"Finding Java {major}...")
    url, checksum, size = _temurin_package(major)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".jre{major}-", dir=root) as work_dir:
        work = Path(work_dir)
        archive = work / "runtime.tar.gz"
        report(f"Downloading Java {major}...", 0.0)
        Downloader(root).download_one(
            DownloadItem(url, archive, size=size, label=f"Java {major}"),
            progress=lambda received: report(f"Downloading Java {major}...", received / size))
        report(f"Verifying Java {major}...")
        verified = hashlib.sha256()
        with archive.open("rb") as file:
            for chunk in iter(lambda: file.read(256 * 1024), b""):
                verified.update(chunk)
        if verified.hexdigest() != checksum:
            raise ValueError(f"Checksum mismatch for Java {major}. Please retry.")
        report(f"Extracting Java {major}...")
        runtime = _extract_runtime(archive, work / "extract")
        executable = runtime / "bin" / "java"
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise RuntimeError("Java is not executable. Install runtimes on ext4 with execution enabled.")
        with executable.open("rb") as file:
            if elf_machine(file.read(20)) != "arm64":
                raise ValueError("Temurin archive does not contain an ARM64 Java executable.")
        try:
            runtime.rename(destination)
        except OSError:
            # A second install may have completed while preparing this one.
            if not (java.is_file() and os.access(java, os.X_OK)):
                raise
    report(f"Java {major} installed.", 1.0)
    return java
