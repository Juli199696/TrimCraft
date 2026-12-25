"""Native muOS bootstrap -- NO PortMaster dependency.

TrimCraft is a self-contained muOS application. Its entry script lives in
the muOS Apps/Ports path and calls this module, which:

1. detects its home directory itself ($TRIMCRAFT_HOME, else the internal
   ext4 payload dir /opt/trimcraft when present, else /mnt/mmc/TrimCraft),
2. locates weston_pkg_0.2.squashfs (bundled copy in $TRIMCRAFT_HOME/libs/
   first; an existing copy under /mnt/mmc/MUOS/PortMaster/libs/ is only a
   *fallback search location* if already on the card -- never sourced,
   no harbourmaster, no PM_CAN_MOUNT / get_controls),
3. loop-mounts the squashfs and bind-mounts the patched libGL.so for the
   selected graphics backend (crusty_glx_core4es for 26.4.1,
   crusty_glx_gl4es for 1.12.2) over the weston mount's libGL,
4. sets the SDL/weston environment and launches the JVM,
5. on exit (signal or normal) unmounts everything and kills the JVM
   process group.

All paths are configurable via environment / a simple KEY=VALUE config
file [<home>/trimcraft.conf]. Defaults are the muOS device paths; host
tests exercise the pure path-detection/planning logic against fake
filesystem trees, so no device is needed here.
"""
from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

WESTON_SQUASHFS_NAME = "weston_pkg_0.2.squashfs"

# muOS defaults (device). Internal ext4 is preferred for cache/payload.
DEFAULT_HOME_CANDIDATES = ("/opt/trimcraft", "/mnt/mmc/TrimCraft")
LEGACY_WESTON_FALLBACK = f"/mnt/mmc/MUOS/PortMaster/libs/{WESTON_SQUASHFS_NAME}"

BACKEND_LIBGL = {
    "crusty_glx_core4es": "libGL_core4es.so",   # patched Core4ES libGL (26.4.1)
    "crusty_glx_gl4es": "libGL_gl4es.so",       # patched gl4es libGL (1.12.2)
}

# Bind-mount target inside the mounted weston squashfs (device-verified
# paths in weston_pkg_0.2: lib_aarch64/graphics/<backend>_glxpass/libGL.so).
BACKEND_LIBGL_TARGET = {
    "crusty_glx_core4es": "lib_aarch64/graphics/core4es_glxpass/libGL.so",
    "crusty_glx_gl4es": "lib_aarch64/graphics/gl4es_glxpass/libGL.so",
}

# Controller translation (device-verified with working 1.12.2 port):
# gptokeyb2 needs LD_PRELOAD=libinterpose.<arch>.so; binary/mapping are
# searched in $TRIMCRAFT_HOME/libs + controls/ first, then the legacy
# on-card PortMaster locations as read-only fallbacks.
GPTK_BINARY_CANDIDATES = ("libs/gptokeyb2",)
GPTK_LEGACY_BINARY = "/mnt/mmc/MUOS/PortMaster/gptokeyb2"
GPTK_LEGACY_INTERPOSE = "/mnt/mmc/MUOS/PortMaster/libinterpose.aarch64.so"
GPTK_LEGACY_MAPPING = "/mnt/mmc/ports/minecraftjava/minecraft.gptk"
MUSWAP_PATH = "/opt/muswap"

# env vars honoured (env > config > default)
ENV_KEYS = (
    "TRIMCRAFT_HOME", "TRIMCRAFT_CACHE", "TRIMCRAFT_RUNTIMES",
    "TRIMCRAFT_WESTON_SQUASHFS", "TRIMCRAFT_WESTON_MOUNT",
    "TRIMCRAFT_GRAPHICS_BACKEND", "TRIMCRAFT_LIBGL_DIR",
    "TRIMCRAFT_SDL_VIDEODRIVER", "TRIMCRAFT_XDG_RUNTIME_DIR",
)


