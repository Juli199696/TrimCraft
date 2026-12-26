"""Device entry point: bootstrap mounts/env + JVM launch for an instance.

Invoked by the muOS entry script (trimcraft.sh) -- self-contained.
Example (on device, TRIMCRAFT_HOME=/opt/trimcraft or /mnt/mmc/TrimCraft):

    python3 -m launcher.run --instance mc112

Host tests never call this with a real launch; plan plumbing is tested
through build_command/Bootstrap with an injected runner.
"""
from __future__ import annotations

import argparse
import fcntl
import os
import shlex
import subprocess
import sys
from pathlib import Path

from .bootstrap import (Bootstrap, MountStep, TrimCraftPaths,
                        build_bootstrap_plan, install_signal_handlers,
                        parse_config_file)
from .command import build_command, offline_profile, LaunchOptions, suggested_graphics_backend
from .install import check_game_files
from .instances import load_instance, instance_dir
from .java_manager import find_java, find_java8_squashfs, major_for, runtime_dir_name
from .models import PlatformInfo, resolve_version_cached
from .optimizer import initialize_options, parse_version_tuple


def _select_auth(paths, inst, modern: bool):
    """MS account (if signed in) else offline profile.

    Offline username may be set via the UI virtual keyboard
    (accounts/offline_username.txt). Legacy versions use the proven
    --accessToken 0 form. Never logs token values.
    """
    username = inst.username or "Player"
    uf = paths.home / "accounts" / "offline_username.txt"
    try:
        if uf.is_file():
            username = uf.read_text(encoding="utf-8").strip() or username
    except Exception:
        pass
    from .auth import AccountStore, AuthClient, AuthError
    from .command import AuthProfile

    store = AccountStore(str(paths.home / "accounts"))
    active = store.active_key()
    if active != "offline":
        accounts = store.list_accounts()
        account = (next((saved for saved in accounts if saved.profile_id == active), None)
                   if active else (accounts[0] if accounts else None))
        if active and account is None:
            raise RuntimeError("The selected account is missing. Choose an account in Accounts.")
        if account:
            config = parse_config_file(paths.home / "trimcraft.conf")
            client_id = os.environ.get("TRIMCRAFT_MS_CLIENT_ID") or config.get("TRIMCRAFT_MS_CLIENT_ID")
            try:
                account = AuthClient(client_id=client_id).ensure_valid(account, store=store)
            except AuthError as exc:
                raise RuntimeError(f"Microsoft sign-in: {exc}") from exc
            except OSError as exc:
                raise RuntimeError("Could not refresh Microsoft sign-in. Check Wi-Fi or choose Offline in Accounts.") from exc
            return AuthProfile(username=account.profile_name, uuid=account.profile_id,
                               access_token=account.mc_access_token, user_type="msa",
                               client_id=client_id)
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


