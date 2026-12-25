"""TrimCraft HANDHELD UI prototype -- screen framework (1280x720 handheld).

Design constraints driving this file:
  * Target: TrimUI Smart Pro, 1280x720, muOS + PortMaster, SDL2 via the
    device's 'mali' SDL2 build (/usr/lib64/libSDL2.so), Python at /opt/python.
  * RAM is 1 GB total: THE UI MUST EXIT FULLY BEFORE MINECRAFT STARTS.
    "Play" therefore closes the renderer, quits SDL, and *execs* the game
    launcher (same process image replaced; see ``handoff_to_launch``), so no
    Python/SDL memory is held while the game runs. On this host the exec is
    injected by the selftest; on device it is os.execvpe.
  * No keyboard needed: D-pad/stick navigate lists, shoulders switch tabs;
    every action is reachable by controller. Text entry never occurs in the
    prototype (device-code approval happens on a phone/PC browser).
  * Host has NO pygame (checked 2026-12-25, python3.15): a thin renderer
    abstraction makes a HEADLESS text renderer the fallback, which is also
    what ``--headless-selftest`` drives to verify every screen. On device,
    PygameRenderer uses pygame (SDL2) if present; otherwise headless text
    still renders to stdout (useful over serial/SSH debugging).

Layout: logical 1280x720 coordinates everywhere; the pygame renderer scales
the logical surface to the actual window (letterboxed). Dark theme with
Minecraft-green accents. Footer button hints use text-safe fallbacks
``[A] [B] [X] [Y] [L1] [R1]`` by default -- circled glyphs (U+24B6..) are
only used when TRIMCRAFT_GLYPH_MODE=unicode AND the SDL font has them,
because a missing glyph renders as a tofu box on many device fonts.

Run:
    python3 -m launcher.ui                 # pygame if present, else headless
    python3 -m launcher.ui --headless-selftest   # scripted tour, exits 0
"""
from __future__ import annotations

import argparse
import gc
import os
import sys
import time
from dataclasses import dataclass, field

try:  # package-relative imports work for `python -m launcher.ui` and plain runs
    from .controller import ControllerMapper, InputEvent
    from . import diagnostics as diagnostics_mod
except ImportError:  # executed as a loose script inside launcher/
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from controller import ControllerMapper, InputEvent  # type: ignore
    import diagnostics as diagnostics_mod  # type: ignore

LOGICAL_W, LOGICAL_H = 1280, 720

# --- theme (dark + green accents) -------------------------------------------
COLORS = {
    "bg": (16, 20, 24), "panel": (26, 33, 41), "panel_alt": (33, 43, 54),
    "accent": (61, 214, 140), "accent_dim": (34, 94, 68),
    "text": (232, 238, 242), "muted": (154, 167, 180),
    "warn": (235, 180, 84), "selected_bg": (28, 74, 54),
}

TAB_TITLES = ["Home", "Instances", "Downloads", "Mods",
              "Java", "Accounts", "Settings", "Diagnostics"]


def glyph(action: str, unicode_mode: bool | None = None) -> str:
    """Text-safe button hint. Circled glyphs only on explicit opt-in."""
    if unicode_mode is None:
        unicode_mode = os.environ.get("TRIMCRAFT_GLYPH_MODE") == "unicode"
    labels = {"confirm": "A", "back": "B", "context": "X", "options": "Y",
              "tabL": "L1", "tabR": "R1", "up": "D-Up", "down": "D-Down",
              "left": "D-Left", "right": "D-Right"}
    label = labels.get(action, action)
    if unicode_mode:
        circled = {"A": "Ⓐ", "B": "Ⓑ", "X": "Ⓧ", "Y": "Ⓨ"}
        return circled.get(label, f"[{label}]")
    return f"[{label}]"


def footer_hints(actions: dict[str, str]) -> str:
    return "   ".join(f"{glyph(a)} {verb}" for a, verb in actions.items())


def compute_scale(win_w: int, win_h: int) -> tuple[float, int, int]:
    """Logical->window scale + letterbox offsets (integer-free, centred)."""
    scale = min(win_w / LOGICAL_W, win_h / LOGICAL_H) if win_w and win_h else 1.0
    off_x = int((win_w - LOGICAL_W * scale) / 2)
    off_y = int((win_h - LOGICAL_H * scale) / 2)
    return scale, off_x, off_y


