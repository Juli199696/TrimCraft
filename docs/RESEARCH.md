# RESEARCH — launchers, PortMaster Minecraft, ARM64 suitability

Date: 2026-12-25 (fetched this session). Host-only research; no device access.
Tags: **[Src]** = cited URL · **[Local]** = verified on-device fact given in task brief · **[Speculation]** = unproven.

## 1. PortMaster `minecraftjava`

### 1.1 Official listing

- `portmaster.games/port/?name=minecraftjava` returned **“We couldn't find that port”**
  when fetched 2026-12-25 [Src: https://portmaster.games/port/?name=minecraftjava].
  Interpretation: minecraftjava is **not an official PortsMaster port**; the working
  scripts live in a personal repo and are installed manually/sideloaded.
  [Speculation: a listing may exist under a different slug — search PortsMaster-Info
  `ports.json` before concluding: https://raw.githubusercontent.com/PortsMaster/PortMaster-Info/main/ports.json]

### 1.2 Source repo: Dia2809/Minecraft-startfiles-PortMaster

[Src: https://github.com/Dia2809/Minecraft-startfiles-PortMaster] — 9 commits, 2 stars,
no license file, no description. README says new versions must be tested on
Rocknix/muOS/Knulli and only PR'd to PortsMaster in batches of 2–5
[Src: https://raw.githubusercontent.com/Dia2809/Minecraft-startfiles-PortMaster/main/README.md].
Credits: Damo2809 (1.7.10-Forge, 1.7.10-Vanilla, 1.16.5-Fabric), MrTschnitzel
(1.7.10-Forge-Performance), gfififidl (1.12.2-Vanilla/-Forge) [Src: README above].

Files present: `1.7.10.start`, `1.7.10-Forge.start`, `1.7.10-Forge-Performance.start`,
`1.12.2.start`, `1.13.start`, `1.16.5-Fabric.start`, `minecraft.gptk`, `options.txt`,
`.minecraft/`, `minecraft-launcher/` [Src: repo tree page].

**Known installed layout vs upstream:** brief states device has
`/mnt/mmc/ports/minecraftjava` with `1.7.10.start`, `1.12.2-Forge.start` **[Local]**.
Upstream repo has no `1.12.2-Forge.start` filename (only `1.12.2.start`) — the device
layout is a renamed/adapted copy. Treat upstream scripts as a *template*, not the
installed truth. `launcher.lua` is referenced in README but no such file was in repo tree.

### 1.3 How the upstream scripts work (all three fetched raw)

Common pattern (PortMaster preamble → mount runtimes → gptokeyb → westonwrap → java):

1. **PortMaster preamble:** locate `controlfolder` (`/opt/system/Tools/PortMaster`,
   `/opt/tools/PortMaster`, `$XDG_DATA_HOME/PortMaster`, else `/roms/ports/PortMaster`),
   `source control.txt`, `get_controls` — this provides `$directory`, `$ESUDO`,
   `$GPTOKEYB2`, `$DEVICE_RAM`, `pm_message/pm_finish` [Src:
   https://raw.githubusercontent.com/Dia2809/Minecraft-startfiles-PortMaster/main/1.7.10.start].
2. **Westonpack mount:** ensure `weston_pkg_0.2.squashfs` in `$controlfolder/libs/`
   (download via `harbourmaster runtime_check` if missing), mount at `/tmp/weston`.
3. **Java mount:** squashfs JRE/JDK mounted at `/tmp/javaruntime`, `JAVA_HOME` set.
4. **Controller:** `$GPTOKEYB2 "java" -c "$GAMEDIR/minecraft.gptk" &` — gptokeyb2
   watches for process `java` and translates pad→keyboard/mouse per `minecraft.gptk`
   (left analog WASD, right analog mouse, A=space/jump, B=q, X/Y=e, L2/R2 mouse
   buttons, L1/R1 wheel, D-pad arrows, Start=esc) [Src: minecraft.gptk in repo].
5. **Memory:** `-Xmx` from `$DEVICE_RAM`: 2 GB→`1G`, ≥3 GB→`2G`, else `384M` — same
   block in all three scripts. **[Local] relevance:** TrimUI Smart Pro has 1 GB-class
   RAM (task brief: one OOM/swap-pressure reboot), so upstream default `384M` applies
   unless patched; our installed copies presumably differ — do not trust upstream Xmx.
6. **Launch:** `$ESUDO env WRAPPED_LIBRARY_PATH=$GAMEDIR/libs CRUSTY_SHOW_CURSOR=1
   $weston_dir/westonwrap.sh headless noop kiosk crusty_glx_gl4es … /tmp/javaruntime/bin/java …`
   then `westonwrap.sh cleanup`, unmount both squashfs, `pm_finish`.
7. **No real auth (legacy):** `--username PM --accessToken 0 --userType msa` —
   offline/test account. Works for single-player; online servers reject token `0`.
   (See AUTHENTICATION.md.)

Per-version differences:

| Script | Java runtime (upstream) | LWJGL | GL backend (westonwrap) | Main class |
|---|---|---|---|---|
| `1.7.10.start` | `zulu17.54.21-ca-jre17.0.13-linux` | 2.9.1 (`lwjgl-2.9.1.jar`), natives copied to `natives-linux-arm64` | `crusty_glx_gl4es` | vanilla `Main` |
| `1.12.2.start` | `zulu8.86.0.25-ca-jdk8.0.452-linux` | 2.9.1, natives-linux jar on cp | `crusty_glx_gl4es` | vanilla `Main` |
| `1.16.5-Fabric.start` | `zulu17.54.21-ca-jre17.0.13-linux` | **3.3.2 with `natives-linux-arm64` jars for glfw/opengl/stb/tinyfd/openal/jemalloc** | `crusty_glx_gl4es` ⚠ | Fabric KnotClient |

[Src: raw .start files, URLs as above; 1.16.5:
https://raw.githubusercontent.com/Dia2809/Minecraft-startfiles-PortMaster/main/1.16.5-Fabric.start]

⚠ **Discrepancies to flag:**
- Brief says legacy works via **Java 8** [Local]; upstream `1.7.10.start` now uses
  JRE 17, `1.12.2.start` uses JDK 8. Forge 1.7.10 normally needs Java 8 — upstream
  vanilla-on-17 may work where Forge-on-17 does not. **Trust [Local], not upstream.**
- Upstream `1.16.5-Fabric.start` passes `crusty_glx_gl4es` (GL 2.1 via GL4ES) to a
  LWJGL3/GL3.2-core game. README Notes section is **empty**, so no upstream claim it
  works on TrimUI. Treat as unproven template (see GRAPHICS.md §B).

### 1.4 Guarantees — none

No license, no CI, 9 commits, personal project, explicit “test on Rocknix/muOS/Knulli
+ Discord tester before PR” policy [Src: README]. PortsMaster org has no minecraft
port repo found via GitHub search `org:PortsMaster minecraft` = 0 results (2026-12-25).
⇒ **Copy patterns (preamble idea, gptk map, westonwrap invocation), do not depend on
upstream availability or correctness.**

## 2. Launcher landscape

| Project | What | License | Maintenance (fetched 2026-12-25) | ARM64-Linux suitable? |
|---|---|---|---|---|
| **minecraft-launcher-lib** (JakobDev) | Python lib: install versions, build launch command, Microsoft login (`get_secure_login_data` PKCE+state, `complete_login`, `complete_refresh`), Forge/Fabric/Quilt/NeoForge install, mrpack | BSD-2-Clause [Src: https://github.com/jakobdev/minecraft-launcher-lib] | Active; PyPI **v8.0, 2025-10-30**, Python ≥3.10 [Src: https://pypi.org/project/minecraft-launcher-lib/] | **Yes — best fit.** Pure Python, only dep `requests` [Src: README]. Runs on device Python; no browser needed if we do device-code (§AUTH). Its `command.get_minecraft_command` handles modern versions incl. argument substitution. Caveat: still assumes caller's client-id is approved. |
| **XMCL** (Voxelum/x-minecraft-launcher) | Electron launcher, disk-efficient instance model | MIT [Src: https://api.github.com/repos/Voxelum/x-minecraft-launcher] | Very active; v0.77.3 2026-12-20 [Src: GitHub releases API] | **Architecture reference only.** Electron+Node runtime far too heavy for 1 GB handheld; ships linux-arm64 asar but target is desktop. Do not embed. Useful: its auth design (MSAL, device-code option, `safeStorage`-encrypted tokens — see AUTHENTICATION.md) [Src: https://xmcl.app/en/guide/microsoft-login-issues, updated 2026-12-20] |
| **PrismLauncher** | Qt/C++ MultiMC fork, instance manager | GPL-3.0 [Src: https://raw.githubusercontent.com/PrismLauncher/PrismLauncher/develop/launcher/minecraft/auth/steps/MSADeviceCodeStep.cpp] | Very active; 12.0.0 2026-12-01, has Linux-aarch64 AppImage/portable [Src: GitHub releases API] | **No (as runtime).** Qt app + bundled JRE management is desktop-class; also **GPL-3.0 copyleft** — fine to study, do not vendor code into a differently-licensed TrimCraft. Device-code auth implementation is a clean reference (§AUTH). |
| **PojavLauncher** | Android/iOS MC:J launcher (Boardwalk-derived), ships LWJGL3-ARM64 natives, custom GLFW/EGL glue, MobileGlues integration | LGPL-3.0 [Src: https://api.github.com/repos/PojavLauncherTeam/PojavLauncher] | Repo now says *“Succeeded by AngelAuraMC/Amethyst-Android”*; last release `gladiolus` 2025-01-17 [Src: GitHub API] | **No (as runtime) — Bionic/JNI/Android window glue.** Transferable ideas only: LWJGL3 arm64 natives exist, shader-translation approach (§GRAPHICS). Its `libglfw`/EGL natives are built for Android's linker/ABI and an Android surface, not glibc+Weston. |
| **Official Minecraft Launcher** | Mojang's own | proprietary | — | No ARM64-Linux build; and would face identical GL/auth constraints. |

**Recommendation [our synthesis]:** TrimCraft's Python launcher should implement the
*minecraft-launcher-lib-shaped* API surface itself (or vendor that BSD-2 library —
check size/deps on device) rather than port XMCL/Prism. minecraft-launcher-lib also
already encodes the approval caveat: `complete_login()` raises `AzureAppNotPermitted`
for unapproved apps [Src: https://minecraft-launcher-lib.readthedocs.io/en/latest/tutorial/microsoft_login.html].

## 3. Other primary sources used

- Westonpack wiki (BinaryCounter): runtime modes, platform matrix incl. muOS ✅, changelog to 0.2.6.1 [Src: https://github.com/binarycounter/Westonpack/wiki].
- PortMaster runtimes page: `weston_pkg_0.2.squashfs` aarch64 = **52.8 MB**, release 2025-07-24 [Src: https://portmaster.games/installation/runtimes/].
- GameHypes/Steam post on first Unity PortMaster game (Core4ES, 2026-03-22) [Src: https://gamehypes.com/news/the-first-unity-game-to-ship-on-portmaster-ahoy].
- Mesa PowerVR/Zink docs [Src: https://docs.mesa3d.org/drivers/powervr.html, https://docs.mesa3d.org/drivers/zink.html].
- LWJGL builds list [Src: https://www.lwjgl.org/browse/release/3.3.1/bin/lwjgl-glfw, …/3.3.2/bin/lwjgl-opengl].
- wiki.vg Microsoft Authentication Scheme [Src: https://wiki.vg/Microsoft_Authentication_Scheme].
- muOS (MustardOS) docs/forum — see NATIVE_MUOS.md.
