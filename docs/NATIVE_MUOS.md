# NATIVE_MUOS — running TrimCraft on muOS **without PortMaster**

Date: 2026-12-25. User decision: PortMaster is NOT required. This replaces the
PortMaster `.start` assumptions with native muOS app/content mechanisms.
Tags: **[Src]** · **[Local]** · **[Speculation]** · ⚠ version split matters.

## 0. ⚠ Version split: 2508.x (Goose) vs 2601/2606 (Jacaranda/Andromeda)

muOS renamed to MustardOS; docs now describe current = 2606 Andromeda, archive
includes **2508.0–2508.4 Goose** and 2601 Jacaranda [Src: https://muos.dev/installation/first-steps].
The device target per task is **2508.x**. Several modern mechanisms are
**Jacaranda+ only** and must not be assumed on 2508:

- `SETUP_APP` + `/run/muos/storage/application/<App>` bind mount: Application Runner
  FAQ explicitly: *“for the 2601.0 JACARANDA and 2606.0 ANDROMEDA releases only”*
  [Src: https://community.muos.dev/t/application-runner/1282 (2026-02-06)].
  Real-world app code guards it: `if command -v SETUP_APP … else # Legacy muOS
  (pre-Jacaranda). SETUP_SDL_ENVIRONMENT … APP_DIR="$(dirname "$(realpath "$0")")"`
  [Src: https://raw.githubusercontent.com/milouk/artie/main/mux_launch.sh].
  → **Our launcher script must use the same fallback pattern**, resolving its own
  directory, never hardcoding `/mnt/mmc`.
- Task Toolkit at `/opt/muos/share/task` (Andromeda docs) [Src: https://muos.dev/tasks/writing]
  — do not rely on it for 2508. **[Speculation: 2508 has an older TASK equivalent; verify on device.]**

## 1. The two native entry mechanisms

### 1.1 Applications: `MUOS/application/<App>/mux_launch.sh` (recommended primary)

- A `.muxapp` is a plain ZIP containing one folder `<App>/mux_launch.sh` (+ files);
  Archive Manager unpacks it to `MUOS/application/` on SD1; every folder there appears
  in **Applications** [Src: https://pocketkode.com/blog/install-apps-muos-archive-manager-muxapp (2026-09-26, tested on 2601 Jacaranda); corroborated for 2508.4 in forum reports of copying app folders to `/mnt/mmc/MUOS/application/` [Src: https://community.muos.dev/t/artie-scraper-light-and-fast-artwork-scraper-v2-0-0/682]].
  Manual install (no Archive Manager) = copy the folder; that is exactly the
  “standalone folder + one entry script” the user asked about.
- On 2508 there is **no `.muapp`** (that name appears in the task brief); the
  current extension in all sources is **`.muxapp`** [Src: PocketKode guide above].
- `mux_launch.sh` headers parsed by frontend: `# HELP:`, `# ICON:`, `# GRID:`;
  optional `mux_lang.ini` alongside for localized name/help; custom icon glyph at
  `glyph/<icon>.png` [Src: Application Runner FAQ; muTube mux_launch.sh https://raw.githubusercontent.com/luuhbo/muTube/main/mux_launch.sh].
- Standard prologue (Jacaranda form; adapt per §0):
  ```sh
  #!/bin/sh
  # HELP: TrimCraft Minecraft launcher
  # ICON: trimcraft
  # GRID: TrimCraft
  . /opt/muos/script/var/func.sh
  APP_BIN="trimcraft"          # (python entry / binary name, used for governor + foreground tracking)
  SETUP_APP "$APP_BIN" ""      # Jacaranda+; guarded on 2508 (see §0)
  ```
  `func.sh` provides `GET_VAR/SET_VAR`, governor handling, SDL environment setup
  (`SETUP_SDL_ENVIRONMENT` on legacy, `SETUP_STAGE_OVERLAY` optional on new)
  [Src: Application Runner FAQ; Artie/muTube scripts above].
- **Working directory:** not guaranteed to be the app dir — real apps `cd` explicitly:
  muTube `cd "$LOVEDIR"`, Artie `cd "$ARTIE_DIR"` [Src: both raw mux_launch.sh above].
  **Rule: our script resolves `APP_DIR` itself and `cd "$APP_DIR"` before anything.**
- **Environment the frontend/launcher provides:** SDL vars via setup helpers, correct
  `HOME`/`XDG_DATA_HOME` assignment is the *app's* job in legacy examples (muTube/Artie
  export both pointing at app static dir) [Src: same]. Storage location via
  `GET_VAR "device" "storage/rom/mount"` (SD1/SD2 aware) [Src: muTube mux_launch.sh].
  Do **not** hardcode `/mnt/mmc` or `/mnt/sdcard` (breaks on SD2/future layouts)
  [Src: Application Runner FAQ].
- **Execution/lifetime:** frontend runs `mux_launch.sh` in the foreground; when it
  exits, control returns to the frontend. Apps signal foreground via
  `SET_VAR "system" "foreground_process" "<bin>"` and `echo app > /tmp/act_go`
  in examples [Src: muTube/Artie]. Blocking script = no return-to-menu until exit —
  our Python launcher must therefore *be* the foreground process (or exec/wait it),
  and always clean up (§5).

### 1.2 Content entries: `ROMS/PORTS/<Name>.sh` (optional secondary)

- Forum guidance: scripts can be run from Explore Content by setting the core to
  **External – Ports**, “as port launchers are .sh scripts” [Src: https://community.muos.dev/t/adding-custom-scripts/1514/4 (2026-05-17)].
  This is how PortMaster ports surface: a `.sh` in `ROMS/PORTS/` next to the game
  folder in `ports/` [Src: https://muos.dev/installation/portmaster — example tree
  `ports/stardewvalley/…` + `roms/PORTS/Stardew Valley.sh`].
- ⚠ **[Speculation] cwd and env for PORTS `.sh` entries on 2508 are not documented**
  in sources found; PortMaster `.start` scripts explicitly `cd $GAMEDIR`, suggesting
  cwd is *not* guaranteed. Same rule as §1.1: self-resolve path, `cd`, set env.
- **Recommendation:** ship the `MUOS/application/TrimCraft/` app as the real entry;
  optionally add a 3-line `ROMS/PORTS/TrimCraft.sh` shim that execs
  `…/MUOS/application/TrimCraft/mux_launch.sh` for users who browse Explore instead.
  Do not duplicate logic in two scripts.

### 1.3 Autostart / hooks

- No documented 2508 autostart-hook API was found in primary sources.
  [Speculation: user-init scripts exist per a 2508 forum thread title “user init
  scripts” — unverified mechanism; device agent should check `/opt/muos` on-device
  read-only before designing hooks.] **TrimCraft needs no autostart**: launch-on-demand
  via Applications is sufficient. Do not build boot hooks.

### 1.4 `/run/muos/storage/application` bind (Jacaranda+ only)

On 2601+: `SETUP_APP` bind-mounts the app folder (SD1 or SD2) to
`/run/muos/storage/application/<app>`, so apps needn't care which card holds them
[Src: Application Runner FAQ]. On 2508 use the legacy fallback (script-relative
`APP_DIR`) [Src: Artie mux_launch.sh]. Our code should *try* the bind path and fall
back — exactly Artie's pattern — so one codebase serves both.

## 2. Recommended native layout

```
SD1 (storage/rom/mount, via GET_VAR — never hardcoded):
  MUOS/application/TrimCraft/            ← the app (install = copy folder, or .muxapp via ARCHIVE/Archive Manager)
    mux_launch.sh                        ← HELP/ICON/GRID headers, §1.1 prologue, cd, cleanup trap
    glyph/trimcraft.png                  ← optional icon (ICON: trimcraft)
    mux_lang.ini                         ← optional
    trimcraft.py                         ← our Python launcher (SDL2 UI, §3)
    conf/                                ← persistent: settings, tokens (0600, see AUTHENTICATION.md)
    data/                                ← persistent: .minecraft saves/worlds — must survive .muxapp updates
    logs/                                ← app.log (PocketKode: apps log in own folder [Src: guide])
    runtime/
      weston_pkg_0.2.squashfs            ← bundled copy option (§4b) — or symlink/probe (§4a)
      javas/…                            ← mounted Java runtimes (squashfs) if bundling
    gptokeyb2.armhf  minecraft.gptk      ← bundled input tools (§3) — or system copy if present
  ROMS/PORTS/TrimCraft.sh                ← optional 3-line shim → mux_launch.sh (§1.2)
  ARCHIVE/TrimCraft.muxapp               ← optional distributable (ZIP of TrimCraft/ above)
```

Notes:
- **Updates:** Archive Manager unpacks over the existing folder; files present in the
  new package (incl. `config.ini`) are replaced, files absent (e.g. `data/`, `logs/`)
  survive [Src: PocketKode guide]. ⇒ Keep mutable state in `conf/ data/` and *exclude*
  them from shipped `.muxapp`, or accept config reset on update. Document in-app.
- **Uninstall (2601):** delete `MUOS/application/TrimCraft/` folder manually; no
  uninstall button [Src: PocketKode guide]. Same on 2508 [Speculation: verify].

## 3. Controller input without PortMaster

Three distinct consumers — do not conflate:

1. **Our Python launcher UI:** direct SDL2 gamepad input. Precedent on muOS:
   Artie (pygame-ce) “pygame/SDL2 handles controller input directly”, preloads muOS's
   system SDL2 (`/usr/lib/libSDL2-2.0.so.0`, `mali` driver) because PyPI wheels bundle a
   headless SDL2, and sets `SDL_GAMECONTROLLERCONFIG_FILE=/usr/lib/gamecontrollerdb.txt`
   [Src: https://raw.githubusercontent.com/milouk/artie/main/mux_launch.sh].
   → TrimCraft Python should do the same (system SDL2 + gamecontrollerdb), **no gptokeyb needed for menus**.
2. **The Java game window:** Minecraft (LWJGL2/GLFW) wants keyboard/mouse events.
   Options:
   a. **gptokeyb/gptokeyb2 as a standalone binary** — this is all PortMaster ever was
      here: `$GPTOKEYB2 "java" -c minecraft.gptk &` [Src: Dia2809 scripts];
      PortMaster's muOS `control.txt` just defaults GPTOKEYB2 to
      `env LD_PRELOAD=…/libinterpose.<arch>.so …/gptokeyb2` [Src: https://github.com/PortsMaster/PortMaster-GUI/blob/5eea4cbc…/PortMaster/muos/control.txt].
      Outside PortMaster: locate/copy the binary (`gptokeyb2.armhf` — muTube references
      `MUOS/PortMaster/gptokeyb2.armhf` even when not launched via PortMaster GUI
      [Src: muTube mux_launch.sh]), launch it targeting process `java` with our
      `minecraft.gptk`, **kill it when Java exits** (muTube: `kill -9 $(pidof gptokeyb2.armhf)`).
      The `libinterpose` preload detail: include only if the on-device binary needs it
      [Speculation: test both ways on device].
   b. Native SDL/gamepad support inside newer MC/Fabric mods — out of scope/unproven.
   ⇒ **Plan (a);** bundle `gptokeyb2` + `.gptk` under `runtime/` (binary is small;
   measure on device) or probe for an existing muOS-bundled copy first.
3. **Exit-combo:** gptokeyb2's default Select+Start exit [Src: https://github.com/PortsMaster/PortMaster-New/blob/main/AGENTS.md]
   — keep for the Java child only; our launcher needs its own B=start-back handling.

## 4. Westonpack runtime: reuse vs bundle vs extract

Official size: **`weston_pkg_0.2.aarch64.squashfs` = 52.8 MB**
[Src: https://portmaster.games/installation/runtimes/ (release 2025-07-24);
https://github.com/PortsMaster/PortMaster-New/blob/main/runtimes/weston_pkg_0.2.aarch64.squashfs “52.8 MB”].
Extracted size: **not published** — device agent measures with `unsquashfs -stat`/`du`
before deciding; [Speculation: typically 2–4× compressed for this class of image ⇒
~100–200 MB; do not quote] .

| Option | Size cost | Mount needed? | Coupling / risk |
|---|---|---|---|
| **(a) Reuse PortMaster-installed copy** — probe known libs dirs (`/opt/tools/PortMaster/libs`, `$XDG_DATA_HOME/PortMaster/libs`, `/roms/ports/PortMaster/libs` — the exact search order in every `.start` script [Src: Dia2809 scripts]), mount read-only at `/tmp/weston` | 0 | yes (loop mount, needs privileges — PortMaster scripts use `$ESUDO`) | Couples to PortMaster being installed — contradicts “not required” if it's the *only* path. Fine as fallback/cache. |
| **(b) Bundle a copy** in `TrimCraft/runtime/weston_pkg_0.2.squashfs` (52.8 MB), mount-identical to (a) | +52.8 MB | yes | Self-contained per user decision. License: Westonpack repo is MIT but Core4ES binary license unstated (GRAPHICS.md §1) — bundling is a redistribution gray area; personal-device use is the safe frame. |
| **(c) Extract** squashfs into `TrimCraft/runtime/weston/` (`unsquashfs`), run `westonwrap.sh` from plain files | largest (measure) | **no mount** | Attractive on muOS (app folder may be bind-mounted read-… ⚠ unknown writability of `MUOS/application` at runtime — Weston/Xwayland may want writable state dirs; point those at `data/`). Risk: scripts may assume mount-point layout/symlinks. Must test `westonwrap.sh` paths on device. |

**Verdict:** (b) bundled squashfs as primary (matches proven PortMaster invocation
exactly, mount code copied from `.start` templates minus PortMaster preamble),
(a) probed-reuse as transparent fallback if bundled file missing/corrupt,
(c) only if mount proves impossible in native-app context (device test decides:
can `mux_launch.sh` run `mount`? muOS apps run with broad privileges per PocketKode
“Apps on muOS run with full access to the system” [Src: guide] — promising but verify).
Replace PortMaster preamble with: `controlfolder` probing (§4a order), `ESUDO`
detection (`sudo`/`su -c`/direct-root — **[Speculation: muOS shell user is root;
verify `id` on device]**), own `DEVICE_RAM` detection (`/proc/meminfo`) for `-Xmx`.

## 5. Return-to-frontend cleanup (checklist for mux_launch.sh)

Borrowed from `.start` scripts + muTube/Artie patterns:
1. `trap` on EXIT/INT/TERM in `mux_launch.sh`.
2. Kill gptokeyb2 (`pidof gptokeyb2*`), kill leftover `playbgm.sh/mpg123` if we
   started audio [Src: muTube/Artie kill lines].
3. `westonwrap.sh cleanup`, then `umount /tmp/weston /tmp/javaruntime` (guard with
   `PM_CAN_MOUNT`-equivalent own check — without PortMaster, probe mountability).
4. `CAFFEINE off` if we used `CAFFEINE on` (Jacaranda+ helper, guarded by
   `command -v` for 2508) [Src: Artie].
5. Restore `foreground_process` unset/empty via `SET_VAR` [Speculation: frontend
   resets it; examples only set it — mirror examples, don't invent].
6. Log everything to `logs/app.log`; never exit.ui-less silent (frontend shows
   nothing on instant-exit — PocketKode troubleshooting [Src: guide]).

## 6. Open device-verification items (for device agent, read-only first)

- `id`, mount capability from an app context, `GET_VAR device storage/rom/mount` value/shapes on 2508.
- Does `/opt/muos/script/var/func.sh` on 2508 export `SETUP_APP`? (expect no, per §0)
- Writability of `MUOS/application/TrimCraft/` at runtime; `/tmp` size (Weston+Java mounts live there in templates).
- Existing `gptokeyb2.armhf` location + whether `libinterpose` needed.
- Extracted size of `weston_pkg_0.2.squashfs` (`unsquashfs -stat`) for option (c) costing.