def progress_bar(fraction: float, width: int = 28) -> str:
    fraction = max(0.0, min(1.0, fraction))
    filled = int(round(fraction * width))
    return "[" + "#" * filled + "-" * (width - filled) + f"] {fraction*100:5.1f}%"


# --- renderers ---------------------------------------------------------------
@dataclass
class Frame:
    """Everything a renderer needs for one frame (backend-agnostic)."""
    title: str
    tabs: list[str]
    active_tab: int
    rows: list[str]              # list-menu rows (already formatted)
    selected: int
    footer: str
    body_lines: list[str] = field(default_factory=list)   # detail/panel text
    progress: float | None = None                         # 0..1 for download bar
    big_text: str | None = None                           # device-code screen
    qr_lines: list[str] = field(default_factory=list)     # QR placeholder/matrix
    status: str = ""


class HeadlessTextRenderer:
    """Pure-stdlib text renderer: a 100x36 character frame. Always works."""

    name = "headless-text"
    COLS, ROWS = 100, 36

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.last_frame = ""
        self.closed = False
        self.frames_drawn = 0

    def draw(self, frame: Frame) -> str:
        self.frames_drawn += 1
        lines: list[str] = []
        tab_str = "  ".join(
            (f"[{t}]" if i == frame.active_tab else f" {t} ")
            for i, t in enumerate(frame.tabs))
        lines.append(f"TrimCraft  {tab_str}".ljust(self.COLS))
        lines.append("=" * self.COLS)
        lines.append(frame.title)
        lines.append("")
        if frame.big_text:
            lines.append("")
            lines.append(f"        {frame.big_text}")
            lines.append("")
        for i, row in enumerate(frame.rows):
            cursor = ">" if i == frame.selected else " "
            lines.append(f"  {cursor} {row}")
        if frame.qr_lines:
            lines.append("")
            lines += [f"  {q}" for q in frame.qr_lines]
        for body in frame.body_lines:
            lines.append(f"  {body}")
        if frame.progress is not None:
            lines.append(f"  {progress_bar(frame.progress, 40)}")
        while len(lines) < self.ROWS - 2:
            lines.append("")
        if frame.status:
            lines.append(frame.status[: self.COLS])
        lines.append("-" * self.COLS)
        lines.append(frame.footer[: self.COLS])
        self.last_frame = "\n".join(lines[: self.ROWS])
        return self.last_frame

    def render(self, frame: Frame) -> str:  # alias matching pygame renderer API
        text = self.draw(frame)
        return text

    def print_frame(self) -> None:
        self.stream.write(self.last_frame + "\n")

    def close(self) -> None:
        self.closed = True


