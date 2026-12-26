"""Minecraft performance profiles for the 1 GB RAM TrimUI Smart Pro.

The profiles use Serial GC and limit heap size to reserve memory for the
graphics stack and operating system. Video defaults use each release's
options.txt format. Minecraft 1.18 and later require simulation distance
of at least five chunks.
"""
from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROFILES = ("maxfps", "balanced", "quality", "trimui")


def parse_version_tuple(version_id: str) -> Tuple[int, ...]:
    parts = []
    for tok in str(version_id).replace("-", ".").split("."):
        digits = ""
        for ch in tok:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def min_simulation_distance(version_id: str) -> int:
    """5 for >=1.18 and for 26.x (year-versioning); 2 for older."""
    v = parse_version_tuple(version_id)
    if v and v[0] >= 26:
        return 5
    if len(v) >= 2 and (v[0], v[1]) >= (1, 18):
        return 5
    return 2


@dataclass
class OptimizeOptions:
    render_distance: int = 4
    simulation_distance: int = 5
    max_fps: int = 30
    mipmap_levels: int = 0
    clouds: str = "off"              # on | fast | off
    particles: int = 2               # 0 all, 1 decreased, 2 minimal
    gl_debug_verbosity: int = 0
    entity_shadows: bool = False
    ambient_occlusion: bool = False
    biome_blend_radius: int = 1
    graphics_mode: Optional[str] = None   # fast | fancy (older versions)
    entity_distance: float = 1.0


_PROFILE_TABLE: Dict[str, dict] = {
    "maxfps": dict(render_distance=4, simulation_distance=5, max_fps=30,
                   mipmap_levels=0, clouds="off", particles=2,
                   entity_shadows=False, ambient_occlusion=False,
                   biome_blend_radius=0, entity_distance=0.5,
                   graphics_mode="fast"),
    "balanced": dict(render_distance=6, simulation_distance=5, max_fps=60,
                     mipmap_levels=1, clouds="off", particles=2,
                     entity_shadows=False, ambient_occlusion=True,
                     biome_blend_radius=1, entity_distance=0.75,
                     graphics_mode="fast"),
    "quality": dict(render_distance=8, simulation_distance=6, max_fps=60,
                    mipmap_levels=3, clouds="fast", particles=1,
                    entity_shadows=True, ambient_occlusion=True,
                    biome_blend_radius=2, graphics_mode="fancy"),
}


def profile_options(profile: str, version_id: str = "") -> OptimizeOptions:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES}")
    version = parse_version_tuple(version_id)
    modern_low = version[0] >= 26 and profile == "balanced"
    preset = "maxfps" if profile == "trimui" or modern_low else profile
    opts = OptimizeOptions(**_PROFILE_TABLE[preset])
    if preset == "maxfps" and ((1, 7) <= version < (1, 13) or version >= (26,)):
        opts.render_distance = 2
    validate_options(opts, version_id)
    return opts


def validate_options(opts: OptimizeOptions, version_id: str = "") -> None:
    floor = min_simulation_distance(version_id) if version_id else 5
    if opts.simulation_distance < floor:
        raise ValueError(
            f"simulationDistance {opts.simulation_distance} < minimum {floor} "
            f"for version {version_id!r}")
    if not (2 <= opts.render_distance <= 32):
        raise ValueError(f"renderDistance out of range: {opts.render_distance}")
    if opts.simulation_distance > 32:
        raise ValueError(f"simulationDistance out of range: {opts.simulation_distance}")
    if opts.max_fps < 10 or opts.max_fps > 260:
        raise ValueError(f"maxFps out of range: {opts.max_fps}")
    if not (0 <= opts.mipmap_levels <= 4):
        raise ValueError(f"mipmapLevels out of range: {opts.mipmap_levels}")
    if opts.clouds not in ("on", "fast", "off"):
        raise ValueError(f"clouds out of range: {opts.clouds!r}")
    if opts.particles not in (0, 1, 2):
        raise ValueError(f"particles out of range: {opts.particles}")
    if opts.gl_debug_verbosity not in (0, 1, 2):
        raise ValueError(f"glDebugVerbosity out of range: {opts.gl_debug_verbosity}")
    if not (0 <= opts.biome_blend_radius <= 7):
        raise ValueError(f"biomeBlendRadius out of range: {opts.biome_blend_radius}")
    if not (0.5 <= opts.entity_distance <= 5):
        raise ValueError(f"entityDistanceScaling out of range: {opts.entity_distance}")


@dataclass
class JvmProfile:
    heap_mb: int = 384
    min_heap_mb: int = 256
    gc: str = "SerialGC"
    extra: List[str] = field(default_factory=list)

    def jvm_args(self) -> List[str]:
        args = [f"-Xms{self.min_heap_mb}M", f"-Xmx{self.heap_mb}M",
                f"-XX:+Use{self.gc}"]
        return args + list(self.extra)