def parse_config_file(path) -> Dict[str, str]:
    """Minimal KEY=VALUE parser (device Python may predate tomllib)."""
    p = Path(path)
    out: Dict[str, str] = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def detect_home(env: Optional[Dict[str, str]] = None,
                candidates: Sequence[str] = DEFAULT_HOME_CANDIDATES,
                fallback: Optional[Path] = None) -> Path:
    """$TRIMCRAFT_HOME > first existing candidate > fallback (cwd-based)."""
    env = os.environ if env is None else env
    if env.get("TRIMCRAFT_HOME"):
        return Path(env["TRIMCRAFT_HOME"])
    for cand in candidates:
        if Path(cand).is_dir():
            return Path(cand)
    return Path(fallback) if fallback is not None else Path.cwd() / "trimcraft-home"


@dataclass
class TrimCraftPaths:
    home: Path                      # TRIMCRAFT_HOME (payload + config)
    cache: Path                     # shared download cache
    instances: Path
    runtimes: Path                  # jre8/ jre17/ jre21/ jre25/
    libs: Path                      # bundled weston squashfs + patched libGL
    weston_squashfs: Optional[Path] = None
    weston_mount: Path = Path("/tmp/weston")
    libgl_dir: Path = Path("")      # filled from <libs> or env

    @classmethod
    def resolve(cls, env: Optional[Dict[str, str]] = None,
                candidates: Sequence[str] = DEFAULT_HOME_CANDIDATES,
                fallback: Optional[Path] = None,
                config: Optional[Dict[str, str]] = None) -> "TrimCraftPaths":
        env = dict(os.environ if env is None else env)
        cfg = dict(config or {})
        home = detect_home(env, candidates, fallback)
        cfg.update(parse_config_file(home / "trimcraft.conf"))
        def pick(key: str, default: str = "") -> str:
            return env.get(key) or cfg.get(key) or default
        home = Path(pick("TRIMCRAFT_HOME", str(home)))
        libs = home / "libs"
        paths = cls(
            home=home,
            cache=Path(pick("TRIMCRAFT_CACHE", str(home / "cache"))),
            instances=home / "instances",
            runtimes=Path(pick("TRIMCRAFT_RUNTIMES", str(home / "runtimes"))),
            libs=libs,
            weston_squashfs=None,
            weston_mount=Path(pick("TRIMCRAFT_WESTON_MOUNT",
                                   "/tmp/weston")),
            libgl_dir=Path(pick("TRIMCRAFT_LIBGL_DIR", str(libs))),
        )
        explicit = pick("TRIMCRAFT_WESTON_SQUASHFS")
        paths.weston_squashfs = Path(explicit) if explicit else \
            find_weston_squashfs(paths)
        return paths

    def graphics_backend_for(self, env: Optional[Dict[str, str]] = None,
                             config: Optional[Dict[str, str]] = None) -> str:
        env = os.environ if env is None else env
        return (env.get("TRIMCRAFT_GRAPHICS_BACKEND")
                or (config or {}).get("TRIMCRAFT_GRAPHICS_BACKEND") or "")

    def patched_libgl(self, backend: str) -> Optional[Path]:
        name = BACKEND_LIBGL.get(backend)
        if not name:
            return None
        for cand in (self.libgl_dir / name, self.libs / name):
            if cand.is_file():
                return cand
        return None


def find_weston_squashfs(paths: TrimCraftPaths,
                         legacy_fallback: str = LEGACY_WESTON_FALLBACK) -> Optional[Path]:
    """Bundled copy first, legacy on-card copy only as a search fallback."""
    for cand in (paths.libs / WESTON_SQUASHFS_NAME,
                 paths.home / WESTON_SQUASHFS_NAME,
                 Path(legacy_fallback)):
        if cand.is_file():
            return cand
    return None


@dataclass
class MountStep:
    argv: List[str]
    cleanup_argv: List[str]
    description: str = ""


@dataclass
class PreLaunch:
    """Detached helper started before the JVM (e.g. gptokeyb2), killed
    again on cleanup. `env` is merged over os.environ for the child."""
    argv: List[str]
    env: Dict[str, str] = field(default_factory=dict)
    description: str = ""


@dataclass
class BootstrapPlan:
    paths: TrimCraftPaths
    mounts: List[MountStep] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    pre_launch: List[PreLaunch] = field(default_factory=list)


