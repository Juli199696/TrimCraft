"""Device entry point: bootstrap mounts/env + JVM launch for an instance.

Invoked by the muOS entry script (trimcraft.sh) -- no PortMaster.
Example (on device, TRIMCRAFT_HOME=/opt/trimcraft or /mnt/mmc/TrimCraft):

    python3 -m launcher.run --instance mc112

Host tests never call this with a real launch; plan plumbing is tested
through build_command/Bootstrap with an injected runner.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .bootstrap import (Bootstrap, TrimCraftPaths, build_bootstrap_plan,
                        install_signal_handlers)
from .command import build_command, offline_profile, LaunchOptions, suggested_graphics_backend
from .instances import load_instance
from .java_manager import find_java, major_for, runtime_dir_name
from .models import PlatformInfo, resolve_version, resolve_version_cached


def build_launch(home, instance_name: str, plat=None):
    """Returns (Bootstrap, argv, cwd) ready for Bootstrap.launch()."""
    plat = plat or PlatformInfo.host().override(arch="arm64", os_name="linux")
    paths = home if isinstance(home, TrimCraftPaths) else TrimCraftPaths.resolve(
        env={"TRIMCRAFT_HOME": str(home)})
    inst = load_instance(paths.home, instance_name)
    try:
        ver = resolve_version_cached(paths.cache, inst.mc_version)
    except (FileNotFoundError, KeyError, ValueError):
        ver = resolve_version(inst.mc_version)
    major = major_for(ver.java_component, ver.java_major)
    java_exe = find_java(major, [paths.runtimes, Path("/opt")]) \
        if major else None
    dest = str(java_exe) if java_exe else \
        str(paths.runtimes / runtime_dir_name(major) / "bin" / "java")
    backend = suggested_graphics_backend(inst.mc_version)
    plan = build_bootstrap_plan(paths, backend=backend)
    natives_dir = str(paths.home / "natives")
    # Dynamic CDS (Java 25): first run archives at exit, later runs load.
    # Archive is per-instance (classpath/java path must stay stable).
    from .instances import instance_dir as _inst_dir
    import os as _os
    _cds = _inst_dir(paths.home, instance_name) / "appcds.jsa"
    # CDS is OPT-IN (TRIMCRAFT_CDS=1): an ArchiveClassesAtExit run spun
    # at 100% CPU with 3 threads/42MB RSS on device (04:20 run). Shared
    # archive reuse is only enabled after a verified generation run.
    if _os.environ.get("TRIMCRAFT_CDS") == "1" and _cds.is_file():
        _cds_args = [f"-XX:SharedArchiveFile={_cds}"]
    elif _os.environ.get("TRIMCRAFT_CDS") == "1":
        _cds_args = [f"-XX:ArchiveClassesAtExit={_cds}"]
    else:
        _cds_args = []
    cmd = build_command(ver, LaunchOptions(
        java_exe=dest, game_dir=inst.game_dir, cache_root=str(paths.cache),
        auth=offline_profile(inst.username), width=inst.width,
        height=inst.height, jvm_profile=inst.jvm_profile,
        graphics_backend=backend, graphics_lib_dir=str(paths.libgl_dir),
        natives_dir=natives_dir,
        extra_jvm_args=_cds_args + [
            f"-Dorg.lwjgl.system.SharedLibraryExtractPath={natives_dir}/lwjgl",
        ]), plat)
    # Device launch: westonwrap renders via Crusty/Core4ES (or GL4ES).
    # westonwrap evals trailing args as the user command, so inner env
    # assignments must precede the command (proven .start-script form).
    # run26.sh keeps an X client connected so Xwayland stays alive.
    # TRIMCRAFT_WRAPPER=mini selects the Python MiniWeston replacement
    # (launcher/westonmini.py); inner env vars then go through plan.env.
    java_home = str(Path(dest).parent.parent)
    run26 = str(paths.home / "scripts" / "run26.sh")
    if _os.environ.get("TRIMCRAFT_WRAPPER") == "mini":
        plan.env["PATH"] = f"{java_home}/bin:/usr/bin:/bin"
        plan.env["JAVA_HOME"] = java_home
        plan.env["WAYLAND_DISPLAY"] = ""
        plan.env["TRIMCRAFT_WRAPPER"] = "mini"
        plan.env["TRIMCRAFT_GFXMODE"] = backend or ""
        argv = ["bash", run26] + cmd.argv
    else:
        wrap = [str(paths.weston_mount / "westonwrap.sh"),
                "headless", "noop", "kiosk", backend or "",
                f"PATH={java_home}/bin:/usr/bin:/bin",
                f"JAVA_HOME={java_home}",
                "WAYLAND_DISPLAY=",
                "bash", run26]
        argv = wrap + cmd.argv
    # Cwd is the instance dir: Core4ES shadercache/ is cwd-relative and
    # must persist between runs (see docs/GRAPHICS_2641.md).
    from .instances import instance_dir
    cwd = str(instance_dir(paths.home, instance_name))
    return Bootstrap(plan), argv, cwd


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="trimcraft-run")
    ap.add_argument("--instance", required=True)
    ap.add_argument("--home", default=None,
                    help="TRIMCRAFT_HOME (default: env or muOS detection)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print plan + argv, do not mount or launch")
    args = ap.parse_args(argv)
    home = args.home or __import__("os").environ.get("TRIMCRAFT_HOME")
    paths = TrimCraftPaths.resolve(
        env={"TRIMCRAFT_HOME": home} if home else None)
    boot, cmd_argv, cwd = build_launch(paths, args.instance)
    if args.dry_run:
        for step in boot.plan.mounts:
            print("mount:", " ".join(step.argv))
        for pre in boot.plan.pre_launch:
            print("prelaunch:", " ".join(pre.argv))
        for w in boot.plan.warnings:
            print("# warning:", w)
        print("cwd:", cwd)
        print(" ".join(cmd_argv))
        return 0
    install_signal_handlers(boot)
    Path(cwd).mkdir(parents=True, exist_ok=True)
    for sub in ("java", "jna", "lwjgl", "netty"):
        (paths.home / "natives" / sub).mkdir(parents=True, exist_ok=True)
    # Loading splash during bootstrap; closes before westonwrap/game
    # takes the display (sequential, no SDL window overlap).
    from .loading import SplashScreen
    splash = SplashScreen()
    try:
        for step in boot.plan.mounts:
            splash.show(step.description or "Preparing...")
            boot.mount_step(step)
        for pre in boot.plan.pre_launch:
            splash.show(pre.description or "Preparing...")
        splash.wait_minimum()
        splash.show("Launching Minecraft...")
    finally:
        splash.close()
    if boot.plan.env.get("TRIMCRAFT_WRAPPER") == "mini":
        return boot.launch_mini(
            cmd_argv, cwd=cwd, weston_dir=str(paths.weston_mount),
            gfxmode=boot.plan.env.get("TRIMCRAFT_GFXMODE", ""),
            skip_mount=True)
    return boot.launch(cmd_argv, cwd=cwd, skip_mount=True)


if __name__ == "__main__":
    raise SystemExit(main())
