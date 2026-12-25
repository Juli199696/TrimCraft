# GRAPHICS — backends for Minecraft Java on TrimUI Smart Pro (A133P / PowerVR GE8300 / kernel 4.9 / muOS)

Date: 2026-12-25. Tags: **[Src]** URL · **[Local]** on-device verified (task brief) · **[Speculation]**.

Host reality (recap): GE8300 exposes **OpenGL ES 3.2** via the proprietary PowerVR
userspace (`OpenGL ES 3.2 build 1.19@6345021, renderer: PowerVR Rogue GE8300`
[Src: https://gibberlings3.net/forums/topic/40624-gemrb-on-trimui-smart-pro/]), no usable
desktop GL, no Vulkan ICD with xcb/xlib surface extensions **[Local]**.

## Backend matrix — verdicts

| # | Backend | What it gives MC | Verdict for TrimUI |
|---|---|---|---|
| A | **Legacy GL4ES** (`crusty_glx_gl4es`, Westonpack) | GL 2.1 via GL4ES→GLES2 | ✅ **Proven** for 1.7.10/1.12.2 **[Local]**. Ceiling: GL2.1 — cannot serve 1.13+ core-profile games. |
| B | **Transitional LWJGL3** (1.13–1.16.5 era, GL 3.2 core) via GL4ES or crusty_x11egl | GL3.2 core needed from 1.17; 1.13–1.16.5 use GL2.1-ish fixed-ish pipeline on LWJGL3/GLFW | ⚠ **Plausible, unproven on device.** LWJGL3 arm64 natives exist upstream (below); upstream PortMaster 1.16.5-Fabric script targets GL4ES, implying author believed it works [Src: Dia2809 repo]. GL4ES reports GL2.1, so any GL3.2-core call in 1.16.5 must be unused/stubbed. Test on device before promising. |
| C | **Core4ES** (BinaryCounter, in Westonpack squashfs) | Desktop GL 3.3 core → GLES 3.2 via glslang+SPIRV-Cross shader rewrite | ⚠ **Only path that reached MC 26.4.1's GL backend [Local], but closed-source, buggy (below).** Keep as experimental track, not a guaranteed foundation. |
| D | **MobileGlues** (MobileGL-Dev) | Desktop GL → host GLES 3.x (best 3.2), shader GLSL→ESSL via glslang+SPIRV-Cross, DSA/multidraw wrappers | 🔍 **Most promising alternative to C; glibc/Linux build is real but untested on PowerVR.** See §2. |
| E | **Mesa Zink / VirGL / llvmpipe** | Zink: GL-on-Vulkan; VirGL: virtual GL2.1; llvmpipe: software GL4.5 | ❌ **No usable path on stock muOS.** GE8300 is in Mesa's *unsupported* list (below). llvmpipe/VirGL via Westonpack Mesapack = software, “very slow” per Westonpack wiki [Src: Westonpack wiki] — at best a debugging reference, not playable. $(E)$ |
| F | **ANGLE** | GLES 2/3.0/3.1 → Vulkan / desktop GL / D3D backends | ❌ **Wrong direction + missing host.** ANGLE translates *ES→other*; MC needs *desktop GL→ES*. Its Vulkan backend needs a Vulkan ICD (absent **[Local]**); its GL backend needs desktop GL (absent). ANGLE-as-ES-host under MobileGlues/Core4ES is a pointless extra layer. [Src: https://github.com/google/angle — “translation from OpenGL ES 2.0, 3.0 and 3.1 to Vulkan, desktop OpenGL, OpenGL ES, D3D…”] |

## 1. Core4ES — availability and version facts

- **No public source found.** GitHub code/repo search for `Core4ES`/`core4es` =
  0 results (2026-12-25) [Src: https://github.com/search?q=Core4ES]. BinaryCounter's
  36 public repos contain **no Core4ES repo** [Src: https://api.github.com/users/binarycounter/repos].
- **Westonpack repo is a stub:** `main` contains only `LICENSE` (MIT) + `README.md`
  containing just `# Westonpack`, single initial commit 2025-03-07
  [Src: https://api.github.com/repos/binarycounter/Westonpack/git/trees/main?recursive=1].
  All documentation lives in the **GitHub Wiki** (changelog to 0.2.6.1, modes, per-OS matrix)
  [Src: https://github.com/binarycounter/Westonpack/wiki]. Wiki 0.2.6.1 mentions TrimUI
  fixes (SDL2/libEGL link, crusty EGL recursion) — no mention of Core4ES shader fixes.
- **Adjacent public pieces (not Core4ES itself):**
  - `binarycounter/to_essl` — standalone lib/CLI: desktop GLSL → SPIR-V (glslang) →
    ESSL (SPIRV-Cross), “refactored from an LD_PRELOAD `glShaderSource` hook” — i.e.
    plausibly Core4ES's shader-conversion core, extracted Dec 2025
    [Src: https://github.com/binarycounter/to_essl, pushed 2025-12-21]. MIT.
  - `binarycounter/gles_conform` — LD_PRELOAD GLES3.2 conformance checker (useful
    diagnostic, §4) [Src: https://github.com/binarycounter/gles_conform, pushed 2026-02-20].
  - `binarycounter/DuctTape` — misc porting LD_PRELOAD hacks (MIT) [Src: https://github.com/binarycounter/DuctTape].
  - `binarycounter/Bogodroid` — running Android NDK apps on ARM Linux; **not** a GL
    translator for our purpose; Unity loader “Not Booting” [Src: https://github.com/binarycounter/Bogodroid]. GPL-3.0.
- **Third-party confirmation it is experimental/undocumented:** Mar 2026 GameHypes/
  Steam post describes Core4ES as BinaryCounter's in-development GL-core→GLES layer,
  after “night of debugging, compiling and testing” got Unity6 URP hardware-rendered;
  the shipped product then moved to a newer native framework [Src:
  https://gamehypes.com/news/the-first-unity-game-to-ship-on-portmaster-ahoy (2026-03-22)].
- **Shipped version [Local]:** `weston_pkg_0.2.squashfs` (Apr 2025 build) contains
  libGL reporting `0.4 built 2025-04-10`. Official runtime download is still
  `weston_pkg_0.2` 52.8 MB, release dated 2025-07-24 [Src: https://portmaster.games/installation/runtimes/]
  — **no newer Westonpack runtime with announced shader-link fixes was found** as of
  2026-12-25; repo pushed_at 2025-11-17 but tree unchanged (wiki-only edits).
  [Speculation: a Discord-only newer squashfs may exist — ask BinaryCounter on
   PortMaster Discord; do not assume.]
- **License of the shipped squashfs:** Westonpack repo MIT [Src: GitHub API], but
  Core4ES binary's license is unstated in any public source found. Bundling a *copy*
  of `weston_pkg_0.2.squashfs` is therefore legally murkier than borrowing the
  PortMaster-installed copy on-device (see NATIVE_MUOS.md §4).

### Known Core4ES limits [Local — from 26.4.1 bring-up]

1. Shader conversion failures on cursor shaders (`gl_FragColor`/`texture2D` legacy
   GLSL not rewritten correctly in some paths).
2. `glPolygonMode` is a stub.
3. Presence of `STUB`-logged functions (categories not enumerable — closed source;
   log-scrape on device is the only way to list them).
4. **Link-failure flood hypothesis [Speculation]:** RenderPearl compiles many shader
   variants; if conversion produces GLSL ES that *compiles* per-stage but fails
   *linking* on PowerVR (e.g. mismatched varyings, precision, DSA sampler objects,
   `layout(binding)` remnants), MC logs thousands of link errors and aborts/spins.
   **Test that would prove/disprove it** (device agent):
   - Count distinct failure classes in the 26.4.1 log: `glCompileShader` errors vs
     `glLinkProgram` errors vs `STUB` calls — if link ≫ compile, hypothesis holds.
   - Extract one failing MC shader pair, run through `to_essl` (host build) →
     compile+link against PowerVR GLES3.2 in a minimal EGL pbuffer harness
     (or via `gles_conform`) → isolate the exact GLSL construct that breaks.
   - A/B: does disabling RenderPearl's DSA/sampler-object path (if a flag exists)
     reduce link failures? [Speculation: flag may not exist.]

## 2. MobileGlues — Linux/glibc reality check

- “(on) Mobile, GL uses ES … running on top of host OpenGL ES 3.x (best on 3.2, minimum 3.0),
  with running Minecraft: Java Edition in mind” [Src: https://raw.githubusercontent.com/MobileGL-Dev/MobileGlues/main/README.md].
  LGPL-2.1-only [Src: repo LICENSE/API]. Very active: 635 commits; release repo
  MobileGlues **V2.0.1.1, 2026-12-05** (APK assets) [Src: https://api.github.com/repos/MobileGL-Dev/MobileGlues-release/releases].
  278 stars / 96 forks [Src: GitHub API].
- **Build system is CMake (C++20)**, bundling glslang + SPIRV-Cross as submodules —
  not Gradle-only; Gradle file is just the Android library wrapper
  [Src: https://raw.githubusercontent.com/MobileGL-Dev/MobileGlues/main/MobileGlues-cpp/CMakeLists.txt].
- **Linux branch exists in CMake:** `if(MACOS) … elseif(ANDROID) link android/log …
  else() # Linux — EGL/GLES are loaded dynamically via dlopen; link ${CMAKE_DL_LIBS}`
  [Src: CMakeLists.txt above]. GLES loader `dlopen`s `libGLESv2`/`libEGL` (also tries
  `/usr/lib/`, ANGLE override via `MG_ANGLE_DIR`) [Src: …/MobileGlues-cpp/gles/loader.cpp].
  It also ships `glx/lookup.cpp` and its own EGL wrapper (`egl/egl.cpp`) [Src: repo tree].
- **Caveats for GE8300/glibc:**
  - Loader search prefixes (`/opt/vc/lib/`, `/usr/local/lib/`, `/usr/lib/`) may miss
    muOS's PowerVR library location/name — needs on-device path fix (env override or patch).
  - No published Linux/glibc release binary; CI in-repo builds **iOS only**
    [Src: …/.github/workflows/build.yml]. Linux = build it yourself, expect source tweaks
    (e.g. `android/log.h` guards, `/sdcard/MG/latest.log` paths in docs).
  - Context creation for LWJGL3/SDL3: MC26 uses **SDL3 + GLX-less** windowing **[Local]**;
    MobileGlues provides GL/EGL entry points — whether SDL3 picks it up via
    `eglGetProcAddress`/GLX fallback on Weston is **untested [Speculation]**. Needs a
    small host-side test (SDL3 window + GL3.3 version string) before any MC attempt.
- **Verdict:** the only credible open-source Core4ES alternative. Worth one focused
  spike (host aarch64-glibc build → on-device smoke test), **not** a promised deliverable.

## 3. Mesa / Zink / VirGL / ANGLE — why “no” on stock muOS

- Mesa PowerVR driver is **Vulkan-only**, ES via Zink [Src: https://docs.mesa3d.org/drivers/powervr.html].
  **GE8300 BVNCs (22.67.54.30 / 22.68.54.30 / 22.102.54.38) are listed under
  “unsupported and not under active development”** [Src: same]. Zink itself needs a
  conformant Vulkan 1.x ICD with many extensions even for GL3.2/3.3
  [Src: https://docs.mesa3d.org/drivers/zink.html]. Stock muOS kernel 4.9 + proprietary
  GE8300 stack provides neither the in-tree `powervr` DRM driver nor firmware path Mesa needs.
- Community mainline bring-up reports claim a *patched* Mesa Vulkan + Zink GL3.2 on
  GE8300 under a **modern kernel/mainline U-Boot** [Src: https://github.com/leow149/trimui-a133-mainline-port]
  — **[Speculation for us]: replacing muOS kernel is out of scope**; note only as
  long-term context, not a plan.
- VirGL (Westonpack Mesapack `virpipe`) = virtualized GL2.1 over llvmpipe host —
  software; Westonpack wiki: “Generally more stable than GL4ES, but slower” and
  zink mode “If Vulkan support is not present, lavapipe will be used… avoid”
  [Src: https://github.com/binarycounter/Westonpack/wiki]. Useful only as a
  correctness oracle on desktop, not on device.
- ANGLE: see matrix row F.

## 4. LWJGL3 ARM64 + what each MC era needs

- **Upstream LWJGL:** platforms list includes “Linux arm64 (ARMv8/AArch64)” and
  arm32 [Src: https://github.com/LWJGL/lwjgl3]. Official build server hosts
  `lwjgl-glfw-natives-linux-arm64.jar` from **3.3.1** onward and `lwjgl-opengl-natives-linux-arm64`
  in 3.3.2 artifacts [Src: https://www.lwjgl.org/browse/release/3.3.1/bin/lwjgl-glfw,
  https://www.lwjgl.org/browse/release/3.3.2/bin/lwjgl-opengl]. Earlier (≤3.2.2, used by
  1.13–1.16) lacked arm64 natives upstream; community `piston-meta-arm64` provides
  backported 3.1.6/3.2.1/3.2.2 + spoofed 3.1.2 for 1.13 pre-releases
  [Src: https://github.com/theofficialgman/piston-meta-arm64]. The PortMaster
  1.16.5-Fabric script simply puts `*-natives-linux-arm64.jar` (3.3.2) on the classpath
  [Src: Dia2809 raw script] — proof the jars exist, not that the game runs on GE8300.
- **GL requirements by era** [Src: PCGamingWiki MC:Java — “2.1 up to 1.16.5; 3.2 from 1.17 to
  1.21.8; 3.3 since 1.21.9; Vulkan 1.2 since 26.2”: https://pcgamingwiki.com/wiki/Minecraft:_Java_Edition;
  Mojang snapshot 21w10a “OpenGL Core 3.2”: https://feedback.minecraft.net/hc/en-us/articles/360057761252;
  snapshot 25w37a “OpenGL 3.3 now required”: https://feedback.minecraft.net/hc/en-us/articles/39477612197005]:

| Era | Java | Window/lib | GL needed | Notes for us |
|---|---|---|---|---|
| ≤1.12.2 | 8 | LWJGL2 + AWT-ish | 2.1 | GL4ES path proven **[Local]** |
| 1.13–1.16.5 | 8 | LWJGL3 + GLFW | 2.1 (nominally; pipeline modernized) | Backend B — try before declaring 1.17+ impossible |
| 1.17–1.21.8 | 16/17/21 | LWJGL3 + GLFW | **3.2 core** | Needs C or D |
| 1.21.9–26.x | 21/25 | 26.x: **SDL3, RenderPearl** **[Local]** | **3.3 core** + DSA, sampler objects, persistent buffers **[Local]** | Needs C or D; Vulkan preferred by 26.x but unavailable **[Local]** |

- **PojavLauncher transfer:** its reusable assets are (a) LWJGL3 arm64 native builds,
  (b) the *idea* of custom GLFW→EGL glue + GL translation (MobileGlues/HolyGL lineage).
  Its Android-specific parts (Bionic linker, `libandroid`, JNI surface plumbing, APK
  packaging) do **not** transfer to glibc/Weston [Src: repo description “for Android and
  iOS based on Boardwalk” https://api.github.com/repos/PojavLauncherTeam/PojavLauncher].
