"""TrimCraft CLI (core only -- no UI, never launches the game itself
unless invoked through bootstrap.launch by the device entry script).

  python3 -m launcher.main resolve 1.12.2
  python3 -m launcher.main resolve 26.4.1
  python3 -m launcher.main download 1.12.2 --dry-run     (default: dry-run)
  python3 -m launcher.main download 1.12.2 --execute --cache <dir>
  python3 -m launcher.main plan-command 26.4.1 --username Player --width 854 --height 480
  python3 -m launcher.main forge 1.12.2
  python3 -m launcher.main fabric 1.20.1
  python3 -m launcher.main neoforge 21.1.200
  python3 -m launcher.main bootstrap-plan --backend crusty_glx_core4es
"""
from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from . import bootstrap as _boot
from .command import build_command, offline_profile, suggested_graphics_backend, AuthProfile, LaunchOptions
from .downloader import (Downloader, asset_objects, plan_downloads,
                         read_asset_downloads)
from .java_manager import (adoptium_binary_url, find_java, major_for,
                           runtime_dir_name)
from .models import (PlatformInfo, load_manifest, resolve_version,
                     resolve_version_cached, resolve_version_for_cache)
from .natives import select_native_artifacts


def _plat(args) -> PlatformInfo:
    return PlatformInfo.host().override(
        os_name=getattr(args, "os", None), arch=getattr(args, "arch", None))


def _resolve(version_id: str, args):
    man = load_manifest()
    return resolve_version(version_id, man)


def cmd_resolve(args) -> int:
    ver = _resolve(args.version, args)
    plat = _plat(args)
    allowed = ver.allowed_libraries(plat)
    natives = []
    for lib in allowed:
        for sel in select_native_artifacts(lib, plat):
            natives.append(f"{lib.name} -> {sel.classifier}"
                           + (f" [warning: {'; '.join(sel.warnings)}]" if sel.warnings else ""))
    major = major_for(ver.java_component, ver.java_major)
    client = ver.downloads.get("client")
    print(f"version:        {ver.id} ({ver.type})")
    print(f"mainClass:      {ver.main_class}")
    print(f"javaVersion:    component={ver.java_component or '-'} major={ver.java_major}"
          f" -> runtime {runtime_dir_name(major) if major else '(unknown)'}")
    if major:
        print(f"adoptium jre{major} (aarch64): {adoptium_binary_url(major)}")
    print(f"client jar:     {client.size if client else 0} bytes sha1={client.sha1 if client else '-'}")
    print(f"assetIndex:     {ver.asset_index_id} totalSize={ver.asset_index.get('totalSize', 0)}")
    print(f"arguments:      {'modern' if ver.is_modern else 'legacy'}")
    print(f"libraries:      {len(ver.libraries)} total, {len(allowed)} allowed for {plat.os_name}/{plat.arch}")
    print(f"natives ({plat.os_name}/{plat.arch}):")
    for n in natives:
        print(f"  {n}")
    print(f"suggested graphics backend: {suggested_graphics_backend(ver.id)}")
    return 0


def cmd_download(args) -> int:
    plat = _plat(args)
    cache = Path(args.cache) if args.cache else \
        _boot.TrimCraftPaths.resolve().cache
    execute = args.execute
    if execute:
        ver = resolve_version_for_cache(cache, args.version)
    else:
        try:
            ver = resolve_version_cached(cache, args.version)
        except FileNotFoundError:
            ver = _resolve(args.version, args)
    items = plan_downloads(ver, cache, plat)
    index = next((item for item in items if item.kind == "asset-index"), None)
    if args.assets and not execute:
        from .models import fetch_json
        if index is not None:
            try:
                items.extend(read_asset_downloads(cache, index))
            except (OSError, ValueError):
                items.extend(asset_objects(cache, fetch_json(index.url)))
    total = sum(i.size for i in items)
    print(f"plan for {ver.id}: {len(items)} files, {total} bytes "
          f"({'EXECUTING' if execute else 'dry-run'}) cache={cache}")
    for it in items:
        present = "have" if it.dest.is_file() else "need"
        print(f"  [{present}] {it.kind:12s} {it.size:>10}  sha1={it.sha1 or '-':40s} {it.dest}")
    if not execute:
        print("(dry-run; pass --execute to download)")
        return 0
    downloader = Downloader(cache)
    result = downloader.install(items)
    print(f"downloaded {len(result.downloaded)} ({result.total_bytes} bytes), "
          f"skipped {len(result.skipped)} already-valid")
    return 0


