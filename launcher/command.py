"""Launch-command construction (legacy + modern argument styles).

Never executes anything: returns a LaunchPlan (argv + env + cwd) that the
device UI layer may run. Placeholder substitution mirrors the vanilla
launcher's `${...}` tokens.
"""
from __future__ import annotations

import hashlib
import shlex
import uuid as _uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import optimizer as _opt
from .downloader import library_dest, logging_download, native_override_path
from .java_manager import major_for
from .models import PlatformInfo, Version
from .natives import preferred_libraries, select_native_artifacts

LAUNCHER_NAME = "TrimCraft"
LAUNCHER_VERSION = "0.1.0"

# device graphics backends (bind-mounted patched libGL.so, set up by the
# port/UI layer): 26.4.1 -> crusty_glx_core4es, 1.12.2 -> crusty_glx_gl4es
GRAPHICS_BACKEND_FOR = {
    "crusty_glx_core4es": "core4es",   # GL 4.x-ES translation (modern)
    "crusty_glx_gl4es": "gl4es",       # GL 1.x-2.x translation (legacy Forge)
}


@dataclass
class AuthProfile:
    username: str = "Player"
    uuid: str = ""
    access_token: str = "offline"
    user_type: str = "offline"       # offline | msa (msa handled by UI layer)
    xuid: str = ""
    client_id: str = ""


def offline_uuid(username: str) -> str:
    """Mojang offline-mode UUID: MD5("OfflinePlayer:<name>"), v3 bits set."""
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{username}".encode()).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(_uuid.UUID(bytes=bytes(digest)))


def offline_profile(username: str = "Player") -> AuthProfile:
    return AuthProfile(username=username, uuid=offline_uuid(username),
                       access_token="offline", user_type="offline")


@dataclass
class LaunchOptions:
    java_exe: str = "java"
    game_dir: str = "."
    cache_root: str = "cache"
    auth: Optional[AuthProfile] = None
    width: Optional[int] = None
    height: Optional[int] = None
    jvm_profile: str = "balanced"
    extra_jvm_args: List[str] = field(default_factory=list)
    extra_game_args: List[str] = field(default_factory=list)
    graphics_backend: Optional[str] = None     # crusty_glx_core4es | crusty_glx_gl4es
    graphics_lib_dir: Optional[str] = None     # dir with patched libGL.so
    natives_dir: Optional[str] = None
    features: Dict[str, bool] = field(default_factory=dict)
    quick_play_multiplayer: str = ""           # server address for ${quickPlayMultiplayer}


@dataclass
class LaunchPlan:
    argv: List[str]
    env: Dict[str, str]
    cwd: str
    version_id: str

    def shell(self) -> str:
        return shlex.join(self.argv)


def _classpath(version: Version, cache: Path, plat: PlatformInfo) -> List[str]:
    paths: List[str] = []
    client_jar = cache / "versions" / version.id / f"{version.id}.jar"
    for lib in preferred_libraries(version, plat):
        art = lib.artifact_obj()
        if art is None:
            continue                       # classifiers-only library (LWJGL2 platform)
        if lib.is_native_only():
            # Modern standalone natives artifact (downloads.artifact with
            # a natives-* classifier in the name): the official launcher
            # puts these JARs on the classpath and LWJGL self-extracts
            # the .so files. Legacy classifiers-dict natives (no plain
            # artifact) are extracted by the launcher instead — handled
            # above by the artifact check. See crash 04:09:19 regression.
            if select_native_artifacts(lib, plat):
                override = native_override_path(cache, lib, lib.classifier or "", plat)
                paths.append(str(override or library_dest(cache, lib, lib.classifier)))
            continue
        paths.append(str(library_dest(cache, lib)))
    paths.append(str(client_jar))
    return paths


def _expand(token: str, mapping: Dict[str, str]) -> str:
    out = token
    for k, v in mapping.items():
        out = out.replace("${" + k + "}", v)
    return out


def _expand_args(items, mapping: Dict[str, str], plat: PlatformInfo,
                 features: Dict[str, bool]) -> List[str]:
    out: List[str] = []
    for item in items or []:
        if isinstance(item, str):
            out.append(_expand(item, mapping))
        elif isinstance(item, dict):
            from .models import rules_allow
            if rules_allow(item.get("rules") or [], plat, features):
                val = item.get("value")
                if isinstance(val, list):
                    out.extend(_expand(v, mapping) for v in val)
                elif val is not None:
                    out.append(_expand(str(val), mapping))
    return out