def build_bootstrap_plan(paths: TrimCraftPaths, backend: str = "",
                         env: Optional[Dict[str, str]] = None) -> BootstrapPlan:
    """Pure plan construction (no execution) -- unit-tested on host."""
    env = dict(os.environ if env is None else env)
    plan = BootstrapPlan(paths=paths)
    squashfs = paths.weston_squashfs or find_weston_squashfs(paths)
    if squashfs is None:
        plan.warnings.append(
            f"{WESTON_SQUASHFS_NAME} not found under {paths.libs} "
            f"(or legacy fallback); weston libs unavailable")
    else:
        paths.weston_mount.mkdir(parents=True, exist_ok=True)
        # Clear any stale mount from a previous launcher/westonwrap run
        # (proven .start scripts do the same); never fails the plan.
        # Bind target first (parent mount is busy while it exists).
        _rel = BACKEND_LIBGL_TARGET.get(
            backend or "", "lib_aarch64/graphics/core4es_glxpass/libGL.so")
        plan.mounts.append(MountStep(
            argv=["sh", "-c",
                  f"umount {paths.weston_mount}/{_rel} 2>/dev/null; "
                  f"umount {paths.weston_mount} 2>/dev/null; "
                  f"umount -l {paths.weston_mount} 2>/dev/null; true"],
            cleanup_argv=[],
            description=f"clear stale weston mount {paths.weston_mount}"))
        plan.mounts.append(MountStep(
            argv=["mount", "-o", "loop,ro", str(squashfs), str(paths.weston_mount)],
            cleanup_argv=["umount", str(paths.weston_mount)],
            description=f"weston squashfs {squashfs} -> {paths.weston_mount}"))
        if backend:
            libgl = paths.patched_libgl(backend)
            rel_target = BACKEND_LIBGL_TARGET.get(
                backend, "lib_aarch64/graphics/core4es_glxpass/libGL.so")
            target = paths.weston_mount / rel_target
            if libgl is None:
                plan.warnings.append(
                    f"patched libGL for backend {backend!r} not found in "
                    f"{paths.libgl_dir}; skipping bind-mount")
            else:
                plan.mounts.append(MountStep(
                    argv=["mount", "--bind", str(libgl), str(target)],
                    cleanup_argv=["umount", str(target)],
                    description=f"bind-mount {backend} libGL over {target}"))
    # SDL / weston environment (overridable via env/config).
    # NOTE: do NOT default SDL_VIDEODRIVER — the game (SDL3) must use
    # the system SDL2 'mali' driver via Crusty; forcing "wayland"
    # crashes 26.4.1 at init ("wayland not available", 04:18:41 crash).
    plan.env = {
        "TRIMCRAFT_HOME": str(paths.home),
        "TRIMCRAFT_CACHE": str(paths.cache),
    }
    _sdl_driver = env.get("TRIMCRAFT_SDL_VIDEODRIVER") \
        or _config_value(paths) or ""
    if _sdl_driver:
        plan.env["SDL_VIDEODRIVER"] = _sdl_driver
    _xdg = env.get("TRIMCRAFT_XDG_RUNTIME_DIR") \
        or _config_value(paths, "TRIMCRAFT_XDG_RUNTIME_DIR") or ""
    if _xdg:
        plan.env["XDG_RUNTIME_DIR"] = _xdg
    if paths.weston_squashfs:
        plan.env["TRIMCRAFT_WESTON_MOUNT"] = str(paths.weston_mount)
    if backend:
        plan.env["TRIMCRAFT_GRAPHICS_BACKEND"] = backend
        # WestonPack/westonwrap env (device-verified in .start scripts).
        plan.env["WRAPPED_LIBRARY_PATH"] = \
            f"{paths.home}/libs/x11:{paths.home}/libs"
        plan.env["CRUSTY_SHOW_CURSOR"] = "1"
    # Device pressure valve: enable muOS swap file if present+inactive.
    # (26.4.1 menu survives only with swap; see docs/MEMORY_OPTIMIZATION.md.)
    # A MountStep with empty cleanup: swap stays on after exit (harmless,
    # muOS default state includes it). Only planned when the file exists.
    if Path(MUSWAP_PATH).is_file():
        plan.mounts.insert(0, MountStep(
            argv=["sh", "-c",
                  f"grep -q {MUSWAP_PATH} /proc/swaps 2>/dev/null "
                  f"|| swapon {MUSWAP_PATH} 2>/dev/null; "
                  f"echo 60 > /proc/sys/vm/swappiness 2>/dev/null; true"],
            cleanup_argv=[],
            description="enable swap file if inactive (non-fatal)"))
    # SSH lifeline: during game load/thrash sshd must stay responsive
    # and survive the OOM killer (it was connection-refused/starved
    # during the 04:26 run). Best-effort, never fatal.
    plan.mounts.insert(0, MountStep(
        argv=["sh", "-c",
              "for p in $(pgrep sshd 2>/dev/null); do "
              "renice -n -15 -p $p >/dev/null 2>&1; "
              "echo -900 > /proc/$p/oom_score_adj 2>/dev/null; "
              "done; true"],
        cleanup_argv=[],
        description="prioritize sshd (nice -15, oom_score_adj -900)"))
    # Controller translation: gptokeyb2 polls Xwayland and self-waits,
    # so it can start before westonwrap (as in working .start scripts).
    gptk = _gptokeyb_prelaunch(paths)
    if gptk is not None:
        plan.pre_launch.append(gptk)
    # Start+Select instant-quit watcher (evdev; guaranteed fallback
    # to gptokeyb2's built-in kill switch). Only on the real device,
    # where the TRIMUI controller node exists.
    try:
        _devs = Path("/proc/bus/input/devices").read_text(
            encoding="utf-8", errors="replace")
    except Exception:
        _devs = ""
    if "TRIMUI" in _devs:
        import sys as _sys
        plan.pre_launch.append(PreLaunch(
            argv=[_sys.executable, "-m", "launcher.hotkeywatch"],
            env={},
            description="Start+Select quit watcher (evdev)"))
    return plan


