"""Performance profiles for the 1 GB-RAM TrimUI Smart Pro.

Profiles reduce CPU/GPU load for software-ish GL stacks (crusty_glx) and cap
heap at 384M (maxfps/balanced) with SerialGC -- on 1 GB total RAM a parallel
GC + large heap starves the rest of the system.

Version awareness: Mojang's minimum simulationDistance is 5 since 1.18
(and in 26.x). Older versions accept 2..32; we still floor at 5 there for
perf, so the >=5 invariant holds for every profile we emit.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROFILES = ("maxfps", "balanced", "quality")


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


_PROFILE_TABLE: Dict[str, dict] = {
    "maxfps": dict(render_distance=4, simulation_distance=5, max_fps=30,
                   mipmap_levels=0, clouds="off", particles=2,
                   entity_shadows=False, ambient_occlusion=False,
                   biome_blend_radius=1),
    "balanced": dict(render_distance=6, simulation_distance=5, max_fps=60,
                     mipmap_levels=1, clouds="off", particles=2,
                     entity_shadows=False, ambient_occlusion=True,
                     biome_blend_radius=2),
    "quality": dict(render_distance=8, simulation_distance=6, max_fps=120,
                    mipmap_levels=3, clouds="fast", particles=1,
                    entity_shadows=True, ambient_occlusion=True,
                    biome_blend_radius=3),
}


def profile_options(profile: str, version_id: str = "") -> OptimizeOptions:
    if profile not in _PROFILE_TABLE:
        raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES}")
    opts = OptimizeOptions(**_PROFILE_TABLE[profile])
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


def jvm_profile(profile: str) -> JvmProfile:
    if profile == "maxfps":
        return JvmProfile(heap_mb=384, min_heap_mb=256)
    if profile == "balanced":
        return JvmProfile(heap_mb=384, min_heap_mb=256)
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
    raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES + ('trimui',)}")


def options_to_kv(opts: OptimizeOptions) -> Dict[str, str]:
    kv = {
        "renderDistance": str(opts.render_distance),
        "simulationDistance": str(opts.simulation_distance),
        "maxFps": str(opts.max_fps),
        "mipmapLevels": str(opts.mipmap_levels),
        "renderClouds": "false" if opts.clouds == "off" else "true",
        "clouds": opts.clouds,
        "particles": str(opts.particles),
        "glDebugVerbosity": str(opts.gl_debug_verbosity),
        "entityShadows": "true" if opts.entity_shadows else "false",
        "ao": "true" if opts.ambient_occlusion else "false",
        "biomeBlendRadius": str(opts.biome_blend_radius),
    }
    if opts.graphics_mode:
        kv["graphicsMode"] = opts.graphics_mode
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
    existing.update(options_to_kv(opts))
    write_options(path, existing)
    return existing
