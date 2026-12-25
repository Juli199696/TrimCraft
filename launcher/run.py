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
from .models import PlatformInfo, resolve_version


def build_launch(home, instance_name: str, plat=None):
    """Returns (Bootstrap, argv, cwd) ready for Bootstrap.launch()."""
    plat = plat or PlatformInfo.host().override(arch="arm64", os_name="linux")
    paths = home if isinstance(home, TrimCraftPaths) else TrimCraftPaths.resolve(
        env={"TRIMCRAFT_HOME": str(home)})
    inst = load_instance(paths.home, instance_name)
    ver = resolve_version(inst.mc_version)
    major = major_for(ver.java_component, ver.java_major)
    java_exe = find_java(major, [paths.runtimes, Path("/opt")]) \
        if major else None
    dest = str(java_exe) if java_exe else \
        str(paths.runtimes / runtime_dir_name(major) / "bin" / "java")
    backend = suggested_graphics_backend(inst.mc_version)
    plan = build_bootstrap_plan(paths, backend=backend)
    cmd = build_command(ver, LaunchOptions(
        java_exe=dest, game_dir=inst.game_dir, cache_root=str(paths.cache),
        auth=offline_profile(inst.username), width=inst.width,
        height=inst.height, jvm_profile=inst.jvm_profile,
        graphics_backend=backend, graphics_lib_dir=str(paths.libgl_dir)), plat)
    return Bootstrap(plan), cmd.argv, cmd.cwd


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
        for w in boot.plan.warnings:
            print("# warning:", w)
        print("cwd:", cwd)
        print(" ".join(cmd_argv))
        return 0
    install_signal_handlers(boot)
    return boot.launch(cmd_argv, cwd=cwd)


if __name__ == "__main__":
    raise SystemExit(main())
