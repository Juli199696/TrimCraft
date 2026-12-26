"""Native classifier selection for linux/arm64 (TrimUI Smart Pro).

Two metadata eras:
* legacy (<=1.12.x / LWJGL2): one library with downloads.classifiers and a
  `natives` template map, e.g. {"natives-linux": "natives-linux-${arch}"}? In
  practice classifier keys are literal: natives-linux/-windows/-osx. The
  linux jar shipped by Mojang/Forge is x86(-64) only -> on ARM64 it must be
  stripped/replaced by a port-side arm64 jar (override map hook) or the game
  will fail to load natives. We never silently include x86 .so classifiers
  when the target arch is arm64 unless the caller opts in.
* modern (>=1.13, LWJGL3; 26.x likewise): standalone libraries whose name
  carries the classifier, e.g. org.lwjgl:lwjgl:3.x:natives-linux, each gated
  by os rules. `natives-linux` on 26.4.1 is the single linux build; its ELF
  arch is verified at extract time (see elf_machine / extract_native_jar).
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .models import Artifact, Library, PlatformInfo, Version

# Port-side replacements for legacy x86-only natives, keyed by
# (group, artifact). Values are (classifier, local jar path or URL) supplied
# by the device/port layer; empty by default so we strip instead of pretend.
ARM64_NATIVE_OVERRIDES: Dict[tuple, tuple] = {}


@dataclass
class NativeSelection:
    artifact: Artifact
    library: Library
    classifier: str
    is_native: bool = True
    warnings: List[str] = field(default_factory=list)


def _arch_token(arch: str) -> str:
    return {"x86_64": "64", "arm64": "arm64"}.get(arch, arch)


def legacy_classifier_candidates(plat: PlatformInfo) -> List[str]:
    cands = []
    base = f"natives-{plat.os_name}"
    if plat.os_name == "linux":
        if plat.arch == "arm64":
            cands += ["natives-linux-arm64", "natives-linux-aarch64", base]
        elif plat.arch == "x86_64":
            cands += ["natives-linux-x86_64", base]
        else:
            cands += [base]
    elif plat.os_name == "osx":
        cands += ["natives-osx-arm64" if plat.arch == "arm64" else base, base,
                  "natives-macos-arm64" if plat.arch == "arm64" else "natives-macos"]
    else:
        cands += [base + ("-arm64" if plat.arch == "arm64" else "")]
    # dedup, keep order
    out: List[str] = []
    for c in cands:
        if c and c not in out:
            out.append(c)
    return out


def is_x86_classifier(classifier: str) -> bool:
    c = classifier.lower()
    return ("x86_64" in c or c.endswith("-x86") or "natives-windows" in c
            or "natives-osx" in c or "natives-macos" in c)


def select_native_artifacts(lib: Library, plat: PlatformInfo,
                            allow_x86_on_arm64: bool = False) -> List[NativeSelection]:
    """Artifacts of *lib* that are natives for *plat* (rules already checked
    by caller for the plain artifact; classifier libraries are re-checked)."""
    out: List[NativeSelection] = []
    classifiers = lib.downloads.get("classifiers") or {}

    # modern standalone native library (classifier in the name)
    if lib.is_native_only():
        if not lib.is_allowed(plat):
            return out
        art = lib.artifact_obj()
        if art is None:
            return out
        c = lib.classifier or ""
        # Normal play does not enable the optional Tracy profiler. Mojang's
        # Linux JTracy archive is not required on the handheld.
        if (plat.os_name == "linux" and plat.arch == "arm64"
                and (lib.group, lib.artifact) == ("com.mojang", "jtracy")):
            return out
        if c in legacy_classifier_candidates(plat):
            out.append(NativeSelection(art, lib, c))
        return out

    # legacy classifiers dict
    if classifiers:
        wanted: List[str] = []
        for tmpl in legacy_classifier_candidates(plat):
            # natives template may contain ${arch}
            resolved = (lib.natives.get(tmpl) if lib.natives else None) or tmpl
            resolved = resolved.replace("${arch}", _arch_token(plat.arch))
            wanted.append(resolved)
        for key in wanted:
            if key in classifiers:
                c = key
                # Classifiers-dict era (LWJGL2 / early LWJGL3): the single
                # natives-linux jar is built for x86(_64) only -- it does not
                # say so in its name. On arm64, any such classifier without
                # an explicit arm64/aarch64 marker must be stripped (the
                # ELF check at extract time is the second line of defence).
                _arm64_unmarked = plat.arch == "arm64" and \
                    "arm64" not in c and "aarch64" not in c
                if plat.arch == "arm64" and (is_x86_classifier(c)
                                             or _arm64_unmarked) \
                        and not allow_x86_on_arm64:
                    # legacy linux natives are x86; strip on arm64 and warn,
                    # unless a port override is registered for this library
                    ov = ARM64_NATIVE_OVERRIDES.get((lib.group, lib.artifact))
                    if ov:
                        oc, opath = ov
                        out.append(NativeSelection(
                            Artifact(url="", path=str(opath)), lib, oc,
                            warnings=[f"using ARM64 native override for {lib.name}"]))
                    else:
                        out.append(NativeSelection(
                            Artifact.from_dict(classifiers[c]), lib, c,
                            is_native=False,
                            warnings=[f"stripped x86 native classifier {c!r} for "
                                      f"{lib.name} on arm64 (no override registered)"]))
                    return out
                out.append(NativeSelection(Artifact.from_dict(classifiers[c]), lib, c))
                return out
    return out


def preferred_libraries(version: Version, plat: PlatformInfo) -> List[Library]:
    """Prefer architecture-specific native jars over their generic siblings."""
    libraries = version.allowed_libraries(plat)
    candidates = legacy_classifier_candidates(plat)
    if plat.os_name != "linux" or plat.arch not in {"arm64", "x86_64"}:
        return libraries
    explicit = {(lib.group, lib.artifact, lib.version) for lib in libraries
                if lib.classifier in candidates and lib.classifier != "natives-linux"}
    return [lib for lib in libraries
            if lib.classifier != "natives-linux" or
            (lib.group, lib.artifact, lib.version) not in explicit]


def native_jar_supports(path: Path, expected_arch: str) -> bool:
    """Check ELF headers in a Linux native jar without extracting it."""
    with zipfile.ZipFile(path) as jar:
        for info in jar.infolist():
            if ".so" in info.filename.rsplit("/", 1)[-1]:
                with jar.open(info) as lib:
                    if elf_machine(lib.read(20)) == expected_arch:
                        return True
    return False


ELF_MACHINES = {3: "x86", 62: "x86_64", 183: "arm64", 40: "arm"}


def elf_machine(blob: bytes) -> Optional[str]:
    """ELF e_machine -> arch name, or None if not ELF / unknown."""
    if len(blob) < 20 or blob[:4] != b"\x7fELF":
        return None
    endian = blob[5]
    raw = blob[18:20]
    machine = int.from_bytes(raw, "little" if endian == 1 else "big")
    return ELF_MACHINES.get(machine, f"machine-{machine}")


@dataclass
class ExtractReport:
    extracted: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def extract_native_jar(jar_path, dest_dir, ignore=(),
                       expected_arch: Optional[str] = None) -> ExtractReport:
    """Extract a natives jar. Skips `ignore` prefixes; when expected_arch is
    given, .so files whose ELF arch mismatches are skipped + warned about
    (this is the x86-strip step for LWJGL2-era jars on ARM64)."""
    report = ExtractReport()
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(jar_path)) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/") or any(name.startswith(p) for p in ignore):
                report.skipped.append(name)
                continue
            if expected_arch and (name.endswith(".so") or name.endswith(".dynlib")):
                head = zf.read(info)[:20]
                arch = elf_machine(head + b"\x00" * 4)
                if arch and arch != expected_arch:
                    report.skipped.append(name)
                    report.warnings.append(
                        f"skipped {name}: ELF arch {arch} != {expected_arch}")
                    continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))
            report.extracted.append(name)
    return report