def _gptokeyb_prelaunch(paths: TrimCraftPaths) -> Optional[PreLaunch]:
    """gptokeyb2 PreLaunch if binary+mapping are found, else None."""
    binary = None
    for cand in (paths.home / "libs" / "gptokeyb2",
                 Path(GPTK_LEGACY_BINARY)):
        if cand.is_file():
            binary = cand
            break
    if binary is None:
        return None
    interpose = None
    for cand in (binary.parent / "libinterpose.aarch64.so",
                 Path(GPTK_LEGACY_INTERPOSE)):
        if cand.is_file():
            interpose = cand
            break
    mapping = None
    for cand in (paths.home / "controls" / "minecraft.gptk",
                 Path(GPTK_LEGACY_MAPPING)):
        if cand.is_file():
            mapping = cand
            break
    if mapping is None:
        return None
    env = {"DISPLAY": ":0", "XDG_RUNTIME_DIR": "/tmp/weston_runtime",
           "TEXTINPUTINTERACTIVE": "Y"}
    # gptokeyb2 needs a GameController mapping to see the TrimUI pad
    # ("Recorded 0 existing controllers" without it — SSH launches lack
    # the frontend-provided env). Official muOS mapping (device-verified):
    env.setdefault("SDL_GAMECONTROLLERCONFIG",
                   "03000000000000000000000001000000,TRIMUI Smart Pro Controller,"
                   "x:b2,a:b0,b:b1,y:b3,back:b8,guide:b10,start:b9,"
                   "dpleft:h0.8,dpdown:h0.4,dpright:h0.2,dpup:h0.1,"
                   "leftshoulder:b4,lefttrigger:b6,rightshoulder:b5,"
                   "righttrigger:b7,leftx:a0,lefty:a1,rightx:a2,righty:a3,"
                   "platform:Linux")
    if interpose is not None:
        env["LD_PRELOAD"] = str(interpose)
    return PreLaunch(
        argv=[str(binary), "java", "-c", str(mapping)],
        env=env,
        description="gptokeyb2 controller translation (java window)")


def _config_value(paths: TrimCraftPaths, key: str = "TRIMCRAFT_SDL_VIDEODRIVER") -> str:
    # NOTE: the SDL default above ("wayland") applies when unset; this is
    # only consulted for an explicit config value.
    cfg = parse_config_file(paths.home / "trimcraft.conf")
    return cfg.get(key, "") if key != "TRIMCRAFT_SDL_VIDEODRIVER" else \
        cfg.get(key, "")


