# TrimCraft HANDHELD UI — design notes (prototype)

Hardware/target: **TrimUI Smart Pro, 1280×720, muOS native app** (no
PortMaster), Python at `/opt/python` on device (SDL2 via pygame if present;
custom `mali` SDL2 `/usr/lib64/libSDL2.so`), 1 GB RAM. A LOVE-based launcher
exists on-device today (`/mnt/mmc/ports/minecraftjava/minecraft-launcher/main.lua`,
host copy `/tmp/opencode/device-port/minecraft-launcher/main.lua`); its
instance labels and runtime names are reused below as stub data. Its relevant
lessons: fullscreen SDL surface, gamepad `a` = confirm, instance list =
which `*.start` files exist, runtimes checked before showing the menu.

## Install layout (native muOS app — no PortMaster)

```
copy  trimcraft/          ->  /mnt/mmc/TrimCraft/            (TRIMCRAFT_HOME)
copy/link TrimCraft.sh    ->  /mnt/mmc/ROMS/Ports/TrimCraft.sh
```

`TrimCraft.sh` (`#!/bin/bash`, `set -u` — full `set -euo pipefail` is avoided
because muOS shells/probes should not abort on a benign failed optional
lookup): resolves its own real directory (following symlinks), locates
`TRIMCRAFT_HOME` (env override → script dir → `../../TrimCraft` relative to
`ROMS/Ports/` → `/mnt/mmc/TrimCraft`), finds python3
(`/opt/python/bin/python3` first, then `PATH`), exports `TRIMCRAFT_HOME`,
and **`exec`s** `python3 -m launcher.ui`. Because it execs, there is no
leftover shell; when the UI (or the game it execs into) exits, control
returns cleanly to the muOS frontend with no TrimCraft-owned processes left
running. Weston mount/cleanup and PortMaster-style runtime handling are
explicitly **not** TrimCraft.sh's job — the core-side bootstrap owns those.

No `control.txt`, no harbourmaster/port.json, no PortMaster preamble.

## Screens (tab order, shoulders switch)

| # | Tab | Content (prototype stub data) | A confirm | X context | Y options |
|---|-----|-------------------------------|-----------|-----------|-----------|
| 0 | Home/Play | Instances (Vanilla/Forge 1.7.10, 1.12.2, Vanilla 26.4.1 — from LOVE `fileMappings`) + Exit | Play (handoff, see below) | Instance info | Options stub |
| 1 | Instances | Same instances with keys (`vanilla-1.12.2`…) | Play | edit/rename/delete (planned) | stub |
| 2 | Downloads | Download jobs with progress bars; ticks while active | Pause/Resume | — | — |
| 3 | Mods | `[x]/[ ]` mod toggles | Enable/Disable | — | — |
| 4 | Java | Runtimes from LOVE `runtimes.txt`/`port.json` (zulu8, zulu17, weston) | Details | — | — |
| 5 | Accounts | Saved accounts; “+ Add Microsoft account”; approval-pending notice when unconfigured | Add sign-in (device-code screen) / select account | — | Remove (arm → press A again) |
| 6 | Settings | Music/SFX toggles, glyph mode, stick repeat note, confirm-button probe note | Toggle/change | — | — |
| 7 | Diagnostics | “Run diagnostics now”, About | Run → redacted `diagnostics.txt` via `launcher/diagnostics.py` | — | — |

