"""TrimCraft HANDHELD UI prototype -- screen framework (1280x720 handheld).

Design constraints driving this file:
  * Target: TrimUI Smart Pro, 1280x720, native muOS app, SDL2 via the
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
    from .controller import STICK_SETTINGS, save_stick_value, stick_values
    from .controller import ControllerMapper, DIRECTIONS, InputEvent, InputMux, TrimuiInput
    from . import diagnostics as diagnostics_mod
except ImportError:  # executed as a loose script inside launcher/
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from controller import STICK_SETTINGS, save_stick_value, stick_values
    from controller import ControllerMapper, DIRECTIONS, InputEvent, InputMux, TrimuiInput  # type: ignore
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

    def visible_rows(self, top: int):
        footer_top = LOGICAL_H - 80
        detail_height = len(self.qr_lines) * 24 + len(self.body_lines) * 36
        if self.progress is not None:
            detail_height += 32
        count = max(1, (footer_top - top - detail_height) // 44)
        first = min(max(0, self.selected - count + 1),
                    max(0, len(self.rows) - count))
        return enumerate(self.rows[first:first + count], start=first)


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
        for i, row in frame.visible_rows(120):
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
        for i, row in frame.visible_rows(y):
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
    "/usr/share/fonts/google-noto/NotoSans-Regular.ttf",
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
        for libpath in ("/usr/lib/libSDL2.so", "/usr/lib64/libSDL2.so",
                        "libSDL2-2.0.so.0", "libSDL2.so.0"):
            try:
                self.sdl = ctypes.CDLL(libpath)
                break
            except Exception:
                continue
        if self.sdl is None:
            raise RuntimeError("libSDL2 not loadable")
        for libpath in ("/usr/lib/libSDL2_ttf.so", "/usr/lib64/libSDL2_ttf.so",
                        "libSDL2_ttf-2.0.so.0"):
            try:
                self.ttf = ctypes.CDLL(libpath)
                break
            except OSError:
                continue
        else:
            raise RuntimeError("libSDL2_ttf not loadable")
        self.window = self.renderer = self.controller = self.joystick = None
        self.font = self.big_font = self.small_font = None
        self.closed = False
        self.frames_drawn = 0
        sdl = self.sdl
        pointer = ctypes.c_void_p
        for name in ("SDL_DestroyTexture", "SDL_FreeSurface", "SDL_DestroyWindow",
                     "SDL_DestroyRenderer", "SDL_RenderPresent", "SDL_GameControllerClose"):
            function = getattr(sdl, name)
            function.argtypes = [pointer]
            function.restype = None
        sdl.SDL_RenderClear.argtypes = [pointer]
        sdl.SDL_RenderFillRect.argtypes = [pointer, pointer]
        sdl.SDL_SetRenderDrawColor.argtypes = [pointer] + [ctypes.c_uint8] * 4
        sdl.SDL_RenderSetLogicalSize.argtypes = [pointer, ctypes.c_int, ctypes.c_int]
        self.ttf.TTF_CloseFont.argtypes = [pointer]
        self.ttf.TTF_CloseFont.restype = None
        self.ttf.TTF_SizeUTF8.argtypes = [pointer, ctypes.c_char_p,
                                         ctypes.POINTER(ctypes.c_int),
                                         ctypes.POINTER(ctypes.c_int)]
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
            self.close()
            raise RuntimeError("SDL_CreateWindow failed")
        sdl.SDL_CreateRenderer.restype = ctypes.c_void_p
        sdl.SDL_CreateRenderer.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                           ctypes.c_uint32]
        self.renderer = sdl.SDL_CreateRenderer(self.window, -1, 0x2 | 0x1)
        if not self.renderer:
            self.renderer = sdl.SDL_CreateRenderer(self.window, -1, 0)
        if not self.renderer:
            self.close()
            raise RuntimeError("SDL_CreateRenderer failed")
        sdl.SDL_RenderSetLogicalSize(self.renderer, LOGICAL_W, LOGICAL_H)
        if self.ttf.TTF_Init() != 0:
            self.close()
            raise RuntimeError("TTF_Init failed")
        self.ttf.TTF_OpenFont.restype = ctypes.c_void_p
        self.ttf.TTF_OpenFont.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self.ttf.TTF_RenderUTF8_Blended.restype = ctypes.c_void_p
        self.ttf.TTF_RenderUTF8_Blended.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                                   _SDLColor]
        sdl.SDL_CreateTextureFromSurface.restype = ctypes.c_void_p
        sdl.SDL_CreateTextureFromSurface.argtypes = [ctypes.c_void_p,
                                                     ctypes.c_void_p]
        sdl.SDL_RenderCopy.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_void_p, ctypes.c_void_p]
        font_paths = (os.environ.get("TRIMCRAFT_FONT", ""), *FONT_CANDIDATES)
        font_path = next((p for p in font_paths if os.path.isfile(p)), None)
        if font_path is None:
            self.close()
            raise RuntimeError("no TTF font found on device")
        self.font = self.ttf.TTF_OpenFont(font_path.encode(), 28)
        self.big_font = self.ttf.TTF_OpenFont(font_path.encode(), 80)
        self.small_font = self.ttf.TTF_OpenFont(font_path.encode(), 20)
        if not (self.font and self.big_font and self.small_font):
            self.close()
            raise RuntimeError(f"could not open TTF font {font_path}")
        sdl.SDL_GameControllerOpen.restype = ctypes.c_void_p
        sdl.SDL_GameControllerOpen.argtypes = [ctypes.c_int]
        sdl.SDL_NumJoysticks.restype = ctypes.c_int
        sdl.SDL_JoystickOpen.argtypes = [ctypes.c_int]
        sdl.SDL_JoystickOpen.restype = ctypes.c_void_p
        sdl.SDL_JoystickClose.argtypes = [pointer]
        sdl.SDL_JoystickClose.restype = None

    def open_controller(self):
        for index in range(self.sdl.SDL_NumJoysticks()):
            controller = self.sdl.SDL_GameControllerOpen(index)
            if controller:
                self.controller = controller
                return controller
        for index in range(self.sdl.SDL_NumJoysticks()):
            joystick = self.sdl.SDL_JoystickOpen(index)
            if joystick:
                self.joystick = joystick
                break
        return None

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
        surf = self.ttf.TTF_RenderUTF8_Blended(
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
        sdl = self.sdl
        self._fill(COLORS["bg"])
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
        for i, row in frame.visible_rows(y):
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
            if self.joystick:
                sdl.SDL_JoystickClose(self.joystick)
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
STUB_MODS = ["[x] appleskin-1.7.10.jar", "[ ] optifine-HD.jar",
             "[x] jei-1.12.2.jar"]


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
    """Choose one version and install its complete client."""

    title = "Downloads"
    groups = ("Releases", "Snapshots", "Classic", "Other", "Instances")

    def __init__(self, provider=None, installer=None, instances=None):
        super().__init__()
        self.provider = provider
        self.installer = installer
        self.instances = instances if instances is not None else []
        self.catalog = None
        self.group = "Releases"
        self._planning = None
        self._plan_result = None
        self._thread = None
        self._result = None
        self._installing = None
        self._progress = None
        self._ready = {}

    @property
    def busy(self):
        return self._thread is not None

    def _refresh(self):
        if self.provider is None or self._planning is not None or self.busy:
            return
        import threading
        self.status = "Loading Minecraft versions..."

        def prepare():
            try:
                self._plan_result = self.provider()
            except Exception:
                self._plan_result = ([], "Version list unavailable. Press X to retry.")

        self._planning = threading.Thread(target=prepare, daemon=True)
        self._planning.start()

    def choices(self):
        return [choice for choice in self.catalog or [] if choice.group == self.group]

    def rows(self):
        if self.catalog is None:
            self._refresh()
        if self._installing:
            return [self._installing.label]
        return [choice.label for choice in self.choices()]

    def body_lines(self):
        return [self.group] if not self._installing else []

    def progress(self):
        return self._progress

    def hints(self):
        if self.busy:
            return {"tabL": "Prev tab", "tabR": "Next tab"}
        choices = self.choices()
        ready = choices and choices[self.selected] in self._ready
        return {"confirm": "Play" if ready else "Download", "left/right": "Release type",
                "context": "Refresh versions", "options": "Verify files",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def tick(self):
        if self._planning is not None and not self._planning.is_alive():
            self._planning = None
            self.catalog, self.status = self._plan_result
            if not self.choices() and self.catalog:
                self.group = self.catalog[0].group
            self.selected = 0
        if self._thread is not None and not self._thread.is_alive():
            self._thread = None
            if isinstance(self._result, Exception):
                self._ready.pop(self._installing, None)
                self.status = f"Download failed: {self._result}"
                print(f"TrimCraft: {self.status}", file=sys.stderr)
                self._progress = None
            else:
                key, label = self._result
                self._ready[self._installing] = (key, label)
                if all(existing != key for existing, _ in self.instances):
                    self.instances.append((key, label))
                if self._progress is None:
                    self.status = f"{self._installing.version} already installed. Press A to play."
                else:
                    self.status = f"{self._installing.version} download complete. Press A to play."
                    self._progress = 1.0
                from .install import VersionChoice
                if not any(choice.instance == key for choice in self.catalog):
                    self.catalog.append(VersionChoice(self._installing.version, "Instances", key))
            self._installing = None
            self.selected = self._selection

    def on_action(self, action, app):
        if self.busy:
            return
        if action in ("up", "down", "left", "right"):
            self._progress = None
        super().on_action(action, app)

    def context_action(self, app):
        self._refresh()

    def options_action(self, app):
        self._start(app, verify=True)

    def activate(self, app):
        self._start(app)

    def _start(self, app, *, verify=False):
        choices = self.choices()
        if self.busy or self._planning is not None:
            return
        if not choices or self.installer is None:
            self._refresh()
            return
        choice = choices[self.selected]
        if not verify and choice in self._ready:
            app.launch_instance(*self._ready[choice])
            return
        import threading
        self._selection = self.selected
        self._installing = choice
        self._progress = None
        self.status = "Verifying files..." if verify else "Checking installation..."

        def update(fraction):
            self._progress = min(fraction, 0.99)
            self.status = f"Downloading... {int(self._progress * 100)}%"

        def worker():
            try:
                self._result = self.installer(choice, update, verify=verify)
            except Exception as exc:
                self._result = exc

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()

    def adjust(self, app, delta):
        groups = [group for group in self.groups
                  if any(choice.group == group for choice in self.catalog or [])]
        if len(groups) > 1:
            self.group = groups[(groups.index(self.group) + delta) % len(groups)]
            self.selected = 0
            self.status = ""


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

    def __init__(self, paths=None):
        super().__init__()
        self.paths = paths
        self.runtimes = []
        self._thread = None
        self._result = None
        self._progress = None
        self._refresh()

    @property
    def busy(self):
        return self._thread is not None

    def _refresh(self):
        from .java_manager import (SUPPORTED_MAJORS, find_java,
                                   find_java8_squashfs)
        self.runtimes = []
        if self.paths:
            for major in SUPPORTED_MAJORS:
                installed = find_java(major, [self.paths.runtimes, Path("/opt")])
                if installed and not os.access(installed, os.X_OK):
                    installed = None
                if installed is None and major == 8:
                    installed = find_java8_squashfs(self.paths.libs)
                self.runtimes.append((major, installed))

    def rows(self):
        return [f"Java {major}: {'available' if installed else 'missing'}"
                for major, installed in self.runtimes] or ["Runtime paths unavailable"]

    def progress(self):
        return self._progress

    def hints(self):
        hints = {"tabL": "Prev tab", "tabR": "Next tab"}
        if self.runtimes and not self.busy:
            hints["confirm"] = "Location" if self.runtimes[self.selected][1] else "Download"
        return hints

    def on_action(self, action, app):
        if not self.busy:
            if action in ("up", "down"):
                self._progress = None
                self.status = ""
            super().on_action(action, app)

    def activate(self, app):
        if not self.runtimes or self.busy:
            return
        major, installed = self.runtimes[self.selected]
        if installed:
            self.status = str(installed)
            return
        import threading
        from .java_manager import install_runtime

        self.status = f"Finding Java {major} for ARM64..."
        self._progress = None

        def update(message, fraction):
            self.status = message
            self._progress = fraction

        def worker():
            try:
                self._result = install_runtime(major, self.paths.runtimes, progress=update)
            except Exception as exc:
                self._result = exc

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()

    def tick(self):
        if not self.busy or self._thread.is_alive():
            return
        self._thread = None
        major, _ = self.runtimes[self.selected]
        if isinstance(self._result, Exception):
            self._progress = None
            self.status = f"Java {major} install failed: {self._result}"
            print(f"TrimCraft: {self.status}", file=sys.stderr)
        else:
            self._refresh()
            self._progress = 1.0
            self.status = f"Java {major} installed."


class DeviceCodeScreen(ListScreen):
    """Big-code screen: user finishes sign-in on phone/PC. B cancels."""

    title = "Sign in to Microsoft"

    def __init__(self, user_code="XXXX-XXXX",
                 verification_url="https://www.microsoft.com/link"):
        super().__init__()
        self.user_code = user_code
        self.verification_url = verification_url
        self.cancelled = False
        self.pending_device = None
        self.expires_at = None
        self.result = None
        self.on_result = None

    def tick(self):
        if self.pending_device is not None:
            device, self.pending_device = self.pending_device, None
            self.user_code = device.user_code
            self.verification_url = device.verification_url
            self.expires_at = time.monotonic() + device.expires_in
        if self.result is not None and self.on_result:
            result, self.result = self.result, None
            self.on_result(result)

    def rows(self):
        return []

    def qr_lines(self):
        return render_qr_lines(self.verification_url) if self.user_code else []

    def big_text(self):
        return self.user_code

    def body_lines(self):
        if not self.user_code:
            return ["Requesting a Microsoft sign-in code..."]
        remaining = max(0, int(self.expires_at - time.monotonic())) if self.expires_at else None
        lines = [f"Open {self.verification_url} on your phone or PC and enter the code."]
        if remaining is not None:
            lines.append(f"Code expires in {remaining // 60}:{remaining % 60:02d}")
        return lines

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
    ROWS = ["1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM_"]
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
                if ri < len(self.ROWS) and not self.shift:
                    ch = ch.lower()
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
                "context": "Delete", "options": "Shift"}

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
        elif action == "context" and self.buffer:
            self.buffer.pop()
        elif action == "options":
            self.shift = not self.shift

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

    def __init__(self, account_labels=None, client_configured=None, store_dir=None):
        super().__init__()
        from .auth import AccountStore
        self.store = AccountStore(store_dir) if store_dir else None
        self.accounts = self.store.list_accounts() if self.store else []
        self.client_configured = (bool(os.environ.get("TRIMCRAFT_MS_CLIENT_ID"))
                                  if client_configured is None else client_configured)
        self.active = self.store.active_key() if self.store else None
        if self.active is None and self.accounts:
            self.active = self.accounts[0].profile_id
        self._arm_remove = None

    def rows(self):
        rows = [account.profile_name + (" (active)" if account.profile_id == self.active else "")
                for account in self.accounts]
        rows.extend(["+ Add Microsoft account",
                     "Offline profile" + (" (active)" if self.active in (None, "offline") else "")])
        return rows

    def hints(self):
        return {"confirm": "Select", "options": "Remove account",
                "context": "Edit offline name", "tabL": "Prev tab", "tabR": "Next tab"}

    def activate(self, app):
        try:
            if self.selected < len(self.accounts):
                account = self.accounts[self.selected]
                key = account.profile_id
                if self._arm_remove == key:
                    self.store.remove(key)
                    self.accounts = self.store.list_accounts()
                    if self.active == key:
                        self.active = "offline"
                    self.status = f"Removed {account.profile_name}."
                else:
                    self.store.select(key)
                    self.active = key
                    self.status = f"Using {account.profile_name} on Play."
            elif self.selected == len(self.accounts):
                self._start_ms_signin(app)
            else:
                if self.store:
                    self.store.select("offline")
                self.active = "offline"
                self.status = "Using offline profile on Play."
        except OSError:
            self.status = "Could not update the account store."
        finally:
            self._arm_remove = None

    def context_action(self, app):
        app.push_screen(VirtualKeyboardScreen(
            on_submit=self._offline_submitted, prompt="Offline username (3-16 chars)"))

    def _offline_submitted(self, app, text):
        if not text:
            return
        name = "".join(c for c in text.strip() if c.isascii() and
                       (c.isalnum() or c == "_"))[:16]
        if len(name) < 3:
            self.status = "Username too short (min 3 chars)."
            return
        try:
            if app.on_offline_username:
                app.on_offline_username(name)
            if self.store:
                self.store.select("offline")
            self.active = "offline"
            self.status = f"Using offline profile {name} on Play."
        except OSError:
            self.status = "Could not save the offline profile."

    def _start_ms_signin(self, app):
        import threading
        from .auth import AuthClient, AuthError

        if not self.client_configured:
            self.status = "Microsoft app ID missing. Set TRIMCRAFT_MS_CLIENT_ID."
            return
        if self.store is None:
            self.status = "Account storage is unavailable."
            return

        screen = DeviceCodeScreen(user_code="")
        app.push_screen(screen)

        def finish(result):
            if screen.cancelled:
                return
            app.pop_screen()
            if isinstance(result, AuthError):
                self.status = str(result)
                return
            try:
                self.store.save(result)
                self.store.select(result.profile_id)
                self.accounts = self.store.list_accounts()
                self.active = result.profile_id
                self.selected = next((idx for idx, account in enumerate(self.accounts)
                                      if account.profile_id == self.active), 0)
                self.status = f"Signed in as {result.profile_name}."
            except OSError:
                self.status = "Signed in, but the account could not be saved."

        def on_poll(_attempt):
            if screen.cancelled:
                raise AuthError("Sign-in cancelled.")

        def worker():
            try:
                client = AuthClient()
                device = client.request_device_code()
                on_poll(0)
                screen.pending_device = device
                screen.result = client.login_with_device_code(device, on_poll=on_poll)
            except AuthError as exc:
                screen.result = exc
            except OSError:
                screen.result = AuthError("Could not reach Microsoft. Check Wi-Fi and the device clock.")
            except (ValueError, KeyError, TypeError):
                screen.result = AuthError("Unexpected response from the sign-in service.")

        screen.on_result = finish
        threading.Thread(target=worker, daemon=True).start()

    def options_action(self, app):
        if self.selected < len(self.accounts):
            self._arm_remove = self.accounts[self.selected].profile_id
            self.status = "Press A to remove this saved account."


class SettingsScreen(ListScreen):
    title = "Settings"

    def __init__(self, paths=None):
        super().__init__()
        self.mapping = paths.home / "controls" / "minecraft.gptk" if paths else None
        self.sticks = stick_values(self.mapping)
        self.items = [
            ("Music", True), ("Sound FX", True),
            ("Button glyphs: [A] text-safe", False),
            ("Stick repeat: 350ms/120ms", None),
            ("Confirm button: A (probe mapping, see controls/mapping.json)", None),
            ("FPS counter (top-right, in-game)", False),
        ]

    def rows(self):
        out = [f"{STICK_SETTINGS[0][0]}   < {self.sticks[0]} / 15 >",
               f"{STICK_SETTINGS[1][0]}   < {self.sticks[1]}% >"]
        for name, val in self.items:
            suffix = "" if val is None else ("  ON " if val else " OFF")
            out.append(name + suffix)
        return out

    @property
    def item_index(self):
        return self.selected - len(STICK_SETTINGS)

    def hints(self):
        if self.item_index < 0:
            return {"left": "Less", "right": "More", "context": "Reset", "tabL": "Prev", "tabR": "Next"}
        return {"confirm/left/right": "Change", "back": "Back",
                "tabL": "Prev tab", "tabR": "Next tab"}

    def _change_stick(self, delta=None):
        i = self.selected
        _, low, high, default = STICK_SETTINGS[i]
        value = default if delta is None else min(high, max(low, self.sticks[i] + delta))
        if delta is not None and value == self.sticks[i]:
            self.status = f"Range {low} to {high}. X restores the default."
            return
        if self.mapping is None:
            self.status = "Controller settings need a TrimCraft installation."
            return
        try:
            save_stick_value(self.mapping, i, value)
        except (OSError, ValueError):
            self.status = "Could not save. Check controls/minecraft.gptk."
            return
        self.sticks[i] = value
        self.status = "Saved for next Play. Increase dead zone to reduce drift."

    def context_action(self, app):
        if self.item_index < 0:
            self._change_stick()
        else:
            super().context_action(app)

    def _toggle(self):
        name, val = self.items[self.item_index]
        if val is not None:
            self.items[self.item_index] = (name, not val)
            self.status = f"{name}: {'ON' if not val else 'OFF'}"

    def activate(self, app):
        if self.item_index < 0:
            self.status = "Left/right adjusts the value. X restores the default."
        elif self.item_index == 2:  # glyph mode flip (display only here)
            app.unicode_glyphs = not app.unicode_glyphs
            self.items[2] = (f"Button glyphs: {'unicode' if app.unicode_glyphs else '[A] text-safe'}",
                             app.unicode_glyphs)
            self.status = "Glyph mode updated (footer hints use it next frame)."
        elif self.item_index == 5:  # FPS counter -> persisted via callback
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
        if self.item_index < 0:
            self._change_stick(delta)
        elif self.item_index in (0, 1):
            name, val = self.items[self.item_index]
            self.items[self.item_index] = (name, bool(val) if delta > 0 else not bool(val))
        elif self.item_index == 3:
            self.status = "Stick repeat adjustable in controls/mapping.json (stick section)."
        elif self.item_index == 4:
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
                 downloads_provider=None, downloads_installer=None,
                 on_fps_toggle=None, runtime_paths=None):
        self.renderer = renderer
        self.runtime_paths = runtime_paths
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
            DownloadsScreen(downloads_provider, downloads_installer, instances),
            ModsScreen(mods or STUB_MODS), JavaScreen(runtime_paths),
            AccountsScreen(account_labels, store_dir=account_store_dir), SettingsScreen(runtime_paths),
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
            if isinstance(self.current, DeviceCodeScreen):
                self.current.back_action(self)
            else:
                self.pop_screen()
        else:
            self.quit_requested = True

    def launch_instance(self, key: str, label: str) -> None:
        """Play pressed: hand off (in tests exec_fn records close-before-exec).

        Sets TRIMCRAFT_RETURN_TO_UI so launcher.run re-execs this UI
        after the game exits (select instance -> play -> close game ->
        back in menu -> B/Exit closes TrimCraft to the frontend)."""
        if any(screen.busy for screen in self.screens
               if isinstance(screen, (DownloadsScreen, JavaScreen))):
            self.current.status = "Finish the active download before starting Minecraft."
            return
        cmd = self.launch_cmd_factory(key, label)
        self.status = f"Launching {label} (UI exits first)..."
        env = dict(os.environ)
        if self.runtime_paths is not None:
            env["TRIMCRAFT_HOME"] = str(self.runtime_paths.home)
            env["TRIMCRAFT_CACHE"] = str(self.runtime_paths.cache)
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
        if os.environ.get("TRIMCRAFT_INPUT_DEBUG") == "1":
            print(f"TrimCraft input: {event.source} {event.kind} {event.action}", flush=True)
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
        return frame

    def draw_once(self):
        frame = self.current_frame()
        self.renderer.draw(frame)
        return frame

    def tick(self) -> None:
        if self.current is not self.screens[2]:
            self.screens[2].tick()
        self.current.tick()

    def run_pygame_loop(self, fps: int = 30) -> int:
        """Poll keyboard and one controller path while the UI is open."""
        import pygame
        from .controller import pygame_event_to_action

        clock = pygame.time.Clock()
        mapper = self.mapper
        pad = TrimuiInput.open(mapper)
        mux = InputMux()
        joy = None
        previous = None
        try:
            while not self.quit_requested:
                if joy is None or not joy.get_init():
                    if pygame.joystick.get_count():
                        joy = pygame.joystick.Joystick(0)
                now = pygame.time.get_ticks()
                pending_buttons = []
                for event in pygame.event.get():
                    if event.type == pygame.QUIT:
                        self.request_quit()
                    elif event.type in (pygame.KEYDOWN, pygame.JOYBUTTONDOWN):
                        action = pygame_event_to_action(event, mapper)
                        if action and event.type == pygame.KEYDOWN:
                            self.handle_event(action)
                        elif action:
                            pending_buttons.append(action)
                    elif event.type == pygame.JOYDEVICEREMOVED:
                        joy = None

                if pad is not None:
                    try:
                        for event in mux.events(pad.poll(now), now, "evdev"):
                            self.handle_event(event)
                    except OSError:
                        pad.close()
                        pad = None
                for event in mux.events(pending_buttons, now, "sdl"):
                    self.handle_event(event)
                if joy is not None:
                    axes = mapper.mapping["stick"]["axes"]
                    ix, iy = int(axes["x"]), int(axes["y"])
                    ax = joy.get_axis(ix) if ix < joy.get_numaxes() else 0.0
                    ay = joy.get_axis(iy) if iy < joy.get_numaxes() else 0.0
                    if "trimui" in joy.get_name().lower():
                        ay = -ay
                    hx, hy = joy.get_hat(0) if joy.get_numhats() else (0, 0)
                    events = mapper.poll_stick(ax, ay, now, mapper.hat_direction(hx, -hy))
                    for event in mux.events(events, now, "sdl"):
                        self.handle_event(event)
                self.tick()
                if not self.quit_requested:
                    frame = self.current_frame()
                    if frame != previous:
                        self.renderer.draw(frame)
                        previous = frame
                clock.tick(fps)
        finally:
            if pad is not None:
                pad.close()
            self.renderer.close()
        return 0

    def run_sdl_loop(self, fps: int = 30) -> int:
        """Read the built-in pad through evdev, with SDL and keyboard fallback."""
        import struct

        sdl = self.renderer.sdl
        mapper = self.mapper
        sdl.SDL_PollEvent.argtypes = [ctypes.c_void_p]
        sdl.SDL_PollEvent.restype = ctypes.c_int
        sdl.SDL_GetTicks.restype = ctypes.c_uint32
        sdl.SDL_Delay.argtypes = [ctypes.c_uint32]
        sdl.SDL_GameControllerGetButton.argtypes = [ctypes.c_void_p, ctypes.c_int]
        sdl.SDL_GameControllerGetButton.restype = ctypes.c_uint8
        sdl.SDL_GameControllerGetAxis.argtypes = [ctypes.c_void_p, ctypes.c_int]
        sdl.SDL_GameControllerGetAxis.restype = ctypes.c_int16
        sdl.SDL_GameControllerGetAttached.argtypes = [ctypes.c_void_p]
        sdl.SDL_GameControllerGetAttached.restype = ctypes.c_int
        sdl.SDL_GetScancodeName.argtypes = [ctypes.c_int]
        sdl.SDL_GetScancodeName.restype = ctypes.c_char_p
        scancode_aliases = {"keypad enter": "kp_enter", "enter": "return"}
        pad = TrimuiInput.open(mapper)
        mux = InputMux()
        for name, result in (("Attached", ctypes.c_int), ("NumAxes", ctypes.c_int),
                             ("NumHats", ctypes.c_int)):
            function = getattr(sdl, "SDL_JoystickGet" + name if name == "Attached"
                               else "SDL_Joystick" + name)
            function.argtypes = [ctypes.c_void_p]
            function.restype = result
        for name, result in (("Axis", ctypes.c_int16), ("Hat", ctypes.c_uint8),
                             ("Button", ctypes.c_uint8)):
            function = getattr(sdl, "SDL_JoystickGet" + name)
            function.argtypes = [ctypes.c_void_p, ctypes.c_int]
            function.restype = result
        sdl.SDL_JoystickName.argtypes = [ctypes.c_void_p]
        sdl.SDL_JoystickName.restype = ctypes.c_char_p
        previous_pad = set()
        previous_frame = None
        evbuf = ctypes.create_string_buffer(56)
        frame_ms = max(1, 1000 // max(1, fps))

        try:
            while not self.quit_requested:
                while sdl.SDL_PollEvent(ctypes.byref(evbuf)):
                    event_type = struct.unpack_from("=I", evbuf)[0]
                    if event_type == 256:  # SDL_QUIT
                        self.request_quit()
                    elif event_type == 768:  # SDL_KEYDOWN
                        repeat = evbuf[13] != b"\0"
                        scan = struct.unpack_from("=i", evbuf, 16)[0]
                        name = (sdl.SDL_GetScancodeName(scan) or b"").decode(
                            "utf-8", "replace").lower()
                        action = mapper.action_for_key(scancode_aliases.get(name, name))
                        if action and (not repeat or action in DIRECTIONS):
                            self.handle_event(InputEvent(action, "keyboard"))
                    elif event_type == 0x200 and evbuf[12] in (b"\x03", b"\x09"):
                        previous_frame = None  # window exposed/restored

                now = sdl.SDL_GetTicks()
                if pad is not None:
                    try:
                        for event in mux.events(pad.poll(now), now, "evdev"):
                            self.handle_event(event)
                    except OSError:
                        pad.close()
                        pad = None
                ctrl = self.renderer.controller
                raw = self.renderer.joystick
                if ctrl and not sdl.SDL_GameControllerGetAttached(ctrl):
                    sdl.SDL_GameControllerClose(ctrl)
                    self.renderer.controller = ctrl = None
                    previous_pad.clear()
                if raw and not sdl.SDL_JoystickGetAttached(raw):
                    sdl.SDL_JoystickClose(raw)
                    self.renderer.joystick = raw = None
                    previous_pad.clear()
                if ctrl is None and raw is None:
                    mapper.poll_stick(0, 0, now)
                    ctrl = self.renderer.open_controller()
                    raw = self.renderer.joystick
                if ctrl or raw:
                    axes = mapper.mapping["stick"]["axes"]
                    ix, iy = int(axes["x"]), int(axes["y"])
                    if ctrl:
                        buttons = mapper.mapping["gamepad_buttons"]
                        pressed = {action for action, idx in buttons.items()
                                   if sdl.SDL_GameControllerGetButton(ctrl, int(idx))}
                        ax = sdl.SDL_GameControllerGetAxis(ctrl, ix) / 32767
                        ay = sdl.SDL_GameControllerGetAxis(ctrl, iy) / 32767
                        dpad = next((action for action in DIRECTIONS if action in pressed), None)
                    else:
                        buttons = mapper.mapping["joystick_buttons"]
                        pressed = {action for action, idx in buttons.items()
                                   if sdl.SDL_JoystickGetButton(raw, int(idx))}
                        count = sdl.SDL_JoystickNumAxes(raw)
                        ax = sdl.SDL_JoystickGetAxis(raw, ix) / 32767 if ix < count else 0
                        ay = sdl.SDL_JoystickGetAxis(raw, iy) / 32767 if iy < count else 0
                        if b"trimui" in (sdl.SDL_JoystickName(raw) or b"").lower():
                            ay = -ay
                        hat = sdl.SDL_JoystickGetHat(raw, 0) if sdl.SDL_JoystickNumHats(raw) else 0
                        dpad = next((action for action in DIRECTIONS
                                     if action in pressed or hat & mapper.mapping["hat"][action]), None)
                    events = [InputEvent(action, "gamepad") for action in buttons
                              if action in pressed - previous_pad and action not in DIRECTIONS]
                    previous_pad = pressed
                    events.extend(mapper.poll_stick(ax, ay, now, dpad))
                    for event in mux.events(events, now, "sdl"):
                        self.handle_event(event)
                self.tick()
                if not self.quit_requested:
                    frame = self.current_frame()
                    if frame != previous_frame:
                        self.renderer.draw(frame)
                        previous_frame = frame
                sdl.SDL_Delay(frame_ms)
        finally:
            if pad is not None:
                pad.close()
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

    from .install import VersionChoice

    def fake_install(choice, update, *, verify=False):
        update(1.0)
        return "test", choice.version

    diag_calls = []
    renderer = RecordingRenderer()
    app = TrimCraftApp(renderer, exec_fn=fake_exec,
                       run_diagnostics=lambda: diag_calls.append(1) or "diagnostics.txt",
                       downloads_provider=lambda: ([VersionChoice("0.0.0", "Releases")], ""),
                       downloads_installer=fake_install)
    mapper = app.mapper

    def act(action: str) -> None:
        app.handle_event(InputEvent(action, "synthetic"))
        app.tick()
        app.draw_once()
        if isinstance(app.current, DownloadsScreen) and app.current._planning:
            app.current._planning.join(timeout=5)
        if isinstance(app.current, DownloadsScreen) and app.current._thread:
            app.current._thread.join(timeout=5)
        app.tick()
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
        act("context")
        if isinstance(app.current, VirtualKeyboardScreen):
            act("back")
        if not isinstance(scr, DownloadsScreen):
            act("options")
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
    assert downloads.progress() == 1, "download never completed"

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

    os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
    renderer, note = create_renderer(prefer_pygame=not args.headless,
                                     fullscreen=args.fullscreen)
    if note:
        print(f"ui: {note}", file=sys.stderr)
    instances = None
    launch_factory = None
    account_store_dir = None
    on_offline_username = None
    on_fps_toggle = None
    _paths = None
    if not isinstance(renderer, HeadlessTextRenderer):
        instances = []
        instance_status = ""
        # Device path: real instances + Play execs launcher.run, which
        # performs bootstrap mounts, swap, gptokeyb2 and the JVM launch.
        try:
            from .bootstrap import TrimCraftPaths, parse_config_file
            from .instances import create_instance, list_instances, load_instance
            _paths = TrimCraftPaths.resolve()
            # Client ID may live in trimcraft.conf (0600 file on device).
            _cfg = parse_config_file(_paths.home / "trimcraft.conf")
            if _cfg.get("TRIMCRAFT_MS_CLIENT_ID") and \
                    not os.environ.get("TRIMCRAFT_MS_CLIENT_ID"):
                os.environ["TRIMCRAFT_MS_CLIENT_ID"] = \
                    _cfg["TRIMCRAFT_MS_CLIENT_ID"]
            account_store_dir = str(_paths.home / "accounts")

            def on_offline_username(name, _home=_paths.home):
                d = Path(_home) / "accounts"
                d.mkdir(parents=True, exist_ok=True)
                (d / "offline_username.txt").write_text(
                    name + "\n", encoding="utf-8")

            def on_fps_toggle(enabled, _home=_paths.home):
                try:
                    _cf = Path(_home) / "trimcraft.conf"
                    _d = parse_config_file(_cf)
                    _d["FPS_COUNTER"] = "1" if enabled else "0"
                    _cf.write_text("".join(f"{k}={v}\n" for k, v in _d.items()),
                                   encoding="utf-8")
                except Exception:
                    pass

            _names = list_instances(_paths.home)
            if not _names and not _paths.instances.exists():
                create_instance(_paths.home, "mc112", "1.12.2",
                                jvm_profile="maxfps", width=640, height=480)
                create_instance(_paths.home, "mc2641", "26.4.1",
                                jvm_profile="trimui", width=640, height=360)
                _names = list_instances(_paths.home)
                instance_status = "Open Downloads to install an instance."
            _labels = []
            for _n in _names:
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
        except (OSError, ValueError) as exc:
            print(f"TrimCraft: could not read instances: {exc}", file=sys.stderr)
            instance_status = "Could not read the TrimCraft installation. Check device storage."
        from .install import install_choice, load_catalog

        def _dl_provider():
            return load_catalog(_paths)

        def _dl_install(choice, progress, *, verify=False):
            return install_choice(_paths, choice, progress, verify=verify)

        def launch_factory(key, label):  # noqa: F811
            return [sys.executable, "-m", "launcher.run",
                    "--instance", key]
    app = TrimCraftApp(renderer, instances=instances,
                       launch_cmd_factory=launch_factory,
                       account_store_dir=account_store_dir,
                       on_offline_username=on_offline_username,
                       on_fps_toggle=on_fps_toggle, runtime_paths=_paths,
                       downloads_provider=locals().get("_dl_provider"),
                       downloads_installer=locals().get("_dl_install"))
    launch_status = os.environ.pop("TRIMCRAFT_LAUNCH_STATUS", "")
    if launch_status or locals().get("instance_status"):
        app.screens[0].status = launch_status or instance_status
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