Runner = Callable[..., object]


def _default_runner(argv, **kw):
    return subprocess.run(argv, **kw)


class Bootstrap:
    """Executes a BootstrapPlan and guarantees cleanup (reverse order)."""

    def __init__(self, plan: BootstrapPlan, runner: Runner = None):
        self.plan = plan
        self._run = runner or _default_runner
        self._mounted: List[MountStep] = []
        self._pre_procs: List[object] = []
        self.process: Optional[object] = None

    def mount_step(self, step: MountStep) -> None:
        self._run(step.argv, check=True)
        self._mounted.append(step)

    def mount_all(self) -> None:
        for step in self.plan.mounts:
            self.mount_step(step)

    def cleanup(self) -> None:
        """Unmount in reverse order; kill the JVM process group if running.
        Idempotent: safe to call from signal handlers / finally blocks."""
        proc = self.process
        if proc is not None and getattr(proc, "poll", lambda: 0)() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self.process = None
        for proc in self._pre_procs:
            try:
                if getattr(proc, "poll", lambda: 0)() is None:
                    proc.terminate()
            except Exception:
                pass
        self._pre_procs = []
        while self._mounted:
            step = self._mounted.pop()
            if not step.cleanup_argv:
                continue
            try:
                self._run(step.cleanup_argv, check=False)
            except Exception:
                pass

    def _start_prelaunch(self, base_env):
        for pre in self.plan.pre_launch:
            penv = dict(base_env)
            penv.update(pre.env)
            argv = list(pre.argv)
            # gptokeyb2 must not start before Xwayland exists (it would
            # record 0 controllers / miss the X display in SSH launches).
            if argv and "gptokeyb2" in argv[0]:
                import shlex as _shlex
                argv = ["sh", "-c",
                        "while [ ! -e /tmp/.X11-unix/X0 ]; do sleep 0.2; done; "
                        f"exec {_shlex.join(argv)}"]
            try:
                self._pre_procs.append(subprocess.Popen(
                    list(pre.argv), env=penv,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            except Exception:
                pass

    def launch(self, argv: Sequence[str], cwd: Optional[str] = None,
               skip_mount: bool = False):
        """Run the JVM with the bootstrap environment; cleanup on exit.
        skip_mount=True when the caller already ran mount_all() steps
        (e.g. to show per-step splash text in run.py)."""
        env = dict(os.environ)
        env.update(self.plan.env)
        if not skip_mount:
            self.mount_all()
        self._start_prelaunch(env)
        try:
            self.process = subprocess.Popen(
                list(argv), cwd=cwd, env=env, start_new_session=True)
            return self.process.wait()
        finally:
            self.cleanup()

    def launch_mini(self, argv: Sequence[str], cwd: Optional[str] = None,
                    weston_dir=None, gfxmode: str = "",
                    width: int = 1280, height: int = 720,
                    skip_mount: bool = False):
        """Run via MiniWeston (Python westonwrap replacement) instead
        of westonwrap.sh. Same mounts/prelaunch/cleanup guarantees."""
        from .westonmini import MiniWeston
        if weston_dir is None:
            weston_dir = self.plan.env.get("TRIMCRAFT_WESTON_MOUNT",
                                           "/tmp/weston")
        mini = MiniWeston(weston_dir, gfxmode or "crusty_glx_core4es",
                          width=width, height=height)
        env = dict(os.environ)
        env.update(self.plan.env)
        if not skip_mount:
            self.mount_all()
        mini.start()
        try:
            self._start_prelaunch(mini.app_env(env))
            self.process = subprocess.Popen(
                list(argv), cwd=cwd, env=mini.app_env(env),
                start_new_session=True)
            return self.process.wait()
        finally:
            mini.cleanup()
            self.cleanup()

    def __enter__(self):
        self.mount_all()
        return self

    def __exit__(self, *exc):
        self.cleanup()
        return False


def install_signal_handlers(bootstrap: Bootstrap) -> None:
    """SIGINT/SIGTERM -> cleanup mounts + JVM group, then exit 128+sig."""
    def _handler(signum, _frame):
        bootstrap.cleanup()
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)