Pushed screen: **Device-code** (from Accounts): big user code, “Open
https://www.microsoft.com/link on your phone/PC”, QR hook (`launcher/ui.py
render_qr_lines`: real QR matrix only if the optional `qrcode` lib happens
to be present — host: absent, so it draws the URL text placeholder; never a
fake QR). B cancels.

Layout: logical **1280×720** everywhere; `PygameRenderer` letterboxes/scales
(`compute_scale`) to the real window. Dark theme, green accents
(`COLORS` in `ui.py`). Footer hints are **text-safe by default**
(`[A] [B] [X] [Y] [L1] [R1]`) — circled glyphs ⒶⒷⓍⓎ only with
`TRIMCRAFT_GLYPH_MODE=unicode`, because device SDL fonts often lack them
(tofu boxes).

## Controls

Abstract actions (`launcher/controller.py`): `confirm back context options
tabL tabR up down left right`. Screens never see key codes.

| Action | Gamepad (SDL default*) | Keyboard fallback |
|--------|------------------------|-------------------|
| confirm | button 0 (A/south) | Return / Space |
| back | button 1 (B/east) | Esc / Backspace |
| context | button 2 (X/west) | X |
| options | button 3 (Y/north) | Y |
| tabL / tabR | L1 / R1 (buttons 4/5) | Tab or Q / E |
| up/down/left/right | D-pad (11–14) or hat, left stick (deadzone 0.5, 350 ms initial delay, 120 ms repeat) | Arrows / WASD |

\* **Unverified probe assumption.** Defaults in `controls/mapping.json` are
standard SDL2/Xbox-style indices. The TrimUI `mali` SDL2 driver under muOS
may report differently (incl. A/B physical positions). On device: run the
UI, press each button, confirm the footer action matches; if A/B are swapped
swap `0↔1` in `controls/mapping.json` — a data change, never code. Remapping
file is looked up at `trimcraft/controls/mapping.json`; missing file →
built-in defaults.

## Handing off to the game (1 GB RAM rule)

Play does **not** spawn the game as a child and keep the UI resident:

```
Home A ──► renderer.close()   (pygame.quit())
        ──► gc.collect()
        ──► os.execvpe(game_launcher)     # process image replaced
```

`handoff_to_launch()` in `ui.py` enforces close-before-exec (the headless
selftest asserts this exact order with an injected fake exec). After exec,
the kernel has freed the Python/SDL footprint before Minecraft starts;
when the game exits, muOS frontend regains control (TrimCraft.sh already
exec’d, so there is no shell either). If a future core launcher runs the
game via a script that returns, TrimCraft.sh/muOS re-launches the UI from
the Ports menu as needed — the UI process itself never survives Play.

## Auth (`launcher/auth.py`) — summary

Legitimate Microsoft device-code flow only: devicecode request
(scope `XboxLive.signin offline_access`) → user approves at
microsoft.com/devicelogin → poll token → Xbox Live `user_authenticate`
(RPS) → XSTS `authorize` → Minecraft `login_with_xbox` → profile/
entitlements; refresh via stored MS refresh token. Injectables:
`client_id` (or env `TRIMCRAFT_MS_CLIENT_ID` — **unset ⇒ clear
“application approval pending” error; no client ID is hard-coded, and none
may be copied from a third party**), `transport`, `sleep`, `now`.
`AccountStore(dir)` writes per-account JSON at **0600** (dir 0700, atomic
temp+replace) and warns if the filesystem (FAT/exFAT SD) ignores chmod —
prefer internal storage for the store dir. Logging is redacted by design
(steps/status/error-codes only). See the module docstring for full notes.

## Diagnostics (`launcher/diagnostics.py`)

`collect()` writes a redacted text report (0600): platform/Python, free
space, Java versions probed, last-60-lines of the newest candidate log with
AccessToken/refresh_token/Bearer/JWT/XBL3.0 patterns redacted. Callable from
the Diagnostics screen and CLI: `python3 -m launcher.diagnostics --log …`.

## Running / verifying (host, no device, no display)

Host finding (2026-12-25): Python 3.15, **pygame absent, `qrcode` absent** —
hence the headless text renderer is the host path and pygame is guarded.

```sh
cd trimcraft/
python3 -m launcher.ui --headless-selftest   # tours all screens, exits 0
python3 -m unittest discover -s tests -p "*_test.py" -v  # auth_test.py (mocked transport)
# (the *_test.py pattern is needed because the file is named auth_test.py)
python3 -m launcher.ui                       # prints one headless Home frame
bash -n TrimCraft.sh                         # entry-script syntax check
```

On device (owner of device lane): install per layout above, ensure
`/opt/python/bin/python3` + pygame/SDL2 availability, probe the mapping
above, set `TRIMCRAFT_MS_CLIENT_ID` once the Azure app is approved, run
`TrimCraft.sh -- --headless-selftest` equivalent via the shell if needed.

## Blockers / open items

- pygame presence on device `/opt/python` unverified (host: absent → headless).
- Microsoft client-ID app approval pending (by design: clear error until set).
- Button/axis mapping probe-based defaults until verified on the real pad.
- Stub data (instances/mods/downloads/runtimes/accounts) awaits the core
  launcher’s real providers; interfaces (`TrimCraftApp` constructor args)
  already accept injected data/hooks.
