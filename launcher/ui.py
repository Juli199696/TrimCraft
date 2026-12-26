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
import ctypes
import gc
from pathlib import Path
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


FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/opt/muos/share/emulator/mreader/resources/fonts/DejaVuSans.ttf",
    "/opt/muos/share/emulator/mupen64plus/font.ttf",
    "/opt/muos/share/emulator/ppsspp/Roboto-Condensed.ttf",
)


class Sdl2Renderer:
    """ctypes SDL2+SDL2_ttf renderer -- the device path when pygame is
    absent (muOS ships SDL2/TTF libs but no pygame). Same layout as
    PygameRenderer, drawn directly with SDL_Render* calls."""

    name = "sdl2-ctypes"

    def __init__(self, width=LOGICAL_W, height=LOGICAL_H, fullscreen=True):
        import ctypes
        self._ct = ctypes
        self.sdl = None
        for libpath in ("/usr/lib/libSDL2.so", "libSDL2.so.0"):
            try:
                self.sdl = ctypes.CDLL(libpath)
                break
            except Exception:
                continue
        if self.sdl is None:
            raise RuntimeError("libSDL2 not loadable")
        self.ttf = ctypes.CDLL("/usr/lib/libSDL2_ttf.so")
        sdl = self.sdl
        sdl.SDL_Init.argtypes = [ctypes.c_uint32]
        sdl.SDL_Init.restype = ctypes.c_int
        # VIDEO|JOYSTICK|GAMECONTROLLER, degrading gracefully (dummy
        # video driver has no joystick backend on some builds).
        if sdl.SDL_Init(0x20 | 0x200 | 0x400) != 0:
            sdl.SDL_ClearError()
            if sdl.SDL_Init(0x20 | 0x200) != 0:
                sdl.SDL_ClearError()
                if sdl.SDL_Init(0x20) != 0:
                    raise RuntimeError("SDL_Init failed")
        sdl.SDL_CreateWindow.restype = ctypes.c_void_p
        sdl.SDL_CreateWindow.argtypes = [ctypes.c_char_p, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_uint32]
        flags = 0x1000 if fullscreen else 0  # SDL_WINDOW_FULLSCREEN_DESKTOP
        self.window = sdl.SDL_CreateWindow(b"TrimCraft", 0, 0, width, height, flags)
        if not self.window:
            raise RuntimeError("SDL_CreateWindow failed")
        sdl.SDL_CreateRenderer.restype = ctypes.c_void_p
        sdl.SDL_CreateRenderer.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                           ctypes.c_uint32]
        self.renderer = sdl.SDL_CreateRenderer(self.window, -1, 0x2 | 0x1)
        if not self.renderer:
            self.renderer = sdl.SDL_CreateRenderer(self.window, -1, 0)
        if not self.renderer:
            raise RuntimeError("SDL_CreateRenderer failed")
        self.ttf.TTF_Init()
        self.ttf.TTF_OpenFont.restype = ctypes.c_void_p
        self.ttf.TTF_OpenFont.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self.ttf.TTF_RenderText_Blended.restype = ctypes.c_void_p
        self.ttf.TTF_RenderText_Blended.argtypes = [ctypes.c_void_p,
                                                    ctypes.c_char_p,
                                                    _SDLColor]
        sdl.SDL_CreateTextureFromSurface.restype = ctypes.c_void_p
        sdl.SDL_CreateTextureFromSurface.argtypes = [ctypes.c_void_p,
                                                     ctypes.c_void_p]
        sdl.SDL_RenderCopy.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_void_p, ctypes.c_void_p]
        font_path = next((p for p in FONT_CANDIDATES
                          if os.path.isfile(p)), None)
        if font_path is None and os.environ.get("TRIMCRAFT_FONT"):
            font_path = os.environ["TRIMCRAFT_FONT"]
        if font_path is None:
            raise RuntimeError("no TTF font found on device")
        self.font = self.ttf.TTF_OpenFont(font_path.encode(), 28)
        self.big_font = self.ttf.TTF_OpenFont(font_path.encode(), 80)
        self.small_font = self.ttf.TTF_OpenFont(font_path.encode(), 20)
        # game controller (first available)
        self.controller = None
        sdl.SDL_GameControllerOpen.restype = ctypes.c_void_p
        sdl.SDL_GameControllerOpen.argtypes = [ctypes.c_int]
        sdl.SDL_NumJoysticks.restype = ctypes.c_int
        for i in range(max(0, sdl.SDL_NumJoysticks())):
            c = sdl.SDL_GameControllerOpen(i)
            if c:
                self.controller = c
                break
        self.closed = False
        self.frames_drawn = 0
        self._w, self._h = width, height

    # -- helpers ---------------------------------------------------------
    def _color(self, rgb):
        return _SDLColor(rgb[0], rgb[1], rgb[2], 255)

    def _rect(self, x, y, w, h):
        return _SDLRect(int(x), int(y), int(w), int(h))

    def _fill(self, rgb, rect=None):
        sdl = self.sdl
        sdl.SDL_SetRenderDrawColor(self.renderer, rgb[0], rgb[1], rgb[2], 255)
        if rect is None:
            sdl.SDL_RenderClear(self.renderer)
        else:
            sdl.SDL_RenderFillRect(self.renderer, ctypes.byref(rect))

    def _text_size(self, font, text):
        w = self._ct.c_int(0)
        h = self._ct.c_int(0)
        self.ttf.TTF_SizeUTF8(font, text.encode("utf-8", "replace"),
                              ctypes.byref(w), ctypes.byref(h))
        return w.value, h.value

    def _text(self, font, text, rgb, x, y):
        if not text:
            return
        sdl = self.sdl
        surf = self.ttf.TTF_RenderText_Blended(
            font, text.encode("utf-8", "replace"), self._color(rgb))
        if not surf:
            return
        # surf pointer needs void_p argtypes for accessor calls
        sdl.SDL_CreateTextureFromSurface.restype = ctypes.c_void_p
        sdl.SDL_CreateTextureFromSurface.argtypes = [ctypes.c_void_p,
                                                     ctypes.c_void_p]
        tex = sdl.SDL_CreateTextureFromSurface(self.renderer, surf)
        if tex:
            w, h = self._text_size(font, text)
            dst = self._rect(x, y, w, h)
            sdl.SDL_RenderCopy(self.renderer, tex, None,
                               ctypes.byref(dst))
            sdl.SDL_DestroyTexture(tex)
        sdl.SDL_FreeSurface(surf)

    # -- frame -----------------------------------------------------------
    def draw(self, frame: Frame) -> None:
        self.frames_drawn += 1
        win_w, win_h = self._w, self._h
        scale, off_x, off_y = compute_scale(win_w, win_h)
        # Simplification: window is created fullscreen at logical size on
        # device (1280x720), so scale==1/off==0 in practice; letterbox
        # offsets are applied as a translation for other sizes.
        sdl = self.sdl
        sdl.SDL_SetRenderDrawColor(self.renderer, 0, 0, 0, 255)
        sdl.SDL_RenderClear(self.renderer)
        self._fill(COLORS["bg"], self._rect(off_x, off_y,
                                            LOGICAL_W * scale,
                                            LOGICAL_H * scale))
        x = 24
        for i, tab in enumerate(frame.tabs):
            col = COLORS["accent"] if i == frame.active_tab else COLORS["muted"]
            self._text(self.font, tab, col, x, 14)
            x += self._text_size(self.font, tab)[0] + 28
        self._fill(COLORS["accent_dim"], self._rect(0, 52, LOGICAL_W, 2))
        self._text(self.font, frame.title, COLORS["text"], 24, 68)
        y = 120
        if frame.big_text:
            bw, _ = self._text_size(self.big_font, frame.big_text)
            self._text(self.big_font, frame.big_text, COLORS["accent"],
                       LOGICAL_W // 2 - bw // 2, y)
            y += 110
        for i, row in enumerate(frame.rows):
            if i == frame.selected:
                self._fill(COLORS["selected_bg"],
                           self._rect(16, y - 4, LOGICAL_W - 32, 40))
            self._text(self.font, row, COLORS["text"], 32, y)
            y += 44
        for q in frame.qr_lines:
            self._text(self.small_font, q, (255, 255, 255), 32, y)
            y += 24
        for body in frame.body_lines:
            self._text(self.font, body, COLORS["muted"], 32, y)
            y += 36
        if frame.progress is not None:
            self._fill(COLORS["panel_alt"], self._rect(32, y, 480, 22))
            pw = int(480 * max(0.0, min(1.0, frame.progress)))
            if pw:
                self._fill(COLORS["accent"], self._rect(32, y, pw, 22))
            y += 32
        self._text(self.small_font, frame.footer, COLORS["muted"],
                   24, LOGICAL_H - 40)
        if frame.status:
            self._text(self.font, frame.status[:64], COLORS["warn"],
                       24, LOGICAL_H - 76)
        sdl.SDL_RenderPresent(self.renderer)

    render = draw

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            sdl = self.sdl
            for f in (getattr(self, "font", None), getattr(self, "big_font", None),
                      getattr(self, "small_font", None)):
                if f:
                    self.ttf.TTF_CloseFont(f)
            if getattr(self, "controller", None):
                sdl.SDL_GameControllerClose(self.controller)
            if getattr(self, "renderer", None):
                sdl.SDL_DestroyRenderer(self.renderer)
            if getattr(self, "window", None):
                sdl.SDL_DestroyWindow(self.window)
            self.ttf.TTF_Quit()
            sdl.SDL_Quit()
        except Exception:
            pass


import ctypes as _ctypes_mod


class _SDLColor(_ctypes_mod.Structure):
    _fields_ = [("r", _ctypes_mod.c_uint8), ("g", _ctypes_mod.c_uint8),
                ("b", _ctypes_mod.c_uint8), ("a", _ctypes_mod.c_uint8)]


class _SDLRect(_ctypes_mod.Structure):
    _fields_ = [("x", _ctypes_mod.c_int), ("y", _ctypes_mod.c_int),
                ("w", _ctypes_mod.c_int), ("h", _ctypes_mod.c_int)]


def create_renderer(prefer_pygame: bool = True, fullscreen: bool = False):
    """Pygame if importable, else ctypes SDL2 (device), else headless."""
    if prefer_pygame:
        try:
            import pygame  # noqa: F401
            return PygameRenderer(fullscreen=fullscreen), ""
        except Exception:
            pass
        try:
            return Sdl2Renderer(fullscreen=fullscreen or True), ""
        except Exception as exc:
            return HeadlessTextRenderer(), \
                f"sdl2 init failed ({type(exc).__name__}); headless fallback"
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
    items: list = None          # List[DownloadItem] for this job (or None)
    error: str = ""

    def tick(self) -> None:
        pass  # progress is driven by the download thread, not timers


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
    def back_action(self, app):
        # B never closes the app. It pops pushed screens; on a root tab
        # it is a no-op with a hint. Closing TrimCraft is explicit:
        # Home -> "Exit TrimCraft" + A, or the MENU/guide quit action.
        if app.stack:
            app.pop_screen()
        else:
            self.status = "B does nothing here -- select Exit TrimCraft and press A to close."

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
    """Real download plan for the selected instance version.

    Jobs are grouped (Client / Libraries / Natives / Assets) with
    progress derived from on-disk SHA-1 validity in the shared cache.
    Confirm starts downloading missing files in a daemon thread
    (pause via the same button); Left/Right switches instance version.
    Provider (device wiring in main) returns
    (version_label, jobs, cache_root); switch(delta) changes version.
    """

    title = "Downloads"

    def __init__(self, provider=None, switch=None):
        super().__init__()
        self.provider = provider
        self.switch = switch
        self.jobs = []
        self.cache_root = None
        self.version_label = ""
        self._loaded = False
        self._thread = None
        self._pause = None
        self._refresh()

    # -- data ------------------------------------------------------------
    def _refresh(self):
        if self.provider is None:
            self.jobs = [DownloadJob(
                "No download plan (device mode required)", 0.0)]
            self._loaded = True
            return
        try:
            label, jobs, cache_root = self.provider()
        except Exception as exc:
            self.jobs = [DownloadJob(f"Plan unavailable: {exc}", 0.0)]
            self._loaded = True
            return
        self.version_label = label or ""
        self.cache_root = cache_root
        self.jobs = jobs
        self._loaded = True
        self._recompute()

    def _recompute(self):
        try:
            from .downloader import file_is_valid
        except Exception:
            return
        for job in self.jobs:
            items = job.items or []
            if not items:
                continue
            total = sum(i.size or 0 for i in items) or len(items)
            done = 0
            for i in items:
                if file_is_valid(i.dest, i.sha1, i.size):
                    done += i.size or 1
            job.progress = done / total if total else 1.0

    def rows(self):
        if not self._loaded:
            self._refresh()
        out = []
        for j in self.jobs:
            state = ""
            if j.error:
                state = f"  ERROR {j.error[:24]}"
            elif j.active:
                state = "  downloading..."
            elif j.progress >= 1.0:
                state = "  complete"
            elif self._thread is not None and self._thread.is_alive():
                state = "  queued"
            out.append(f"{j.label}  {progress_bar(j.progress, 18)}{state}")
        return out

    def body_lines(self):
        lines = []
        if self.version_label:
            lines.append(self.version_label)
        if self.status:
            lines.append(self.status)
        return lines

    def progress(self):
        return self.jobs[self.selected].progress if self.jobs else None

    def hints(self):
        return {"confirm": "Download missing", "left/right": "Version",
                "back": "Back", "tabL": "Prev tab", "tabR": "Next tab"}

    def tick(self):
        if self._thread is not None and not self._thread.is_alive():
            self._thread = None
            self._recompute()
            if all(j.progress >= 1.0 for j in self.jobs):
                self.status = "Downloads complete."

    # -- actions -----------------------------------------------------------
    def activate(self, app):
        if self.provider is None or not self.jobs:
            self.status = "Downloads unavailable in this mode."
            return
        if self._thread is not None and self._thread.is_alive():
            # pause toggle
            if self._pause is not None and self._pause.is_set():
                self._pause.clear()
                self.status = "Downloads paused."
            else:
                self._pause.set()
                self.status = "Downloads resumed."
            return
        missing = [j for j in self.jobs if j.progress < 1.0]
        if not missing:
            self._recompute()
            self.status = "Everything already downloaded."
            return
        self._start_download(missing)

    def adjust(self, app, delta):
        if self.switch is None:
            return
        try:
            self.switch(delta)
        except Exception:
            pass
        self._thread = None
        self._refresh()
        self.selected = 0
        self.status = f"Version: {self.version_label}"

    def _start_download(self, jobs):
        import threading
        from .downloader import Downloader
        cache_root = self.cache_root
        pause = threading.Event()
        pause.set()
        self._pause = pause

        def worker():
            dl = Downloader(cache_root)
            for job in jobs:
                job.active = True
                job.error = ""
                items = job.items or []
                total = sum(i.size or 0 for i in items) or len(items) or 1
                done = 0
                try:
                    for item in items:
                        while not pause.is_set():
                            time.sleep(0.2)
                        if dl.download_one(item):
                            done += item.size or 1
                            job.progress = min(1.0, done / total)
                        else:
                            done += item.size or 1
                            job.progress = min(1.0, done / total)
                except Exception as exc:
                    job.error = f"{type(exc).__name__}"
                job.active = False
                if not items:
                    job.progress = 1.0

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()
        self.status = "Downloading..."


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


class VirtualKeyboardScreen(ListScreen):
    """Controller-driven on-screen keyboard (D-pad/stick + A/B).

    Used for offline-profile usernames (and reusable for server
    addresses / instance names). Never type Microsoft passwords here:
    real sign-in is the device-code flow (DeviceCodeScreen).
    on_submit(app, text_or_None) is called on DONE (text) / CANCEL.
    """

    title = "Virtual Keyboard"
    ROWS = ["1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"]
    SPECIAL = ["SPACE", "DEL", "SHIFT", "DONE", "CANCEL"]

    def __init__(self, on_submit=None, initial: str = "",
                 prompt: str = "Type text"):
        super().__init__()
        self.on_submit = on_submit
        self.buffer = list(initial or "")
        self.prompt = prompt
        self.row = 0
        self.col = 0
        self.shift = False
        self._grid = [list(r) for r in self.ROWS] + [list(self.SPECIAL)]

    def _row_len(self, r):
        return len(self._grid[r])

    def rows(self):
        out = []
        for ri, row in enumerate(self._grid):
            cells = []
            for ci, ch in enumerate(row):
                if ri == self.row and ci == self.col:
                    cells.append(f"[{ch}]")
                else:
                    cells.append(ch)
            out.append(" ".join(cells))
        return out

    def body_lines(self):
        text = "".join(self.buffer)
        return [f"{self.prompt}: {text}_",
                f"Shift {'ON' if self.shift else 'off'} | "
                f"A=type B=cancel"]

    def frame(self, app):
        fr = super().frame(app)
        fr.selected = self.row
        return fr

    def hints(self):
        return {"confirm": "Type key", "back": "Cancel",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def on_action(self, action, app):
        if action == "up":
            self.row = (self.row - 1) % len(self._grid)
            self.col = min(self.col, self._row_len(self.row) - 1)
        elif action == "down":
            self.row = (self.row + 1) % len(self._grid)
            self.col = min(self.col, self._row_len(self.row) - 1)
        elif action == "left":
            self.col = (self.col - 1) % self._row_len(self.row)
        elif action == "right":
            self.col = (self.col + 1) % self._row_len(self.row)
        elif action == "confirm":
            self._activate(app)
        elif action == "back":
            self._finish(app, None)
        # tabL/tabR/context/options intentionally inert here

    def _activate(self, app):
        if self.row < len(self.ROWS):
            ch = self._grid[self.row][self.col]
            self.buffer.append(ch if self.shift else ch.lower())
            return
        key = self.SPECIAL[self.col]
        if key == "SPACE":
            self.buffer.append(" ")
        elif key == "DEL":
            if self.buffer:
                self.buffer.pop()
        elif key == "SHIFT":
            self.shift = not self.shift
        elif key == "DONE":
            self._finish(app, "".join(self.buffer))
        elif key == "CANCEL":
            self._finish(app, None)

    def _finish(self, app, text):
        app.pop_screen()
        if self.on_submit is not None:
            self.on_submit(app, text)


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
        rows = list(self.accounts) + ["+ Add Microsoft account",
                                     "+ Offline profile (virtual keyboard)"]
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
        if idx == len(self.accounts):  # "+ Add Microsoft account"
            if not self.client_configured:
                self.status = ("Application approval pending: TRIMCRAFT_MS_CLIENT_ID "
                               "is not set -- see launcher/auth.py docstring.")
                return
            self._start_ms_signin(app)
            return
        if idx == len(self.accounts) + 1:  # offline keyboard
            app.push_screen(VirtualKeyboardScreen(
                on_submit=self._offline_submitted,
                prompt="Offline username (3-16 chars)"))
            return
        if idx < len(self.accounts):
            self.status = (f"{self.accounts[idx]}: will be used on Play "
                           "(token refresh handled by launcher).")
            return
        self.status = ("Set TRIMCRAFT_MS_CLIENT_ID in trimcraft.conf "
                       "after Mojang app approval -- see docs/AUTHENTICATION.md.")

    def _offline_submitted(self, app, text):
        if not text:
            self.status = "Offline profile cancelled."
            return
        name = "".join(c for c in text.strip() if c.isalnum() or c == "_")[:16]
        if len(name) < 3:
            self.status = "Username too short (min 3 chars)."
            return
        label = f"{name} (offline)"
        if label not in self.accounts:
            self.accounts.append(label)
        cb = getattr(app, "on_offline_username", None)
        if cb is not None:
            cb(name)
        self.status = f"Offline profile: {name} (used on Play)."

    def _start_ms_signin(self, app):
        """Threaded device-code flow: request code -> show code screen
        -> poll (B cancels) -> XBL/XSTS/MC -> save account."""
        import threading
        screen_holder = {}

        def worker():
            screen = None
            try:
                from .auth import AccountStore, AuthClient
                client = AuthClient()
                device = client.request_device_code()
                screen = DeviceCodeScreen(device.user_code,
                                          device.verification_url)
                screen_holder["screen"] = screen
                app.push_screen(screen)

                def on_poll(_attempt):
                    if screen.cancelled:
                        raise RuntimeError("cancelled")

                account = client.login_with_device_code(device,
                                                        on_poll=on_poll)
                store_dir = getattr(app, "account_store_dir", None)
                if store_dir:
                    AccountStore(store_dir).save(account)
                label = account.profile_name or "Microsoft account"
                if label not in self.accounts:
                    self.accounts.append(label)
                app.status = f"Signed in as {label}."
            except Exception as exc:
                msg = str(exc)
                if "cancel" in msg.lower():
                    app.status = "Sign-in cancelled."
                else:
                    app.status = f"Sign-in failed: {msg[:90]}"
            finally:
                scr = screen_holder.get("screen")
                if scr is not None and scr in app.stack:
                    app.stack.remove(scr)

        self.status = "Contacting Microsoft sign-in..."
        threading.Thread(target=worker, daemon=True).start()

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
            ("FPS counter (top-right, in-game)", False),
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
        elif self.selected == 5:  # FPS counter -> persisted via callback
            name, val = self.items[5]
            new = not val
            self.items[5] = (name, new)
            self.status = f"FPS counter: {'ON' if new else 'OFF'} (applies on next Play)"
            cb = getattr(app, "on_fps_toggle", None)
            if cb is not None:
                cb(new)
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
        os.execvpe(cmd[0], cmd, env or os.environ)
    else:
        exec_fn(cmd[0], cmd, env or os.environ)


class TrimCraftApp:
    def __init__(self, renderer, mapper=None, *, instances=None,
                 mods=None, account_labels=None, exec_fn=None,
                 run_diagnostics=None, launch_cmd_factory=None,
                 account_store_dir=None, on_offline_username=None,
                 downloads_provider=None, downloads_switch=None,
                 on_fps_toggle=None):
        self.renderer = renderer
        self.mapper = mapper or ControllerMapper.from_file()
        self.exec_fn = exec_fn
        self.account_store_dir = account_store_dir
        self.on_offline_username = on_offline_username
        self.on_fps_toggle = on_fps_toggle
        self.launch_cmd_factory = launch_cmd_factory or (
            lambda key, label: ["sh", "-c", f"exec ./{key}.start"])
        self.unicode_glyphs = os.environ.get("TRIMCRAFT_GLYPH_MODE") == "unicode"
        self.quit_requested = False
        self.status = ""
        self.visited: list[str] = []
        instances = instances if instances is not None else STUB_INSTANCES
        self.screens: list[ListScreen] = [
            HomeScreen(instances), InstancesScreen(instances),
            DownloadsScreen(downloads_provider, downloads_switch),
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
        """Play pressed: hand off (in tests exec_fn records close-before-exec).

        Sets TRIMCRAFT_RETURN_TO_UI so launcher.run re-execs this UI
        after the game exits (select instance -> play -> close game ->
        back in menu -> B/Exit closes TrimCraft to the frontend)."""
        cmd = self.launch_cmd_factory(key, label)
        self.status = f"Launching {label} (UI exits first)..."
        env = dict(os.environ)
        env["TRIMCRAFT_RETURN_TO_UI"] = "1"
        handoff_to_launch(cmd, self.renderer, exec_fn=self.exec_fn, env=env)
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

    def run_sdl_loop(self, fps: int = 30) -> int:
        """Device loop for Sdl2Renderer (ctypes): keyboard events via
        SDL_PollEvent, gamepad via SDL_GameController polling + edge
        detection, left stick via ControllerMapper.poll_stick."""
        import ctypes
        import struct as _struct
        from .controller import InputEvent as _IE
        renderer = self.renderer
        sdl = renderer.sdl
        sdl.SDL_PollEvent.argtypes = [ctypes.c_void_p]
        sdl.SDL_PollEvent.restype = ctypes.c_int
        sdl.SDL_GetTicks.restype = ctypes.c_uint32
        sdl.SDL_Delay.argtypes = [ctypes.c_uint32]
        sdl.SDL_GameControllerGetButton.argtypes = [ctypes.c_void_p,
                                                    ctypes.c_int]
        sdl.SDL_GameControllerGetButton.restype = ctypes.c_uint8
        sdl.SDL_GameControllerGetAxis.argtypes = [ctypes.c_void_p,
                                                  ctypes.c_int]
        sdl.SDL_GameControllerGetAxis.restype = ctypes.c_int16
        # scancode -> key name (SDL_SCANCODE_* values)
        scan_names = {40: "return", 88: "kp_enter", 44: "space",
                      41: "escape", 42: "backspace", 27: "x", 28: "y",
                      43: "tab", 20: "q", 8: "e", 82: "up", 26: "w",
                      81: "down", 22: "s", 80: "left", 4: "a",
                      79: "right", 7: "d", 62: "f4"}
        kb_by_name = {}
        for action, names in self.mapper.mapping.get("keyboard", {}).items():
            for n in names:
                kb_by_name[n] = action
        pad_by_idx = {}
        for action, idx in self.mapper.mapping.get(
                "gamepad_buttons", {}).items():
            pad_by_idx[int(idx)] = action
        prev_pad = {}
        # evdev fallback (device-verified codes; SDL has no mapping for
        # the TrimUI controller). Opens the TRIMUI event node by name.
        evdev_fd = None
        ev_axis = [0.0, 0.0]
        try:
            import re as _re
            _devs = open("/proc/bus/input/devices").read()
            _m = _re.search(r'Name="TRIMUI[^"]*"[^H]*Handlers=[^\n]*event(\d+)',
                            _devs, _re.S)
            _path = f"/dev/input/event{_m.group(1)}" if _m else "/dev/input/event3"
            evdev_fd = os.open(_path, os.O_RDONLY | os.O_NONBLOCK)
        except Exception:
            evdev_fd = None
        ev_keys = {304: "confirm", 305: "back", 308: "context",
                   307: "options", 310: "tabL", 311: "tabR",
                   312: "tabL", 313: "tabR", 314: "back", 315: "options",
                   316: "quit", 158: "quit"}
        evbuf = ctypes.create_string_buffer(56)
        frame_ms = max(1, 1000 // max(1, fps))
        while not self.quit_requested:
            # drain SDL events (keyboard fallback + quit)
            got = True
            while got:
                got = sdl.SDL_PollEvent(ctypes.byref(evbuf))
                if not got:
                    break
                etype = _struct.unpack_from("<I", evbuf.raw, 0)[0]
                if etype == 256:  # SDL_QUIT
                    self.request_quit()
                elif etype == 768:  # SDL_KEYDOWN: scancode at offset 16
                    scan = _struct.unpack_from("<i", evbuf.raw, 16)[0]
                    name = scan_names.get(scan)
                    action = kb_by_name.get(name) if name else None
                    if action:
                        self.handle_event(_IE(action, "keyboard"))
            ctrl = getattr(renderer, "controller", None)
            if ctrl:
                for idx, action in pad_by_idx.items():
                    pressed = bool(sdl.SDL_GameControllerGetButton(ctrl, idx))
                    if pressed and not prev_pad.get(idx):
                        self.handle_event(_IE(action, "gamepad"))
                    prev_pad[idx] = pressed
                stick_cfg = self.mapper.mapping.get("stick", {})
                axes = stick_cfg.get("axes", {"x": 0, "y": 1})
                ax = sdl.SDL_GameControllerGetAxis(
                    ctrl, int(axes.get("x", 0))) / 32767.0
                ay = sdl.SDL_GameControllerGetAxis(
                    ctrl, int(axes.get("y", 1))) / 32767.0
                for ev in self.mapper.poll_stick(ax, ay, sdl.SDL_GetTicks()):
                    self.handle_event(ev)
            if evdev_fd is not None:
                try:
                    import select as _sel
                    if _sel.select([evdev_fd], [], [], 0)[0]:
                        data = os.read(evdev_fd, 24 * 32)
                        for off in range(0, len(data) - 23, 24):
                            _t, _c, _v = _struct.unpack_from(
                                "<HHi", data, off + 16)
                            if _t == 1 and _v == 1 and _c in ev_keys:
                                self.handle_event(
                                    _IE(ev_keys[_c], "evdev"))
                            elif _t == 3 and _c == 16 and _v != 0:
                                self.handle_event(_IE(
                                    "right" if _v > 0 else "left", "evdev"))
                            elif _t == 3 and _c == 17 and _v != 0:
                                # hat axis is NOT inverted (only LEFTY stick is)
                                self.handle_event(_IE(
                                    "down" if _v > 0 else "up", "evdev"))
                            elif _t == 3 and _c == 0:
                                ev_axis[0] = _v / 32767.0
                            elif _t == 3 and _c == 1:
                                ev_axis[1] = _v / 32767.0
                except Exception:
                    pass
                if not ctrl:
                    for ev in self.mapper.poll_stick(
                            ev_axis[0], ev_axis[1], sdl.SDL_GetTicks()):
                        self.handle_event(ev)
            self.tick()
            if not self.quit_requested:
                self.draw_once()
            sdl.SDL_Delay(max(1, frame_ms - 2))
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
                       run_diagnostics=lambda: diag_calls.append(1) or "diagnostics.txt",
                       downloads_provider=lambda: (
                           "test: 0.0.0",
                           [DownloadJob("testfile", 0.0, items=[])],
                           "."))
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
            # Virtual keyboard: type a char, delete it, type another, DONE.
            kb_text = []
            kb = VirtualKeyboardScreen(
                on_submit=lambda _app, t: kb_text.append(t))
            app.push_screen(kb)
            act("right"); act("right")          # col2 row0 = '3'
            act("confirm")                      # buffer "3"
            act("down")                         # row1 col2 = 'E' -> 'e'
            act("confirm")                      # buffer "3e"
            act("down"); act("down"); act("down")  # special row, col2=SHIFT
            act("left")                         # col1 = DEL
            act("confirm")                      # buffer "3"
            act("right"); act("right")          # col3 = DONE
            act("confirm")                      # submit + pop
            assert kb_text == ["3"], kb_text
            assert not isinstance(app.current, VirtualKeyboardScreen)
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
    account_store_dir = None
    on_offline_username = None
    if not isinstance(renderer, HeadlessTextRenderer):
        # Device path: real instances + Play execs launcher.run, which
        # performs bootstrap mounts, swap, gptokeyb2 and the JVM launch.
        try:
            from .bootstrap import TrimCraftPaths, parse_config_file
            from .instances import list_instances, load_instance
            _paths = TrimCraftPaths.resolve()
            # Client ID may live in trimcraft.conf (0600 file on device).
            _cfg = parse_config_file(_paths.home / "trimcraft.conf")
            if _cfg.get("TRIMCRAFT_MS_CLIENT_ID") and \
                    not os.environ.get("TRIMCRAFT_MS_CLIENT_ID"):
                os.environ["TRIMCRAFT_MS_CLIENT_ID"] = \
                    _cfg["TRIMCRAFT_MS_CLIENT_ID"]
            account_store_dir = str(_paths.home / "accounts")

            def on_offline_username(name, _home=_paths.home):
                try:
                    d = Path(_home) / "accounts"
                    d.mkdir(parents=True, exist_ok=True)
                    (d / "offline_username.txt").write_text(
                        name + "\n", encoding="utf-8")
                except Exception:
                    pass

            def on_fps_toggle(enabled, _home=_paths.home):
                try:
                    _cf = Path(_home) / "trimcraft.conf"
                    _d = parse_config_file(_cf)
                    _d["FPS_COUNTER"] = "1" if enabled else "0"
                    _cf.write_text("".join(f"{k}={v}\n" for k, v in _d.items()),
                                   encoding="utf-8")
                except Exception:
                    pass

            _labels = []
            for _n in list_instances(_paths.home):
                try:
                    _inst = load_instance(_paths.home, _n)
                    _lab = f"{_inst.mc_version}"
                    if _inst.loader and _inst.loader != "vanilla":
                        _lab += f" {_inst.loader}"
                    _labels.append((_n, f"{_n}: {_lab}"))
                except Exception:
                    _labels.append((_n, _n))
            if _labels:
                instances = _labels
        except Exception:
            instances = None
        # Downloads page provider (real cache plan per instance).
        def _dl_provider():
            from .bootstrap import TrimCraftPaths as _TCP
            from .downloader import plan_downloads, asset_objects
            from .instances import list_instances as _li, \
                load_instance as _load_inst
            from .models import PlatformInfo, resolve_version_cached
            _p = _TCP.resolve()
            _names = _li(_p.home)
            if not _names:
                return ("No instances", [], str(_p.cache))
            _state = _dl_provider.state
            _inst = _load_inst(_p.home, _names[_state["idx"] % len(_names)])
            _plat = PlatformInfo.host().override(arch="arm64",
                                                 os_name="linux")
            try:
                _ver = resolve_version_cached(_p.cache, _inst.mc_version)
            except Exception:
                from .models import resolve_version as _rv
                _ver = _rv(_inst.mc_version)
            _items = plan_downloads(_ver, _p.cache, _plat)
            _jobs = []
            _groups = {}
            for _it in _items:
                _groups.setdefault(_it.kind, []).append(_it)
            _labels = {"client": "Client jar", "library": "Libraries",
                       "native": "Natives", "asset": "Assets",
                       "asset-index": "Asset index"}
            for _kind in ("client", "library", "native", "asset-index",
                          "asset"):
                if _kind in _groups:
                    _g = _groups[_kind]
                    _jobs.append(DownloadJob(
                        f"{_labels.get(_kind, _kind)} ({len(_g)})",
                        0.0, items=list(_g)))
            # assets need the index JSON (cached if present)
            try:
                _idx_path = _p.cache / "assets" / "indexes" / \
                    f"{_ver.asset_index_id}.json"
                if _idx_path.is_file():
                    import json as _json
                    _ai = asset_objects(_p.cache,
                                        _json.loads(_idx_path.read_text()))
                    if _ai and not any(j.label.startswith("Assets")
                                       for j in _jobs):
                        _jobs.append(DownloadJob(
                            f"Assets ({len(_ai)})", 0.0, items=list(_ai)))
            except Exception:
                pass
            return (f"{_inst.name}: {_inst.mc_version} "
                    f"({len(_items)} files)", _jobs, str(_p.cache))

        _dl_provider.state = {"idx": 0}

        def _dl_switch(delta):
            from .bootstrap import TrimCraftPaths as _TCP2
            from .instances import list_instances as _li2
            _n = len(_li2(_TCP2.resolve().home)) or 1
            _dl_provider.state["idx"] = \
                (_dl_provider.state["idx"] + delta) % _n
        def launch_factory(key, label):  # noqa: F811
            return [sys.executable, "-m", "launcher.run",
                    "--instance", key]
    app = TrimCraftApp(renderer, instances=instances,
                       launch_cmd_factory=launch_factory,
                       account_store_dir=account_store_dir,
                       on_offline_username=on_offline_username,
                       downloads_provider=locals().get("_dl_provider"),
                       downloads_switch=locals().get("_dl_switch"))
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
    if isinstance(renderer, Sdl2Renderer):
        return app.run_sdl_loop()
    return app.run_pygame_loop()


if __name__ == "__main__":
    raise SystemExit(main())
