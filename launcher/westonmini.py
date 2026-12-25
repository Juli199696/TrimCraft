"""Minimal Python replacement for westonwrap.sh (headless + crusty mode).

WestonPack's westonwrap.sh is a 549-line shell script with known
fragilities (integer-expression errors, seatd assertion aborts during
cleanup, busy-umount hangs). This module reproduces exactly the setup
needed for our one supported combination on muOS/aarch64:

    headless backend, --renderer=noop, kiosk shell, Xwayland,
    gfxmode = crusty_glx_core4es (or crusty_glx_gl4es)

using the same wp_weston/seatd/Xwayland binaries and the same
environment variables (extracted from westonwrap.sh 0.2.7.1 lines
147-527). Everything else (other backends/renderers) stays with
westonwrap.sh via TRIMCRAFT_WRAPPER=westonwrap.

Steps mirror the shell script:
  * kill stale wp_weston/seatd, /tmp/fonts + /tmp/share symlinks,
    /tmp/.X11-unix recreation
  * fake DRM node if no libgbm (findlib), /tmp/drmpipe fifo
  * Xwayland GL lib selection (mesa_x11_stub when no system libGL)
  * gllib path/preload for core4es/gl4es + CRUSTY_LIBEGL/CRUSTY_LIBSDL
    resolution via the bundled tools/findlib helper
  * XDG_RUNTIME_DIR=/tmp/weston_runtime, seatd, chmod 777 socket
  * wp_weston -B headless --renderer=noop --shell=kiosk-shell.so
    -i0 -Swayland-5 --xwayland ; wait for /tmp/.X11-unix/X0
  * run the app with DISPLAY=:0, LD_LIBRARY_PATH/LD_PRELOAD composed
    as in run_user_command(), WAYLAND_DISPLAY passed through
  * cleanup: terminate app group, wp_weston, seatd; remove sockets
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path


def _findlib(weston_dir: Path, lib: str, extra_env=None) -> str:
    tool = weston_dir / "tools" / "findlib"
    try:
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        out = subprocess.run([str(tool), lib], capture_output=True,
                             text=True, timeout=10, env=env)
        lines = [l.strip() for l in out.stdout.splitlines() if l.strip()]
        return lines[-1] if lines else ""
    except Exception:
        return ""


def xwayland_lib(weston_dir: Path) -> str:
    """Mirror westonwrap: mesa_x11_stub unless a non-GL4ES system
    libGL.so.1 exists."""
    libpath = _findlib(weston_dir, "libGL.so.1")
    if not libpath:
        return str(weston_dir / "lib_aarch64/graphics/mesa_x11_stub")
    try:
        data = Path(libpath).read_bytes()
        if b"gl4es" in data:
            return str(weston_dir / "lib_aarch64/graphics/mesa_x11_stub")
    except Exception:
        pass
    return ""


def gllib_for(weston_dir: Path, gfxmode: str, arch: str = "aarch64"):
    """(gllib_path, gllib_preload) for crusty_glx_core4es/gl4es."""
    base = weston_dir / f"lib_{arch}" / "graphics"
    crusty_glx = base / "crusty_glx"
    if gfxmode == "crusty_glx_core4es":
        return (f"{base}/core4es_glxpass/:{crusty_glx}/",
                f"{crusty_glx}/libcrusty.so", "1")
    if gfxmode == "crusty_glx_gl4es":
        return (f"{base}/gl4es_glxpass/:{crusty_glx}/",
                f"{crusty_glx}/libcrusty.so", "1")
    if gfxmode == "crusty_glx":
        return (f"{crusty_glx}/", f"{crusty_glx}/libcrusty.so", "")
    raise ValueError(f"mini wrapper supports crusty_glx* modes, got {gfxmode!r}")


def _kill_matching(pattern: str):
    subprocess.run(["pkill", "-9", "-f", pattern],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class MiniWeston:
    """Owns seatd + wp_weston lifecycles for one app run."""

    def __init__(self, weston_dir, gfxmode: str = "crusty_glx_core4es",
                 width: int = 1280, height: int = 720,
                 runtime_dir: str = "/tmp/weston_runtime"):
        self.dir = Path(weston_dir)
        self.gfxmode = gfxmode
        self.width, self.height = width, height
        self.runtime_dir = Path(runtime_dir)
        self.weston_proc = None
        self.seatd_proc = None

    # -- setup ---------------------------------------------------------
    def _base_env(self):
        env = dict(os.environ)
        libweston = self.dir / "lib_aarch64" / "libweston-14"
        westonmod = self.dir / "lib_aarch64" / "weston"
        env["WESTON_MODULE_MAP"] = (
            f"x11-backend.so={libweston}/x11-backend.so;"
            f"wayland-backend.so={libweston}/wayland-backend.so;"
            f"drm-backend.so={libweston}/drm-backend.so;"
            f"headless-backend.so={libweston}/headless-backend.so;"
            f"gl-renderer.so={libweston}/gl-renderer.so;"
            f"kiosk-shell.so={westonmod}/kiosk-shell.so;"
            f"desktop-shell.so={westonmod}/desktop-shell.so;"
            f"fullscreen-shell.so={westonmod}/fullscreen-shell.so;"
            f"xwayland.so={libweston}/xwayland.so;")
        env["WESTON_DATA_DIR"] = str(self.dir / "data")
        env["WESTON_LIBEXEC_DIR"] = str(self.dir / "libexec")
        env["WESTON_CONFIG"] = str(self.dir / "weston.ini")
        env["WESTON_HEADLESS_WIDTH"] = str(self.width)
        env["WESTON_HEADLESS_HEIGHT"] = str(self.height)
        env["LD_LIBRARY_PATH"] = str(self.dir / "lib_aarch64") + ":" + \
            env.get("LD_LIBRARY_PATH", "")
        env["XDG_RUNTIME_DIR"] = str(self.runtime_dir)
        env["XKB_CONFIG_ROOT"] = "/tmp/share/xkb"
        return env

    def start(self):
        d = self.dir
        # stale processes (westonwrap calls cleanup() the same way)
        _kill_matching("wp_weston")
        _kill_matching("virgl_test_server")
        subprocess.run(["pkill", "-9", "-x", "seatd"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.3)
        # font/share symlinks Xwayland expects in /tmp
        for link, target in (("/tmp/fonts", d / "fonts"),
                             ("/tmp/share", d / "share")):
            try:
                if os.path.islink(link) or os.path.exists(link):
                    if os.path.isdir(link) and not os.path.islink(link):
                        shutil.rmtree(link, ignore_errors=True)
                    else:
                        os.unlink(link)
                os.symlink(target, link)
            except Exception:
                pass
        # X11 socket dir
        try:
            shutil.rmtree("/tmp/.X11-unix", ignore_errors=True)
            os.makedirs("/tmp/.X11-unix", exist_ok=True)
        except Exception:
            pass
        # fake DRM when no GBM (mirrors shell script; errors ignored)
        if not _findlib(d, "libgbm.so.1"):
            try:
                os.makedirs("/dev/dri", exist_ok=True)
                os.mknod("/dev/dri/card0", 0o666 | 0o20000,
                         os.makedev(226, 0))
            except Exception:
                pass
        try:
            os.mkfifo("/tmp/drmpipe")
        except Exception:
            pass
        # runtime dir + seatd
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        env = self._base_env()
        env.pop("LD_PRELOAD", None)
        self.seatd_proc = subprocess.Popen(
            [str(d / "seatd")], cwd=str(d), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        try:
            os.chmod("/run/seatd.sock", 0o777)
        except Exception:
            pass
        # weston (headless/noop/kiosk + xwayland)
        wenv = dict(env)
        wenv["XWAYLAND_LD_LIBRARY_PATH"] = xwayland_lib(d)
        wenv["CRUSTY_SHOW_CURSOR"] = "0"
        self.weston_proc = subprocess.Popen(
            [str(d / "wp_weston"), "-c", wenv["WESTON_CONFIG"],
             "-B", "headless", "--renderer=noop",
             "--shell=kiosk-shell.so", "-i0", "-Swayland-5",
             "--xwayland"],
            cwd=str(d), env=wenv,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # wait for Xwayland socket
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if os.path.exists("/tmp/.X11-unix/X0"):
                break
            if self.weston_proc.poll() is not None:
                break
            time.sleep(0.1)

    # -- app env ---------------------------------------------------------
    def app_env(self, extra_env=None):
        """Environment for the wrapped app (mirrors run_user_command)."""
        d = self.dir
        gllib_path, gllib_preload, crusty_gl4es = gllib_for(d, self.gfxmode)
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        wrapped = env.pop("WRAPPED_LIBRARY_PATH", "")
        app_lib_path = f"{d}/lib_aarch64/extra_wayland/:{d}/lib_aarch64"
        env["LD_LIBRARY_PATH"] = ":".join(
            p for p in [gllib_path, wrapped, app_lib_path,
                        env.get("LD_LIBRARY_PATH", "")] if p)
        env["LD_PRELOAD"] = ":".join(
            p for p in [gllib_preload, env.get("LD_PRELOAD", "")] if p)
        env["DISPLAY"] = ":0"
        env["CRUSTY_WLMODE"] = "0"
        env["CRUSTY_WLDISP"] = "wayland-5"
        env["XDG_SESSION_TYPE"] = "x11"
        if crusty_gl4es:
            env["CRUSTY_GL4ES"] = "1"
        if not env.get("CRUSTY_LIBEGL"):
            v = _findlib(d, "libEGL.so")
            if v:
                env["CRUSTY_LIBEGL"] = v
        if not env.get("CRUSTY_LIBSDL"):
            for lib in ("libSDL2.so", "libSDL2.so.0",
                        "libSDL2-2.0.so", "libSDL2-2.0.so.0"):
                v = _findlib(d, lib)
                if v:
                    env["CRUSTY_LIBSDL"] = v
                    break
        if not env.get("CRUSTY_LIBGBM"):
            v = _findlib(d, "libgbm.so.1")
            if v:
                env["CRUSTY_LIBGBM"] = v
        if not env.get("CRUSTY_LIBDRM"):
            v = _findlib(d, "libdrm.so")
            if v:
                env["CRUSTY_LIBDRM"] = v
        return env

    # -- run / cleanup ---------------------------------------------------
    def run(self, argv, env=None, cwd=None) -> int:
        app_env = self.app_env(env)
        proc = subprocess.Popen(list(argv), cwd=cwd, env=app_env,
                                start_new_session=True)
        try:
            return proc.wait()
        except KeyboardInterrupt:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                pass
            return 130
        finally:
            self.cleanup()

    def cleanup(self):
        _kill_matching("wp_weston( |$)")
        _kill_matching("bin/Xwayland")
        subprocess.run(["pkill", "-9", "-x", "seatd"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for p in ("/run/seatd.sock", "/tmp/drmpipe",
                  str(self.runtime_dir / "wayland-0.lock"),
                  str(self.runtime_dir / "wayland-5.lock")):
            try:
                os.unlink(p)
            except Exception:
                pass
        self.weston_proc = None
        self.seatd_proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.cleanup()
        return False