def cmd_plan_command(args) -> int:
    ver = _resolve(args.version, args)
    plat = _plat(args)
    paths = _boot.TrimCraftPaths.resolve()
    cache = Path(args.cache) if args.cache else paths.cache
    major = major_for(ver.java_component, ver.java_major)
    java_exe = args.java
    if not java_exe and major:
        found = find_java(major, [paths.runtimes, Path("/opt"), Path("/usr/lib/jvm")])
        java_exe = str(found) if found else str(paths.runtimes / runtime_dir_name(major) / "bin" / "java")
    auth = offline_profile(args.username)
    if args.uuid:
        auth.uuid = args.uuid
    if args.access_token:
        auth.access_token = args.access_token
        auth.user_type = "msa"
    game_dir = args.game_dir or str(paths.instances / args.instance / "game")
    plan = build_command(ver, LaunchOptions(
        java_exe=java_exe or "java", game_dir=game_dir, cache_root=str(cache),
        auth=auth, width=args.width, height=args.height,
        jvm_profile=args.profile,
        graphics_backend=args.graphics_backend or suggested_graphics_backend(ver.id),
        graphics_lib_dir=args.graphics_lib_dir), plat)
    if args.json:
        print(json.dumps({"argv": plan.argv, "env": plan.env, "cwd": plan.cwd,
                          "shell": plan.shell()}, indent=2))
    else:
        print(plan.shell())
        for k, v in plan.env.items():
            print(f"# env {k}={v}")
        print(f"# cwd {plan.cwd}")
    return 0


def cmd_forge(args) -> int:
    from .forge import resolve_forge
    b = resolve_forge(args.version)
    print(f"forge {b.version} recommended={b.recommended}")
    print(f"installer: {b.installer_url}")
    print(f"universal: {b.universal_url}")
    print("(installer execution is a PC-side generation step; see forge.py)")
    return 0


def cmd_fabric(args) -> int:
    from .loaders import resolve_fabric
    b = resolve_fabric(args.version)
    print(f"fabric loader {b.loader_version} for {args.version} "
          f"(intermediary {b.intermediary_version})")
    print(f"profile: {b.profile_url}")
    print(f"loader jar: {b.loader_jar_url}")
    return 0


def cmd_neoforge(args) -> int:
    from .loaders import resolve_neoforge
    b = resolve_neoforge(args.version)
    print(f"neoforge {b.version}")
    print(f"installer: {b.installer_url}")
    print("(installer execution is a PC-side generation step; see loaders.py)")
    return 0


def cmd_bootstrap_plan(args) -> int:
    paths = _boot.TrimCraftPaths.resolve()
    plan = _boot.build_bootstrap_plan(paths, backend=args.backend or "",
                                      env={})
    print(f"TRIMCRAFT_HOME={paths.home}")
    print(f"cache={paths.cache} runtimes={paths.runtimes} instances={paths.instances}")
    print(f"weston squashfs: {paths.weston_squashfs or '(not found)'}")
    for step in plan.mounts:
        print(f"mount: {' '.join(step.argv)}")
    for k, v in sorted(plan.env.items()):
        print(f"# env {k}={v}")
    for w in plan.warnings:
        print(f"# warning: {w}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="trimcraft", description=__doc__)
    p.add_argument("--os", choices=["linux", "osx", "windows"], default=None,
                   help="override target OS for resolution (default: host)")
    p.add_argument("--arch", choices=["arm64", "x86_64", "x86"], default=None,
                   help="override target arch (default: host; device is arm64)")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("resolve", help="resolve a version from piston-meta manifest v2")
    r.add_argument("version")
    r.set_defaults(func=cmd_resolve)

    d = sub.add_parser("download", help="print/download the shared-cache file plan")
    d.add_argument("version")
    d.add_argument("--cache", default=None)
    mode = d.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print plan only (default)")
    mode.add_argument("--execute", action="store_true", help="download game files and assets")
    d.add_argument("--assets", action="store_true", help="include asset objects in dry-run output")
    d.set_defaults(func=cmd_download)

    c = sub.add_parser("plan-command", help="print the java argv without running it")
    c.add_argument("version")
    c.add_argument("--cache", default=None)
    c.add_argument("--java", default=None)
    c.add_argument("--username", default="Player")
    c.add_argument("--uuid", default=None)
    c.add_argument("--access-token", default=None)
    c.add_argument("--width", type=int, default=None)
    c.add_argument("--height", type=int, default=None)
    c.add_argument("--profile", default="balanced",
                   choices=["maxfps", "balanced", "quality"])
    c.add_argument("--instance", default="default")
    c.add_argument("--game-dir", default=None)
    c.add_argument("--graphics-backend", default=None)
    c.add_argument("--graphics-lib-dir", default=None)
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_plan_command)

    for name, func, helptext in (
            ("forge", cmd_forge, "resolve Forge build + installer URL"),
            ("fabric", cmd_fabric, "resolve Fabric loader for an MC version"),
            ("neoforge", cmd_neoforge, "resolve NeoForge build + installer URL")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("version")
        s.set_defaults(func=func)

    b = sub.add_parser("bootstrap-plan",
                       help="print native-muOS bootstrap plan (mounts/env), no execution")
    b.add_argument("--backend", default=None)
    b.set_defaults(func=cmd_bootstrap_plan)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (KeyError, OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