def jvm_profile(profile: str, java_major: int = 25) -> JvmProfile:
    if profile in ("maxfps", "balanced") or (profile == "trimui" and java_major < 25):
        return JvmProfile(heap_mb=384, min_heap_mb=128)
    if profile == "quality":
        return JvmProfile(heap_mb=512, min_heap_mb=384)
    if profile == "trimui":
        # Device-verified on TrimUI (26.4.1 reaches menu): 448M heap with
        # frontend suspended + swap on. See docs/MEMORY_OPTIMIZATION.md.
        # NOTE: UseCompactObjectHeaders requires Java 25 — only use this
        # profile with modern (26.x) instances.
        # Metaspace 128M was PROVEN too small: world load died with
        # OutOfMemoryError: Metaspace defining Netty classes (04:04:55).
        return JvmProfile(heap_mb=448, min_heap_mb=256, extra=[
            "-XX:MaxMetaspaceSize=256M",
            "-XX:ReservedCodeCacheSize=64M",
            "-XX:+DisableExplicitGC",
            "-XX:+UseCompactObjectHeaders",
            "-Xss512k",
        ])
    raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES}")


def options_to_kv(opts: OptimizeOptions, version_id: str = "") -> Dict[str, str]:
    # With no target version, use the current release's option names.
    version = parse_version_tuple(version_id) if version_id else (26, 4)
    ao = json.dumps(opts.ambient_occlusion) if version >= (1, 19, 3) else (
        "2" if opts.ambient_occlusion else "0")
    clouds = {"off": "false", "fast": "fast", "on": "true"}[opts.clouds]
    kv = {
        "renderDistance": str(opts.render_distance),
        "maxFps": str(opts.max_fps),
        "mipmapLevels": str(opts.mipmap_levels),
        "particles": str(opts.particles),
        "glDebugVerbosity": str(opts.gl_debug_verbosity),
        "ao": ao,
    }
    if version < (1, 8):
        kv["clouds"] = json.dumps(opts.clouds != "off")
    elif version < (1, 19):
        kv["renderClouds"] = clouds
    else:
        kv["renderClouds"] = json.dumps(clouds)
    if version >= (1, 8, 1):
        kv["entityShadows"] = json.dumps(opts.entity_shadows)
    if version >= (1, 13):
        kv["biomeBlendRadius"] = str(opts.biome_blend_radius)
    if version >= (1, 16):
        kv["entityDistanceScaling"] = str(opts.entity_distance)
    if version >= (1, 18):
        kv["simulationDistance"] = str(opts.simulation_distance)
    if version == (26, 4, 1) and opts.graphics_mode == "fast":
        kv.update(forceUnicodeFont="false", preferredGraphicsBackend=json.dumps("opengl"),
                  menuBackgroundBlurriness="0", panoramaScrollSpeed="0.0",
                  chunkSectionFadeInTime="0.0")
    if opts.graphics_mode:
        if version < (1, 16):
            kv["fancyGraphics"] = json.dumps(opts.graphics_mode == "fancy")
        elif version < (1, 21, 11):
            kv["graphicsMode"] = "1" if opts.graphics_mode == "fancy" else "0"
        else:
            kv["graphicsPreset"] = json.dumps("custom")
            kv["improvedTransparency"] = "false"
            if opts.graphics_mode == "fast":
                kv.update(cutoutLeaves="false", textureFiltering="0", weatherRadius="3",
                          vignette="false")
    return kv


def read_options(path) -> Dict[str, str]:
    p = Path(path)
    out: Dict[str, str] = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def write_options(path, kv: Dict[str, str]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(f"{k}:{v}\n" for k, v in kv.items()), encoding="utf-8")


def apply_profile(game_dir, profile: str, version_id: str = "") -> Dict[str, str]:
    """Merge a profile into <gameDir>/options.txt, preserving unknown keys."""
    opts = profile_options(profile, version_id)
    path = Path(game_dir) / "options.txt"
    existing = read_options(path)
    existing.update(options_to_kv(opts, version_id))
    write_options(path, existing)
    return existing


def initialize_options(game_dir, profile: str, version_id: str,
                       *, client_jar: Optional[Path] = None) -> bool:
    """Write handheld defaults once, preserving existing options byte-for-byte."""
    path = Path(game_dir) / "options.txt"
    if path.exists():
        return False
    version = parse_version_tuple(version_id)
    data_version = 1343 if version[:3] == (1, 12, 2) else None
    if client_jar is not None and version >= (1, 14):
        try:
            with zipfile.ZipFile(client_jar) as jar:
                # The embedded metadata is small. A locally installed custom
                # client without it can still start with standard defaults.
                with jar.open("version.json") as metadata:
                    value = json.loads(metadata.read(65536)).get("world_version")
            if type(value) is int and value > 0:
                data_version = value
        except (OSError, KeyError, ValueError, AttributeError, zipfile.BadZipFile):
            pass

    kv = {"version": str(data_version)} if data_version is not None else {}
    kv.update(options_to_kv(profile_options(profile, version_id), version_id))
    kv.update(fullscreen="false", enableVsync="false")
    if version >= (26, 2):
        kv["preferredGraphicsBackend"] = json.dumps("opengl")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write("".join(f"{key}:{value}\n" for key, value in kv.items()))
    except FileExistsError:
        return False
    return True
