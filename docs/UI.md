# TrimCraft handheld UI

The launcher targets the TrimUI Smart Pro running muOS. It uses
pygame when available and can run directly against SDL2 and SDL2_ttf.

## Install layout (native muOS app — no PortMaster)

```
copy  trimcraft/          ->  /mnt/mmc/TrimCraft/            (TRIMCRAFT_HOME)
copy/link TrimCraft.sh    ->  /mnt/mmc/ROMS/Ports/TrimCraft.sh
```

`TrimCraft.sh` follows symlinks to locate the application. It honors
`TRIMCRAFT_HOME`, then looks in `/opt/trimcraft`, the script directory,
and the SD card's `TrimCraft` directory. It uses `TRIMCRAFT_PYTHON`
when set, otherwise it prefers `/opt/python/bin/python3` over `PATH`.

The entry script pauses the muOS frontend and runs the fullscreen UI
in a child process. The shell resumes the frontend when the UI exits.
The launcher bootstraps Weston and the Java runtime when starting a game.

## Screens (tab order, shoulders switch)

| # | Tab | Content | A confirm | X context | Y options |
|---|-----|-------------------------------|-----------|-----------|-----------|
| 0 | Home/Play | Installed instance profiles and Exit | Play (handoff, see below) | Instance info | Options stub |
| 1 | Instances | Installed instance profiles and their keys | Play | edit/rename/delete (planned) | stub |
| 2 | Downloads | Java Edition version picker and download progress | Install or play selected version | Refresh list | Verify and repair files |
| 3 | Mods | `[x]/[ ]` mod toggles | Enable/Disable | — | — |
| 4 | Java | ARM64 Java runtimes | Download missing runtime or show location | — | — |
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

| Action | TrimUI Smart Pro | Keyboard |
|--------|------------------|----------|
| Confirm | A | Return / Space |
| Back | B | Esc / Backspace |
| Context / Options | X / Y | X / Y |
| Previous / Next tab | L1 / R1 | Tab or Q / E |
| Move and adjust | D-pad or left stick | Arrows / WASD |
| Exit launcher | MENU | F4 |

Hold a direction to repeat. The selected row stays visible on long
lists. The built-in pad is discovered by name through Linux input
devices. SDL controller and keyboard support provide fallback input.
Button and stick settings live in `controls/mapping.json`.

## In-game controls and text entry

The left stick walks. The right stick looks around and moves the mouse
in Minecraft menus. R2 clicks or attacks, L2 uses or places, L1/R1
change the hotbar slot, A jumps, X opens inventory, Y opens chat and
Start pauses. Hold Select with L2 to sprint or R2 to crouch. MENU or
Start+Select returns to TrimCraft.

1. Open chat with Y, or point at a Minecraft text field and click it
   with R2.
2. Hold Select and tap Y for general typing. For a server address,
   hold Select and tap X instead. Release Select to type.
3. D-pad up/down cycles the character in the Minecraft text field.
   Right or A advances to the next character, left or B goes back,
   and X toggles case in general typing mode.
4. Start sends Enter and closes typing mode. Select cancels the entry.
   To select existing text before opening typing mode, use
   Select+D-pad Left.

These bindings use `controls/minecraft.gptk` and gptokeyb2's text input
engine. See the [gptokeyb2 state and text input documentation](https://github.com/PortsMaster/gptokeyb2/blob/master/ADVANCED_USAGE.md).

## Controller troubleshooting

The menu can read the built-in controller through evdev, SDL
GameController or raw SDL joystick. SDL remains available when the evdev
device opens but stays silent. The input mapper filters duplicate actions
reported by more than one path.

For a short input trace on the handheld, run the Ports entry over SSH,
press D-pad Down, move the left stick, and press R1 and A. The trace
lists the evdev node it opened and the menu actions it received.

```sh
TRIMCRAFT_INPUT_DEBUG=1 bash /mnt/mmc/ROMS/Ports/TrimCraft.sh > /tmp/trimcraft-input.log 2>&1
```

If the built-in controller has an unusual device name, set
`TRIMCRAFT_INPUT_DEVICE=/dev/input/eventN` to try its explicit evdev node.

## Handing off to the game (1 GB RAM rule)

Play does **not** spawn the game as a child and keep the UI resident:

```
Home A ──► renderer.close()   (pygame.quit())
        ──► gc.collect()
        ──► os.execvpe(game_launcher)     # process image replaced
```

`handoff_to_launch()` closes the renderer before replacing the UI
process with the game launcher. After game shutdown and cleanup, the
launcher opens TrimCraft again. To return to muOS, select **Exit
TrimCraft** or press **MENU** from the launcher.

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

```sh
cd trimcraft/
python3 -m launcher.ui --headless-selftest
python3 -m unittest discover -s tests -t .
python3 -m unittest tests.auth_test
bash -n TrimCraft.sh
```

On the handheld, check A/B, L1/R1, the D-pad and both sticks. In
Minecraft, check mouse movement and click, movement, chat input, and
return to TrimCraft via MENU. Both launcher control paths can be
configured in `controls/mapping.json`.