def build_launch(home, instance_name: str, plat=None, *, preflight=False):
    """Returns (Bootstrap, argv, cwd) ready for Bootstrap.launch()."""
    plat = plat or PlatformInfo.host().override(arch="arm64", os_name="linux")
    paths = home if isinstance(home, TrimCraftPaths) else TrimCraftPaths.resolve(
        env={**os.environ, "TRIMCRAFT_HOME": str(home)})
    inst = load_instance(paths.home, instance_name)
    game_dir = Path(inst.game_dir) if inst.game_dir else instance_dir(paths.home, instance_name) / "game"
    if not game_dir.is_absolute():
        # Older records written with a relative home already include the
        # instances prefix. Plain relative gameDirs are under instances/.
        if "instances" in game_dir.parts:
            game_dir = paths.instances.joinpath(*game_dir.parts[game_dir.parts.index("instances") + 1:])
        else:
            game_dir = paths.instances / game_dir
    try:
        ver = resolve_version_cached(paths.cache, inst.mc_version)
    except FileNotFoundError as exc:
        print(f"trimcraft: missing version metadata at {exc.filename}", file=sys.stderr)
        raise RuntimeError(f"Missing metadata for {inst.mc_version}. "
                           "Select that version in Downloads to repair it.") from exc

    major = major_for(ver.java_component, ver.java_major) or 8
    java_exe = find_java(major, [paths.runtimes, Path("/opt")])
    if preflight and java_exe is not None and not os.access(java_exe, os.X_OK):
        raise RuntimeError(f"Java {major} at {java_exe} is unusable. Install it from the Java tab.")
    java8_squashfs = None
    dest = java_exe or paths.runtimes / runtime_dir_name(major) / "bin" / "java"
    config = parse_config_file(paths.home / "trimcraft.conf")
    backend = paths.graphics_backend_for(config=config) or suggested_graphics_backend(inst.mc_version)
    plan = build_bootstrap_plan(paths, backend=backend)
    if preflight:
        if not paths.weston_squashfs or not paths.weston_squashfs.is_file():
            raise RuntimeError(f"Weston squashfs missing. Check {paths.libs}.")
        if not ver.main_class:
            raise RuntimeError(f"{ver.id} metadata has no main class.")
        check_game_files(ver, paths.cache, plat)

    # FPS counter overlay (Crusty backend): env or trimcraft.conf FPS_COUNTER=1
    _fps = os.environ.get("TRIMCRAFT_FPS") or config.get("FPS_COUNTER", "")
    if _fps == "1":
        plan.env["CRUSTY_FPS"] = "1"
    natives_dir = str(paths.home / "natives")
    if not ver.is_modern:
        plan.env["TRIMCRAFT_LEGACY_DISPLAY"] = "1"
        # Legacy patched LWJGL2 natives: proven scripts point
        # java.library.path at versions/1.7.10/natives-linux-arm64 for
        # BOTH 1.7.10 and 1.12.2-Forge. Try base first, then shared.
        _base = inst.mc_version.replace("-Forge", "")
        for _cand in (paths.cache / "versions" / _base / "natives-linux-arm64",
                      paths.cache / "versions" / "1.7.10" / "natives-linux-arm64",
                      paths.cache / "versions" / _base / "natives"):
            if any(_cand.glob("liblwjgl*.so")):
                natives_dir = str(_cand)
                break
    if major == 8 and java_exe is None:
        # Java 8 runtime ships as a squashfs (device-verified path);
        # mount it at runtimes/jre8 for this launch.
        java8_squashfs = find_java8_squashfs(paths.libs)
        if java8_squashfs is not None:
            _dest = paths.runtimes / "jre8"
            plan.mounts.append(MountStep(
                argv=["mount", "-o", "loop,ro", str(java8_squashfs), str(_dest)],
                cleanup_argv=["umount", str(_dest)],
                description=f"java8 runtime squashfs -> {_dest}"))
        else:
            plan.warnings.append("Java 8 squashfs missing")
    if preflight and java_exe is None and java8_squashfs is None:
        raise RuntimeError(f"Java {major} missing. Open the Java tab to download it.")
    if preflight and not ver.is_modern and not any(
            Path(natives_dir).glob("liblwjgl*.so")):
        raise RuntimeError("Legacy ARM64 LWJGL missing. Install the patched 1.7.10/1.12.2 natives.")
    # Dynamic CDS (Java 25): first run archives at exit, later runs load.
    # Archive is per-instance (classpath/java path must stay stable).
    _cds = instance_dir(paths.home, instance_name) / "appcds.jsa"
    # CDS is OPT-IN (TRIMCRAFT_CDS=1): an ArchiveClassesAtExit run spun
    # at 100% CPU with 3 threads/42MB RSS on device (04:20 run). Shared
    # archive reuse is only enabled after a verified generation run.
    if major >= 17 and os.environ.get("TRIMCRAFT_CDS") == "1" and _cds.is_file():
        _cds_args = [f"-XX:SharedArchiveFile={_cds}"]
    elif major >= 17 and os.environ.get("TRIMCRAFT_CDS") == "1":
        _cds_args = [f"-XX:ArchiveClassesAtExit={_cds}"]
    else:
        _cds_args = []
    # Only the 26.4.1 RenderPearl layout has been checked for this patch.
    _agent_args = []
    upload_agent = paths.home / "patchagent" / "core4es-upload.jar"
    if (ver.id == "26.4.1" and major == 25 and backend == "crusty_glx_core4es"
            and os.environ.get("TRIMCRAFT_NO_AGENT") != "1"):
        if upload_agent.is_file():
            _agent_args = [f"-javaagent:{upload_agent}"]
        else:
            plan.warnings.append("Core4ES upload fix missing. Build patchagent/build.sh on the host.")
    if ver.id == "26.4.1" and major == 25 and inst.jvm_profile == "trimui":
        _agent_args.append("-XX:TieredStopAtLevel=1")
    _features = {"has_custom_resolution": True}
    _extra_game = []
    if inst.server and ver.is_modern and parse_version_tuple(ver.id) >= (1, 20):
        # Pass ONLY --quickPlayMultiplayer as extra arg. Do NOT enable
        # has_quick_plays_support: that also emits --quickPlayPath with
        # an empty value -> jopt-simple fatal crash at startup.
        _extra_game = ["--quickPlayMultiplayer", inst.server]
    cmd = build_command(ver, LaunchOptions(
        java_exe=str(dest), game_dir=str(game_dir), cache_root=str(paths.cache),
        auth=_select_auth(paths, inst, ver.is_modern) if preflight else offline_profile(inst.username),
        width=inst.width,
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
    # The game supervisor keeps Xwayland connected for the JVM lifetime.
    # TRIMCRAFT_WRAPPER=mini selects the Python MiniWeston replacement
    # (launcher/westonmini.py); inner env vars then go through plan.env.
    java_home = str(dest.parent.parent)
    run26 = str(paths.home / "scripts" / "run26.sh")
    plan.env["TRIMCRAFT_PYTHON"] = sys.executable
    plan.env["PYTHONPATH"] = str(paths.home)
    if os.environ.get("TRIMCRAFT_WRAPPER") == "mini":
        plan.env["PATH"] = f"{java_home}/bin:/usr/bin:/bin"
        plan.env["JAVA_HOME"] = java_home
        plan.env["WAYLAND_DISPLAY"] = ""
        plan.env["TRIMCRAFT_WRAPPER"] = "mini"
        plan.env["TRIMCRAFT_GFXMODE"] = backend or ""
        argv = ["sh", run26] + cmd.argv
    else:
        wrap = [str(paths.weston_mount / "westonwrap.sh"),
                "headless", "noop", "kiosk", backend or "",
                f"PATH={java_home}/bin:/usr/bin:/bin",
                f"JAVA_HOME={java_home}",
                "WAYLAND_DISPLAY=",
                "sh", run26]
        argv = wrap[:5] + [shlex.quote(arg) for arg in wrap[5:] + cmd.argv]
    # Cwd is the instance dir: Core4ES shadercache/ is cwd-relative and
    # must persist between runs (see docs/GRAPHICS_2641.md).
    cwd = str(instance_dir(paths.home, instance_name))
    if preflight:
        if not Path(run26).is_file():
            raise RuntimeError(f"Game supervisor entry script missing at {run26}.")
        initialize_options(game_dir, inst.jvm_profile, ver.id,
                           client_jar=paths.cache / "versions" / ver.id / f"{ver.id}.jar")
    return Bootstrap(plan), argv, cwd


def _launch(paths, instance, splash) -> int:
    with open("/tmp/trimcraft-launch.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another TrimCraft game is already starting or running.") from exc
        splash.show("Checking installation...")
        boot, cmd_argv, cwd = build_launch(paths, instance, preflight=True)
        install_signal_handlers(boot)
        try:
            for warning in boot.plan.warnings:
                print(f"trimcraft: {warning}", file=sys.stderr)
            for sub in ("java", "jna", "lwjgl", "netty"):
                (paths.home / "natives" / sub).mkdir(parents=True, exist_ok=True)
            for step in boot.plan.mounts:
                splash.show(step.description or "Preparing...")
                boot.mount_step(step)
            splash.show("Launching Minecraft...")
            splash.close()
            if boot.plan.env.get("TRIMCRAFT_WRAPPER") == "mini":
                return boot.launch_mini(
                    cmd_argv, cwd=cwd, weston_dir=str(paths.weston_mount),
                    gfxmode=boot.plan.env.get("TRIMCRAFT_GFXMODE", ""),
                    skip_mount=True)
            return boot.launch(cmd_argv, cwd=cwd, skip_mount=True)
        finally:
            boot.cleanup()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="trimcraft-run")
    ap.add_argument("--instance", required=True)
    ap.add_argument("--home", default=None,
                    help="TRIMCRAFT_HOME (default: env or muOS detection)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print plan + argv, do not mount or launch")
    args = ap.parse_args(argv)
    env = dict(os.environ)
    if args.home:
        env["TRIMCRAFT_HOME"] = args.home
    paths = TrimCraftPaths.resolve(env=env)
    if args.dry_run:
        try:
            boot, cmd_argv, cwd = build_launch(paths, args.instance)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"trimcraft: {exc}", file=sys.stderr)
            return 1
        for step in boot.plan.mounts:
            print("mount:", shlex.join(step.argv))
        for pre in boot.plan.pre_launch:
            print("prelaunch:", shlex.join(pre.argv))
        for warning in boot.plan.warnings:
            print("# warning:", warning)
        print("cwd:", cwd)
        print(shlex.join(cmd_argv))
        return 0

    from .loading import SplashScreen
    status = ""
    with SplashScreen() as splash:
        try:
            rc = _launch(paths, args.instance, splash)
            if rc == 124:
                status = "Xwayland did not become ready. Check the WestonPack setup."
            elif rc:
                status = f"Minecraft exited ({rc}). Check the game logs."
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            rc = 1
            status = str(exc)
    if status:
        print(f"trimcraft: {status}", file=sys.stderr)
    _clear_framebuffer()
    if env.get("TRIMCRAFT_RETURN_TO_UI") == "1":
        os.chdir(paths.home)
        env["TRIMCRAFT_HOME"] = str(paths.home)
        env["TRIMCRAFT_LAUNCH_STATUS"] = status
        os.execvpe(sys.executable, [sys.executable, "-m", "launcher.ui", "--fullscreen"], env)
    return rc if rc >= 0 else 128 - rc


if __name__ == "__main__":
    raise SystemExit(main())