class PygameRenderer:
    """SDL2-via-pygame renderer. Only instantiated when pygame imports OK."""

    name = "pygame-sdl2"

    def __init__(self, width=LOGICAL_W, height=LOGICAL_H, fullscreen=False):
        import pygame  # guarded by create_renderer(); raises if absent
        self._pygame = pygame
        pygame.init()
        flags = pygame.FULLSCREEN if fullscreen else 0
        self.screen = pygame.display.set_mode((width, height), flags)
        pygame.display.set_caption("TrimCraft")
        self.font = pygame.font.Font(None, 30)
        self.big_font = pygame.font.Font(None, 84)
        self.small_font = pygame.font.Font(None, 22)
        self.closed = False
        self.frames_drawn = 0

    def draw(self, frame: Frame) -> None:
        pg = self._pygame
        self.frames_drawn += 1
        win_w, win_h = self.screen.get_size()
        scale, off_x, off_y = compute_scale(win_w, win_h)
        # Logical surface then blit scaled/letterboxed.
        surf = pg.Surface((LOGICAL_W, LOGICAL_H))
        surf.fill(COLORS["bg"])
        # tab bar
        x = 24
        for i, tab in enumerate(frame.tabs):
            col = COLORS["accent"] if i == frame.active_tab else COLORS["muted"]
            surf.blit(self.font.render(tab, True, col), (x, 14))
            x += int(self.font.size(tab)[0]) + 28
        pg.draw.rect(surf, COLORS["accent_dim"], (0, 52, LOGICAL_W, 2))
        surf.blit(self.font.render(frame.title, True, COLORS["text"]), (24, 68))
        y = 120
        if frame.big_text:
            surf.blit(self.big_font.render(frame.big_text, True, COLORS["accent"]),
                      (LOGICAL_W // 2 - self.big_font.size(frame.big_text)[0] // 2, y))
            y += 110
        for i, row in enumerate(frame.rows):
            if i == frame.selected:
                pg.draw.rect(surf, COLORS["selected_bg"], (16, y - 4, LOGICAL_W - 32, 40))
            surf.blit(self.font.render(row, True, COLORS["text"]), (32, y))
            y += 44
        for q in frame.qr_lines:
            surf.blit(self.small_font.render(q, True, (255, 255, 255)), (32, y))
            y += 24
        for body in frame.body_lines:
            surf.blit(self.font.render(body, True, COLORS["muted"]), (32, y))
            y += 36
        if frame.progress is not None:
            pg.draw.rect(surf, COLORS["panel_alt"], (32, y, 480, 22))
            pg.draw.rect(surf, COLORS["accent"], (32, y, int(480 * max(0.0, min(1.0, frame.progress))), 22))
            y += 32
        surf.blit(self.small_font.render(frame.footer, True, COLORS["muted"]),
                  (24, LOGICAL_H - 40))
        if frame.status:
            surf.blit(self.font.render(frame.status[:64], True, COLORS["warn"]),
                      (24, LOGICAL_H - 76))
        scaled = pg.transform.scale(
            surf, (max(1, int(LOGICAL_W * scale)), max(1, int(LOGICAL_H * scale))))
        self.screen.fill((0, 0, 0))
        self.screen.blit(scaled, (off_x, off_y))
        pg.display.flip()

    render = draw

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self._pygame.quit()
            except Exception:
                pass


def create_renderer(prefer_pygame: bool = True, fullscreen: bool = False):
    """Pygame/SDL2 if importable (device), else headless text (host/tests)."""
    if prefer_pygame:
        try:
            import pygame  # noqa: F401
        except Exception:
            return HeadlessTextRenderer(), "pygame absent; headless text fallback"
        try:
            return PygameRenderer(fullscreen=fullscreen), ""
        except Exception as exc:  # no display etc. -> still usable headless
            return HeadlessTextRenderer(), f"pygame init failed ({type(exc).__name__}); headless fallback"
    return HeadlessTextRenderer(), ""


def render_qr_lines(url: str) -> list[str]:
    """QR hook: real QR matrix if `qrcode` lib happens to be present,
    else a placeholder showing the URL as text (never a fake/blank QR)."""
    try:
        import qrcode  # optional dep, not required
    except Exception:
        return [f"[QR placeholder] scan/open: {url}"]
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make()
    matrix = qr.get_matrix()
    return ["".join("##" if cell else "  " for cell in row) for row in matrix]


# --- stub data providers (core launcher replaces these on device) ------------
STUB_INSTANCES = [  # labels mirror the LOVE launcher's fileMappings
    ("vanilla-1.7.10", "Vanilla 1.7.10"), ("forge-1.7.10", "Forge 1.7.10"),
    ("vanilla-1.12.2", "Vanilla 1.12.2"), ("forge-1.12.2", "Forge 1.12.2"),
    ("vanilla-26.4.1", "Vanilla 26.4.1"),
]
STUB_RUNTIMES = [  # mirrors minecraft-launcher/runtimes.txt + port.json
    "zulu8.86.0.25-ca-jdk8.0.452-linux.squashfs (Java 8)",
    "zulu17.54.21-ca-jre17.0.13-linux.squashfs (Java 17)",
    "weston_pkg_0.2.squashfs (Weston)",
]
STUB_MODS = ["[x] appleskin-1.7.10.jar", "[ ] optifine-HD.jar",
             "[x] jei-1.12.2.jar"]


@dataclass
class DownloadJob:
    label: str
    progress: float = 0.0
    active: bool = False

    def tick(self) -> None:
        if self.active and self.progress < 1.0:
            self.progress = min(1.0, self.progress + 0.25)


# --- screens ------------------------------------------------------------------
class ListScreen:
    """Base controller-navigable list screen."""

    title = "Screen"

    def __init__(self):
        self.selected = 0
        self.status = ""

    def rows(self) -> list[str]:
        return []

    def hints(self) -> dict[str, str]:
        return {"confirm": "Select", "back": "Back",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def body_lines(self) -> list[str]:
        return [self.status] if self.status else []

    def progress(self):
        return None

    def big_text(self):
        return None

    def qr_lines(self):
        return []

    def frame(self, app) -> Frame:
        rows = self.rows()
        self.selected = max(0, min(self.selected, max(0, len(rows) - 1)))
        return Frame(title=self.title, tabs=TAB_TITLES, active_tab=app.tab_index,
                     rows=rows, selected=self.selected if rows else -1,
                     footer=footer_hints(self.hints()), body_lines=self.body_lines(),
                     progress=self.progress(), big_text=self.big_text(),
                     qr_lines=self.qr_lines(), status=self.status)

    def on_action(self, action: str, app) -> None:
        rows = self.rows()
        if action == "up" and rows:
            self.selected = (self.selected - 1) % len(rows)
        elif action == "down" and rows:
            self.selected = (self.selected + 1) % len(rows)
        elif action == "confirm":
            self.activate(app)
        elif action == "context":
            self.context_action(app)
        elif action == "options":
            self.options_action(app)
        elif action == "left":
            self.adjust(app, -1)
        elif action == "right":
            self.adjust(app, +1)
        elif action == "back":
            self.back_action(app)

    # hooks (overridden per screen; defaults are visible no-ops, not silent)
    def activate(self, app): self.status = f"{self.title}: nothing to launch here yet."
    def context_action(self, app): self.status = f"{self.title}: X context -- (stub) no action."
    def options_action(self, app): self.status = f"{self.title}: Y options -- (stub) no action."
    def adjust(self, app, delta): pass
    def back_action(self, app): app.request_quit()

    def tick(self): pass


class HomeScreen(ListScreen):
    title = "Home / Play"

    def __init__(self, instances):
        super().__init__()
        self.instances = instances

    def rows(self):
        return [label for _key, label in self.instances] + ["Exit TrimCraft"]

    def hints(self):
        return {"confirm": "Play", "context": "Instance info", "options": "Options",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        if self.selected >= len(self.instances):
            app.request_quit()
            return
        key, label = self.instances[self.selected]
        app.launch_instance(key, label)  # -> handoff (close UI, exec game)

    def context_action(self, app):
        if self.instances:
            _k, label = self.instances[self.selected % len(self.instances)]
            self.status = f"{label}: press A to play (UI exits first, then game starts)."


class InstancesScreen(ListScreen):
    title = "Instances"

    def __init__(self, instances):
        super().__init__()
        self.instances = instances

    def rows(self):
        return [f"{label}   ({key})" for key, label in self.instances]

    def activate(self, app):
        if self.instances:
            app.launch_instance(*self.instances[self.selected])

    def context_action(self, app):
        self.status = "X: edit / rename / delete -- (stub) planned in core launcher."


class DownloadsScreen(ListScreen):
    title = "Downloads"

    def __init__(self):
        super().__init__()
        self.jobs = [DownloadJob("Vanilla 1.12.2 client.jar", 0.4),
                     DownloadJob("Forge 1.12.2 installer", 0.0),
                     DownloadJob("Java 17 runtime", 1.0, active=False)]

    def rows(self):
        return [f"{j.label}  {progress_bar(j.progress, 18)}"
                + ("  (paused)" if not j.active and j.progress < 1 else "")
                for j in self.jobs]

    def progress(self):
        return self.jobs[self.selected].progress if self.jobs else None

    def hints(self):
        return {"confirm": "Pause/Resume", "left/right": "Step",
                "back": "Back", "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        job = self.jobs[self.selected]
        if job.progress >= 1.0:
            self.status = f"{job.label}: complete."
        else:
            job.active = not job.active
            self.status = f"{job.label}: {'resumed' if job.active else 'paused'}."

    def adjust(self, app, delta):
        job = self.jobs[self.selected]
        job.progress = max(0.0, min(1.0, job.progress + delta * 0.1))

    def tick(self):
        for job in self.jobs:
            job.tick()


class ModsScreen(ListScreen):
    title = "Mods"

    def __init__(self, mods):
        super().__init__()
        self.mods = list(mods)

    def rows(self):
        return list(self.mods)

    def hints(self):
        return {"confirm": "Enable/Disable", "back": "Back",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        row = self.mods[self.selected]
        self.mods[self.selected] = ("[ ] " + row[4:]) if row.startswith("[x]") \
            else ("[x] " + row[4:] if row.startswith("[ ]") else row)
        self.status = f"Mods: {self.mods[self.selected]}"


class JavaScreen(ListScreen):
    title = "Java Runtimes"

    def rows(self):
        return list(STUB_RUNTIMES)

    def hints(self):
        return {"confirm": "Details", "back": "Back",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        self.status = (f"{STUB_RUNTIMES[self.selected][:40]}... "
                       "(version probe runs on device; see Diagnostics)")


class DeviceCodeScreen(ListScreen):
    """Big-code screen: user finishes sign-in on phone/PC. B cancels."""

    title = "Sign in to Microsoft"

    def __init__(self, user_code="XXXX-XXXX",
                 verification_url="https://www.microsoft.com/link"):
        super().__init__()
        self.user_code = user_code
        self.verification_url = verification_url
        self.cancelled = False

    def rows(self):
        return []

    def qr_lines(self):
        return render_qr_lines(self.verification_url)

    def big_text(self):
        return self.user_code

    def body_lines(self):
        return [f"Open {self.verification_url} on your phone/PC and enter the code.",
                "Waiting for sign-in... (B cancels; code is never stored/logged)"]

    def hints(self):
        return {"back": "Cancel sign-in"}

    def back_action(self, app):
        self.cancelled = True
        app.pop_screen()
        app.status = "Sign-in cancelled."


class AccountsScreen(ListScreen):
    title = "Accounts"

    def __init__(self, account_labels=None, client_configured=None):
        super().__init__()
        self.accounts = list(account_labels or [])
        if client_configured is None:
            client_configured = bool(os.environ.get("TRIMCRAFT_MS_CLIENT_ID"))
        self.client_configured = client_configured
        self._arm_remove = False

    def rows(self):
        rows = list(self.accounts) + ["+ Add Microsoft account"]
        if not self.client_configured:
            rows.append("(Microsoft app approval pending: set TRIMCRAFT_MS_CLIENT_ID)")
        return rows

    def hints(self):
        return {"confirm": "Select", "options": "Remove account",
                "back": "Back", "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        idx = self.selected
        if self._arm_remove and idx < len(self.accounts):
            removed = self.accounts.pop(idx)
            self._arm_remove = False
            self.status = f"Removed {removed}."
            return
        if idx == len(self.accounts):  # the "+ Add" row
            if not self.client_configured:
                self.status = ("Application approval pending: TRIMCRAFT_MS_CLIENT_ID "
                               "is not set -- see launcher/auth.py docstring.")
                return
            app.push_screen(DeviceCodeScreen())
            return
        self.status = (f"{self.accounts[idx]}: signed in (token refresh handled "
                       "by auth.ensure_valid before Play).")

    def options_action(self, app):
        if self.accounts and self.selected < len(self.accounts):
            self._arm_remove = True
            self.status = "Press A again to confirm removal (Y armed)."
        else:
            self.status = "Accounts: nothing to remove."


class SettingsScreen(ListScreen):
    title = "Settings"

    def __init__(self):
        super().__init__()
        self.items = [
            ("Music", True), ("Sound FX", True),
            ("Button glyphs: [A] text-safe", False),
            ("Stick repeat: 350ms/120ms", None),
            ("Confirm button: A (probe mapping, see controls/mapping.json)", None),
        ]

    def rows(self):
        out = []
        for name, val in self.items:
            suffix = "" if val is None else ("  ON " if val else " OFF")
            out.append(name + suffix)
        return out

    def hints(self):
        return {"confirm/left/right": "Change", "back": "Back",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def _toggle(self):
        name, val = self.items[self.selected]
        if val is not None:
            self.items[self.selected] = (name, not val)
            self.status = f"{name}: {'ON' if not val else 'OFF'}"

    def activate(self, app):
        if self.selected == 2:  # glyph mode flip (display only here)
            app.unicode_glyphs = not app.unicode_glyphs
            self.items[2] = (f"Button glyphs: {'unicode' if app.unicode_glyphs else '[A] text-safe'}",
                             app.unicode_glyphs)
            self.status = "Glyph mode updated (footer hints use it next frame)."
        else:
            self._toggle()

    def adjust(self, app, delta):
        if self.selected in (0, 1):
            name, val = self.items[self.selected]
            self.items[self.selected] = (name, bool(val) if delta > 0 else not bool(val))
        elif self.selected == 3:
            self.status = "Stick repeat adjustable in controls/mapping.json (stick section)."
        elif self.selected == 4:
            self.status = ("If A/B feel swapped on device, swap 0<->1 in "
                           "controls/mapping.json -- do not edit code.")


class DiagnosticsScreen(ListScreen):
    title = "Diagnostics"

    def __init__(self, run_diagnostics=None):
        super().__init__()
        self._run = run_diagnostics or (lambda: diagnostics_mod.collect())
        self.last_report = ""

    def rows(self):
        return ["Run diagnostics now (writes redacted diagnostics.txt)",
                "About TrimCraft prototype"]

    def hints(self):
        return {"confirm": "Run", "back": "Back",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        if self.selected == 0:
            try:
                self.last_report = self._run()
                self.status = f"Diagnostics written: {self.last_report} (secrets redacted)."
            except Exception as exc:  # screen must survive a broken probe
                self.status = f"Diagnostics failed: {type(exc).__name__} (see log)."
        else:
            self.status = ("TrimCraft UI prototype -- auth chain in launcher/auth.py; "
                           "controls in controls/mapping.json.")

    def body_lines(self):
        lines = super().body_lines()
        if self.last_report:
            lines.append(f"Last report: {self.last_report}")
        return lines


# --- app / navigation ----------------------------------------------------------
class AppLeft(Exception):
    """Raised by the injected exec in tests to unwind the 'game launch'."""


def handoff_to_launch(cmd: list[str], renderer, exec_fn=None, env=None) -> None:
    """Exit the UI *fully*, then replace this process with the game launcher.

    Order matters on 1 GB RAM: close renderer (SDL quit) -> drop refs/gc ->
    exec. execvpe replaces the process image, so Python/SDL memory is freed
    by the kernel before Minecraft even starts. A subprocess fallback would
    keep the interpreter resident and is therefore NOT the default.
    """
    renderer.close()
    gc.collect()
    if exec_fn is None:
        import pygame  # noqa: F401  (already quit above via renderer; harmless)
        os.execvpe(cmd[0], cmd, env or os.environ)
    else:
        exec_fn(cmd[0], cmd, env or os.environ)


class TrimCraftApp:
    def __init__(self, renderer, mapper=None, *, instances=None,
                 mods=None, account_labels=None, exec_fn=None,
                 run_diagnostics=None, launch_cmd_factory=None):
        self.renderer = renderer
        self.mapper = mapper or ControllerMapper.from_file()
        self.exec_fn = exec_fn
        self.launch_cmd_factory = launch_cmd_factory or (
            lambda key, label: ["sh", "-c", f"exec ./{key}.start"])
        self.unicode_glyphs = os.environ.get("TRIMCRAFT_GLYPH_MODE") == "unicode"
        self.quit_requested = False
        self.status = ""
        self.visited: list[str] = []
        instances = instances if instances is not None else STUB_INSTANCES
        self.screens: list[ListScreen] = [
            HomeScreen(instances), InstancesScreen(instances), DownloadsScreen(),
            ModsScreen(mods or STUB_MODS), JavaScreen(),
            AccountsScreen(account_labels), SettingsScreen(),
            DiagnosticsScreen(run_diagnostics),
        ]
        self.tab_index = 0
        self.stack: list[ListScreen] = []

    # navigation ---------------------------------------------------------------
    @property
    def current(self) -> ListScreen:
        return self.stack[-1] if self.stack else self.screens[self.tab_index]

    def push_screen(self, screen: ListScreen) -> None:
        self.stack.append(screen)
        self.visited.append(screen.title)

    def pop_screen(self) -> None:
        if self.stack:
            self.stack.pop()

    def switch_tab(self, delta: int) -> None:
        if self.stack:  # tabs are inert while a pushed screen (device-code) is up
            return
        self.tab_index = (self.tab_index + delta) % len(self.screens)
        self.visited.append(self.screens[self.tab_index].title)

    def request_quit(self) -> None:
        if self.stack:
            self.pop_screen()
        else:
            self.quit_requested = True

    def launch_instance(self, key: str, label: str) -> None:
        """Play pressed: hand off (in tests exec_fn records close-before-exec)."""
        cmd = self.launch_cmd_factory(key, label)
        self.status = f"Launching {label} (UI exits first)..."
        handoff_to_launch(cmd, self.renderer, exec_fn=self.exec_fn)
        # Only reached if exec_fn returns (test injection / forked fallback).
        self.quit_requested = True

    # input ----------------------------------------------------------------------
    def handle_action(self, action: str) -> None:
        self.visited.append(self.current.title)
        if action == "tabL":
            self.switch_tab(-1)
            return
        if action == "tabR":
            self.switch_tab(+1)
            return
        if action == "quit":
            self.request_quit()
            return
        self.current.status = getattr(self.current, "status", "")
        self.current.on_action(action, self)
        if self.status and not self.current.status:
            self.current.status = self.status

    def handle_event(self, event: InputEvent) -> None:
        if event.kind == "release":
            return
        self.handle_action(event.action)

    # frame / loop ------------------------------------------------------------------
    def current_frame(self) -> Frame:
        frame = self.current.frame(self)
        # Re-apply live glyph mode to the footer.
        if self.unicode_glyphs:
            frame.footer = frame.footer.replace("[A]", "Ⓐ").replace("[B]", "Ⓑ") \
                .replace("[X]", "Ⓧ").replace("[Y]", "Ⓨ")
        self.visited.append(self.current.title)
        return frame

    def draw_once(self):
        frame = self.current_frame()
        self.renderer.draw(frame)
        return frame

    def tick(self) -> None:
        self.current.tick()

    def run_pygame_loop(self, fps: int = 30) -> int:
        """Device loop (requires pygame renderer). Polls events + stick."""
        import pygame
        clock = pygame.time.Clock()
        mapper = self.mapper
        while not self.quit_requested:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.quit_requested = True
                    break
                ev = None
                try:
                    from .controller import pygame_event_to_action
                except ImportError:
                    from controller import pygame_event_to_action  # type: ignore
                ev = pygame_event_to_action(event, mapper)
                if ev:
                    self.handle_event(ev)
            # left-stick poll with repeat delay
            try:
                joy = pygame.joystick.Joystick(0)
                if joy.get_connected():
                    ax = joy.get_axis(0) if joy.get_numaxes() > 0 else 0.0
                    ay = joy.get_axis(1) if joy.get_numaxes() > 1 else 0.0
                    for ev in mapper.poll_stick(ax, ay, pygame.time.get_ticks()):
                        self.handle_event(ev)
            except Exception:
                pass
            self.tick()
            if not self.quit_requested:
                self.draw_once()
            clock.tick(fps)
        self.renderer.close()
        return 0


# --- headless selftest -----------------------------------------------------------
def headless_selftest() -> int:
    """Simulate controller events through EVERY screen; exit 0 on success.

    Verifies: tab navigation wraps through all 8 tabs, list navigation,
    context/options, downloads progress, mods toggle, settings adjust,
    accounts add -> device-code screen -> back, diagnostics run, and the
    Play handoff closes the renderer BEFORE exec'ing the game.
    """
    order: list[str] = []

    class RecordingRenderer(HeadlessTextRenderer):
        def close(self):
            order.append("renderer-close")
            super().close()

    def fake_exec(prog, args, env):
        order.append("exec")
        raise AppLeft()

    diag_calls = []
    renderer = RecordingRenderer()
    app = TrimCraftApp(renderer, exec_fn=fake_exec,
                       run_diagnostics=lambda: diag_calls.append(1) or "diagnostics.txt")
    mapper = app.mapper

    def act(action: str) -> None:
        app.handle_event(InputEvent(action, "synthetic"))
        app.tick()
        app.draw_once()
        assert renderer.last_frame.strip(), f"empty frame after {action}"
        app.visited.append(app.current.title)

    # stick-repeat sanity (pure mapper logic, no display)
    assert mapper.poll_stick(0, -1, 1000)[0].action == "up"
    assert mapper.poll_stick(0, -1, 1100) == []          # within initial delay
    assert mapper.poll_stick(0, -1, 1400)[0].kind == "repeat"
    assert mapper.poll_stick(0, 0, 1500) == []

    # Home: navigate, context, then visit every tab and exercise each screen.
    act("down"); act("context"); act("options")
    for _ in range(len(TAB_TITLES)):
        act("tabR")
        scr = app.current
        act("down"); act("up")
        act("context"); act("options")
        act("left"); act("right")
        try:
            act("confirm")  # per-screen primary action (downloads pause, mods toggle,
                            # settings toggle, diagnostics run/write, accounts add…)
        except AppLeft:
            # Home/Instances confirm legitimately launched (fake exec raised).
            # Reset the recording renderer so the strict final handoff-order
            # assertion below measures a fresh, single launch.
            renderer.closed = False
            order.clear()
        if isinstance(scr, AccountsScreen):
            # confirm on "+ Add" may have pushed the device-code screen (only
            # when a client id is configured); with no client id it shows the
            # pending-approval status instead. Exercise B either way, then push
            # the device-code screen directly to prove that screen works.
            if isinstance(app.current, DeviceCodeScreen):
                assert app.current.big_text()
                assert app.current.qr_lines()
                act("back")
                assert not isinstance(app.current, DeviceCodeScreen)
            app.push_screen(DeviceCodeScreen(user_code="ABCD-EFGH"))
            assert app.current.big_text() == "ABCD-EFGH"
            assert "microsoft.com/link" in " ".join(app.current.qr_lines())
            app.draw_once()
            act("back")
    visited_titles = set(app.visited)
    expected_titles = [s.title for s in app.screens]  # tab labels may shorten these
    missing = [t for t in expected_titles if t not in visited_titles]
    assert not missing, f"screens never visited: {missing}"
    assert diag_calls, "diagnostics hook never fired"
    downloads = app.screens[2]
    assert any(j.progress > 0 for j in downloads.jobs), "downloads never progressed"

    # Play handoff from Home: renderer must close BEFORE exec.
    act("tabL")  # wrap back toward Home (whatever tab we're on, loop to 0)
    while app.tab_index != 0:
        act("tabR")
    launched = False
    try:
        act("confirm")  # Home confirm -> launch_instance -> fake exec
    except AppLeft:
        launched = True
    assert launched, "Play handoff did not reach exec"
    assert order == ["renderer-close", "exec"], f"handoff order wrong: {order}"
    print(f"HEADLESS-SELFTEST PASS screens={sorted(visited_titles)} "
          f"frames={renderer.frames_drawn} handoff={order}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="TrimCraft handheld UI prototype")
    parser.add_argument("--headless-selftest", action="store_true",
                        help="simulate buttons through all screens, exit 0")
    parser.add_argument("--headless", action="store_true",
                        help="force text renderer (no display needed)")
    parser.add_argument("--fullscreen", action="store_true")
    args = parser.parse_args(argv)

    if args.headless_selftest:
        return headless_selftest()

    renderer, note = create_renderer(prefer_pygame=not args.headless,
                                     fullscreen=args.fullscreen)
    if note:
        print(f"ui: {note}", file=sys.stderr)
    instances = None
    launch_factory = None
    if not isinstance(renderer, HeadlessTextRenderer):
        # Device path: real instances + Play execs launcher.run, which
        # performs bootstrap mounts, swap, gptokeyb2 and the JVM launch.
        try:
            from .bootstrap import TrimCraftPaths
            from .instances import list_instances
            names = list_instances(TrimCraftPaths.resolve().home)
            if names:
                instances = [(n, n) for n in names]
        except Exception:
            instances = None
        def launch_factory(key, label):  # noqa: F811
            return [sys.executable, "-m", "launcher.run",
                    "--instance", key]
    app = TrimCraftApp(renderer, instances=instances,
                       launch_cmd_factory=launch_factory)
    if isinstance(renderer, HeadlessTextRenderer):
        # No display: print one frame per scripted step is pointless; show the
        # Home frame once and instruct how to run the selftest. (Interactive
        # text mode would need a TTY reader; the pygame path is the device UI.)
        app.draw_once()
        renderer.print_frame()
        print("ui: headless renderer -- run with --headless-selftest for the "
              "scripted tour, or on device with pygame/SDL2 for interactive use.",
              file=sys.stderr)
        return 0
    return app.run_pygame_loop()


if __name__ == "__main__":
    raise SystemExit(main())
