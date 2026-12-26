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

from .bootstrap import (Bootstrap, MountStep, TrimCraftPaths,
                        build_bootstrap_plan, install_signal_handlers,
                        parse_config_file)
from .command import build_command, offline_profile, LaunchOptions, suggested_graphics_backend
from .instances import load_instance
from .java_manager import find_java, major_for, runtime_dir_name
from .models import PlatformInfo, resolve_version, resolve_version_cached


def _select_auth(paths, inst, modern: bool):
    """MS account (if signed in) else offline profile.

    Offline username may be set via the UI virtual keyboard
    (accounts/offline_username.txt). Legacy versions use the proven
    --accessToken 0 form. Never logs token values.
    """
    import os as _os
    username = inst.username or "Player"
    uf = paths.home / "accounts" / "offline_username.txt"
    try:
        if uf.is_file():
            username = uf.read_text(encoding="utf-8").strip() or username
    except Exception:
        pass
    try:
        from .auth import AccountStore, AuthClient
        from .command import AuthProfile
        store = AccountStore(str(paths.home / "accounts"))
        accts = store.list_accounts()
        cfg = parse_config_file(paths.home / "trimcraft.conf")
        cid = _os.environ.get("TRIMCRAFT_MS_CLIENT_ID") or \
            cfg.get("TRIMCRAFT_MS_CLIENT_ID", "")
        if accts and cid:
            acct = AuthClient(client_id=cid).ensure_valid(accts[0],
                                                           store=store)
            uid = acct.profile_id or ""
            if len(uid) == 32 and all(c in "0123456789abcdefABCDEF"
                                      for c in uid):
                uid = "-".join([uid[:8], uid[8:12], uid[12:16],
                                uid[16:20], uid[20:]])
            return AuthProfile(username=acct.profile_name or username,
                               uuid=uid,
                               access_token=acct.mc_access_token,
                               user_type="msa")
    except Exception as exc:  # fall back to offline, no secrets in msg
        print(f"trimcraft: MS auth unavailable ({type(exc).__name__}); "
              f"using offline profile")
    auth = offline_profile(username)
    if not modern:
        auth.access_token = "0"
        auth.user_type = "msa"
    return auth


def _clear_framebuffer():
    """Resume the muOS frontend after the game exits (unless returning
    to the TrimCraft UI, which needs the display itself).

    The frontend is SIGSTOP-suspended by the entry shim while
    TrimCraft/game runs; SIGCONT lets it repaint. Writing zeros to
    /dev/fb0 does NOT clear the KMS scanout page on this device
    (page-flipped dumb buffers) and corrupts the image — never do that.
    """
    import os as _os
    if _os.environ.get("TRIMCRAFT_CLEAR_FB") == "0":
        return
    if _os.environ.get("TRIMCRAFT_RETURN_TO_UI") == "1":
        return  # UI reopens next and takes the display itself
    try:
        for name in _os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/cmdline", "rb") as f:
                    cmd = f.read().replace(b"\0", b" ").decode(
                        "utf-8", "replace")
                if "muxfrontend" in cmd:
                    import signal as _sig
                    _os.kill(int(name), _sig.SIGCONT)
            except Exception:
                continue
    except Exception:
        pass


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
    # FPS counter overlay (Crusty backend): env or trimcraft.conf FPS_COUNTER=1
    import os as _os2
    _fps = _os2.environ.get("TRIMCRAFT_FPS") or \
        parse_config_file(paths.home / "trimcraft.conf").get("FPS_COUNTER", "")
    if _fps == "1":
        plan.env["CRUSTY_FPS"] = "1"
    natives_dir = str(paths.home / "natives")
    if not ver.is_modern:
        # Legacy patched LWJGL2 natives: proven scripts point
        # java.library.path at versions/1.7.10/natives-linux-arm64 for
        # BOTH 1.7.10 and 1.12.2-Forge. Try base first, then shared.
        _base = inst.mc_version.replace("-Forge", "")
        for _cand in (paths.cache / "versions" / _base / "natives-linux-arm64",
                      paths.cache / "versions" / "1.7.10" / "natives-linux-arm64",
                      paths.cache / "versions" / _base / "natives"):
            if _cand.is_dir():
                natives_dir = str(_cand)
                break
    if major == 8:
        # Java 8 runtime ships as a squashfs (device-verified path);
        # mount it at runtimes/jre8 for this launch.
        _sq = None
        for _c in (paths.libs / "zulu8.86.0.25-ca-jdk8.0.452-linux.squashfs",
                   Path("/mnt/mmc/MUOS/PortMaster/libs/"
                        "zulu8.86.0.25-ca-jdk8.0.452-linux.squashfs")):
            if _c.is_file():
                _sq = _c
                break
        if _sq is not None:
            _dest = paths.runtimes / "jre8"
            _dest.mkdir(parents=True, exist_ok=True)
            plan.mounts.append(MountStep(
                argv=["mount", "-o", "loop,ro", str(_sq), str(_dest)],
                cleanup_argv=["umount", str(_dest)],
                description=f"java8 runtime squashfs -> {_dest}"))
        else:
            plan.warnings.append("zulu8 squashfs not found; "
                                 "jre8/bin/java may be missing")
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
    # Diagnostic javaagent (glyph-upload PATCHLOG/suppress): Java 25
    # bytecode ONLY — must never reach Java 8/17 launches (fatal
    # UnsupportedClassVersionError). Gated on major>=25 + file present.
    _agent_args = []
    _agent_jar = paths.home / "patch" / "agent.jar"
    if major and major >= 25 and _agent_jar.is_file() and \
            _os.environ.get("TRIMCRAFT_NO_AGENT") != "1":
        _agent_args = [f"-javaagent:{_agent_jar}"]
    _features = {"has_custom_resolution": True}
    _extra_game = []
    _quickplay = ""
    if getattr(inst, "server", "") and ver.is_modern:
        # Pass ONLY --quickPlayMultiplayer as extra arg. Do NOT enable
        # has_quick_plays_support: that also emits --quickPlayPath with
        # an empty value -> jopt-simple fatal crash at startup.
        _extra_game = ["--quickPlayMultiplayer", inst.server]
        _quickplay = inst.server
    cmd = build_command(ver, LaunchOptions(
        java_exe=dest, game_dir=inst.game_dir, cache_root=str(paths.cache),
        auth=_select_auth(paths, inst, ver.is_modern), width=inst.width,
        height=inst.height, jvm_profile=inst.jvm_profile,
        graphics_backend=backend, graphics_lib_dir=str(paths.libgl_dir),
        natives_dir=natives_dir, features=_features,
        extra_game_args=_extra_game,
        extra_jvm_args=_cds_args + _agent_args + [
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
        rc = boot.launch_mini(
            cmd_argv, cwd=cwd, weston_dir=str(paths.weston_mount),
            gfxmode=boot.plan.env.get("TRIMCRAFT_GFXMODE", ""),
            skip_mount=True)
    else:
        rc = boot.launch(cmd_argv, cwd=cwd, skip_mount=True)
    _clear_framebuffer()
    # Return-to-UI loop: Play set TRIMCRAFT_RETURN_TO_UI; after the
    # game exits (normally, crash, or Start+Select), re-exec the UI
    # instead of dropping to the frontend. The user then closes
    # TrimCraft from the UI (B / Exit row) -> clean frontend return.
    import os as _os
    if _os.environ.get("TRIMCRAFT_RETURN_TO_UI") == "1":
        _os.chdir(str(paths.home))
        _os.execvpe(sys.executable,
                    [sys.executable, "-m", "launcher.ui"],
                    _os.environ)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
