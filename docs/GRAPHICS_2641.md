# Minecraft 26.4.1 on Core4ES — graphics status

## Device result with explicit texture binding

On the Smart Pro, the Java 25 agent rebinds the destination 2D texture
after RenderPearl's cached bind in both upload methods. GL checks remain
enabled. A local multiplayer test reached 45 advancements without error
1281. F2 captures showed readable terrain loading text, pause menu labels
and chat. This test used the default bitmap font and the PowerVR Core4ES
backend at two chunks. It did not exercise the integrated server.

The interval from the Datafixer log to server connection was 82 seconds
with C1 and 108 seconds in an earlier default run. These are individual
observations with different cache conditions, not full launch benchmarks.

## Earlier investigation

Device: TrimUI Smart Pro (A133P, PowerVR GE8300 r20p0, muOS 2508.4).
Stack: Temurin JRE 25 (`/opt/minecraft26/jre25`), LWJGL 3.4.3, SDL3,
RenderPearl OpenGL backend via Core4ES (`crusty_glx_core4es`, GL 3.3-core
→ GLES 3.2, vendor PowerVR EGL). Hardware GPU only — no llvmpipe.
Runtime lives on internal ext4 (`/opt/minecraft26`), not exFAT (FUSE
deadlock). Patched `libGL.so` bind-mounted over the WestonPack squashfs
copy: `GL_VERSION` "3.3", `glGetIntegerv(0x821B/0x821C)` → 3/3 (code cave
0x10f800), `glDrawBuffer` → `glDrawBuffers` forwarding (cave 0x10f900).

## Verified: shader cache fix (closed)

Core4ES caches converted shaders under `./shadercache/` relative to the
process cwd. Earlier test runs deleted that directory between runs
(`rm -rf /opt/minecraft26/shadercache` in kill/cleanup scripts) and/or
ran with a different cwd, so every run reconverted all shaders — and
each recompilation re-emitted GL link errors
(`glGetUniformLocation: program failed to link`, ×1098 in one log),
which looked like a permanent shader bug.

Fix: keep cwd stable at `/opt/minecraft26` and stop deleting
`shadercache/`. Verified by the device agent:

- 94 cached shader files present (524 KB).
- No shader recompilations on subsequent runs.
- Remaining compile failures are only Crusty's internal cursor shaders
  (`gl_FragColor`/`texture2D` old-style GLSL) — non-fatal, unrelated.

**Do not repeat shader-cache debugging unless new evidence shows a
regression** (e.g. cache file count drops or conversion logs reappear).

## Progress to loading screen

26.4.1 (Java 25, `-Xmx640M` originally) reaches: SDL3 window → OpenGL
3.3-core context (`Using graphics backend OpenGL, using drivers: 3.3`,
device "Core4ES Shim library (BinaryCounter)") → ResourceManager reload
→ font loading (unifont). User visually confirmed the loading screen.
Vulkan backend fails as expected (no usable ICD) and falls back to GL.

## Current blocker: kernel OOM after font loading

Both memory configurations were killed by the Linux kernel OOM killer
after font loading, before/at main-menu creation:

| Heap config | Other JVM | Kernel result |
|---|---|---|
| `-Xms128M -Xmx384M` | Metaspace 128M, code cache 64M | OOM-killed |
| `-Xms144M -Xmx288M` | Metaspace 144M, code cache 32M | OOM-killed |

Anonymous RSS at death ≈ 575–613 MB; GPU utilisation ≈ 0–14 %
(nothing renders yet — failure is CPU/native allocation, not GPU load).
`dmesg` shows the OOM triggered from a fork in `hotkey.sh` with
`active_anon` ≈ 752 MB of 997 MB total.

Contributing factors found by inspection (2026-12-26):

- SSH test runs leave the muOS frontend resident: `muxfrontend`
  (~36 MB RSS), screensaver `ffplay` video loop (~47 MB) and
  `ascii_screensaver.py` (~25 MB). A real menu launch suspends these;
  SSH tests did not. ≈110 MB thereby unavailable in tests only.
- Swap (`/opt/muswap`, 512 MB file on internal ext4) was **off** during
  the OOM runs (disabled after earlier `-110` mmc read errors during a
  dual-instance thrash). `vm.swappiness` = 8.
- No zram device/module found on this kernel (4.9.191, `sun50iw10`).
- `options.txt` had drifted between runs (renderDistance 8,
  mipmapLevels 2, fullscreen reset true after unexpected shutdowns);
  `simulationDistance:4` was invalid (range 5–17) and is now 5.

## In flight / next

- Test run with frontend trio killed (menu-launch conditions), swap
  re-enabled (swappiness 60), `-Xms256M -Xmx448M`, tuned options
  (renderDistance 4, simulationDistance 5, mipmaps 0, clouds off,
  biomeBlend 0, entityDistanceScaling 0.5, maxFps 30).
  **Result: reached title/menu rendering** (all atlases created
  03:59:01, GPU 29%/3D 7%, user-visible loading screen → menu).
  Peak RSS 602 MB, swap used ≈216 MB and rising, MemAvailable ≈85 MB.
  See `MEMORY_OPTIMIZATION.md`.
  **Controller input was missing** because gptokeyb was skipped in SSH
  test scripts; started mid-run with
  `LD_PRELOAD=libinterpose.aarch64.so gptokeyb2 java -c minecraft.gptk`
  (same mapping/binary as working 1.12.2 port).
- Next: profile with `-XX:NativeMemoryTracking=summary` + `jcmd`
  during startup/font-loading to split heap vs metaspace vs thread
  stacks vs direct/native. NMT adds overhead — account for it.
- If menu is reached but a world still OOMs: dedicated server on PC
  (native client rendering, PC does world/server) removes the
  integrated-server memory from the handheld.
- Fallback backend if Core4ES blocks rendering: MobileGlues (Linux
  glibc build exists; needs PowerVR spike). See `GRAPHICS.md`.