def build_command(version: Version, options: Optional[LaunchOptions] = None,
                  plat: Optional[PlatformInfo] = None) -> LaunchPlan:
    opts = options or LaunchOptions()
    plat = plat or PlatformInfo.host()
    auth = opts.auth or offline_profile()
    cache = Path(opts.cache_root)
    game_dir = Path(opts.game_dir)
    natives_dir = Path(opts.natives_dir) if opts.natives_dir else \
        cache / "versions" / version.id / "natives"
    assets_root = cache / "assets"
    classpath = _classpath(version, cache, plat)
    sep = os_sep(plat)

    width = str(opts.width) if opts.width else "854"
    height = str(opts.height) if opts.height else "480"
    mapping = {
        "auth_player_name": auth.username,
        "auth_uuid": auth.uuid or offline_uuid(auth.username),
        "auth_access_token": auth.access_token,
        "auth_session": auth.access_token,
        "auth_xuid": auth.xuid,
        "clientid": auth.client_id,
        "user_type": auth.user_type,
        "version_name": version.id,
        "version_type": version.type or "release",
        "game_directory": str(game_dir),
        "assets_root": str(assets_root),
        "game_assets": str(assets_root),
        "assets_index_name": version.asset_index_id,
        "resolution_width": width,
        "resolution_height": height,
        "launcher_name": LAUNCHER_NAME,
        "launcher_version": LAUNCHER_VERSION,
        "classpath_separator": sep,
        "path_separator": sep,
        "library_directory": str(cache / "libraries"),
        "natives_directory": str(natives_dir),
        "classpath": sep.join(classpath),
        "class_path": sep.join(classpath),
        "user_properties": "{}",
        "quick_play_singleplayer": "",
        "quick_play_multiplayer": opts.quick_play_multiplayer or "",
        "quickPlayMultiplayer": opts.quick_play_multiplayer or "",
        "quickPlayPath": "",
        "quick_play_realms": "",
    }

    major = major_for(version.java_component, version.java_major) or 8
    jvm_prof = _opt.jvm_profile(opts.jvm_profile, java_major=major)
    argv: List[str] = [opts.java_exe]
    argv += jvm_prof.jvm_args()
    argv += list(opts.extra_jvm_args)
    logging = logging_download(version, cache)
    logging_arg = version.client_logging.get("argument")
    if logging and logging_arg and logging.dest.is_file():
        argv.append(logging_arg.replace("${path}", str(logging.dest)))

    if version.is_modern:
        jvm_items = version.arguments.get("jvm") or []
        argv += _expand_args(jvm_items, mapping, plat, opts.features)
        if not any("java.library.path" in a or "natives_directory" in str(a)
                   for a in argv):
            argv.append(f"-Djava.library.path={natives_dir}")
        if not any(flag in argv for flag in ("-cp", "-classpath", "--class-path")):
            argv += ["-cp", sep.join(classpath)]
        argv.append(version.main_class)
        argv += _expand_args(version.arguments.get("game") or [], mapping,
                             plat, opts.features)
    else:
        argv.append(f"-Djava.library.path={natives_dir}")
        argv.append("-DTrimCraft.natives=" + str(natives_dir))
        # Legacy (1.12.2-Forge / 1.7.10) JVM props from the proven
        # legacy start scripts; harmless for vanilla legacy too.
        argv += [
            "-Dfile.encoding=UTF-8",
            "-Dsun.stdout.encoding=UTF-8",
            "-Dsun.stderr.encoding=UTF-8",
            "-Dlog4j2.formatMsgNoLookups=true",
            "-Duser.home=null",
            "-Dfml.ignoreInvalidMinecraftCertificates=true",
            "-Dfml.ignorePatchDiscrepancies=true",
            f"-Dminecraft.client.jar={cache}/versions/{version.id}/{version.id}.jar",
        ]
        _log4j = cache / "versions" / version.id / "log4j2.xml"
        if _log4j.is_file() and not (logging and logging_arg and logging.dest.is_file()):
            argv.append(f"-Dlog4j.configurationFile={_log4j}")
        argv += ["-cp", sep.join(classpath), version.main_class]
        legacy = version.minecraft_arguments or (
            "--username ${auth_player_name} --version ${version_name} "
            "--gameDirectory ${game_directory} --assetsDir ${assets_root} "
            "--assetIndex ${assets_index_name} --uuid ${auth_uuid} "
            "--accessToken ${auth_access_token} --userType ${user_type} "
            "--versionType ${version_type}")
        argv += [_expand(t, mapping) for t in shlex.split(legacy)]

    if opts.width and not any(a == "--width" for a in argv):
        argv += ["--width", str(opts.width)]
    if opts.height and not any(a == "--height" for a in argv):
        argv += ["--height", str(opts.height)]
    argv += list(opts.extra_game_args)

    env: Dict[str, str] = {}
    if opts.graphics_backend:
        env["TRIMCRAFT_GRAPHICS_BACKEND"] = opts.graphics_backend
        if opts.graphics_lib_dir:
            import os as _os
            prev = _os.environ.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = opts.graphics_lib_dir + (":" + prev if prev else "")
    return LaunchPlan(argv=argv, env=env, cwd=str(game_dir),
                      version_id=version.id)


def os_sep(plat: PlatformInfo) -> str:
    return ";" if plat.os_name == "windows" else ":"


def suggested_graphics_backend(version_id: str) -> Optional[str]:
    v = _opt.parse_version_tuple(version_id)
    if v and v[0] >= 26:
        return "crusty_glx_core4es"
    if v and (v[0], v[1] if len(v) > 1 else 0) >= (1, 13):
        return "crusty_glx_core4es"
    return "crusty_glx_gl4es"
