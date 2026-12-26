# Memory optimization — MC 26.4.1 on TrimUI Smart Pro

## Launcher defaults

On the first launch of a 26.4.1 instance, the `balanced`, `maxfps` and
`trimui` profiles initialize four chunks of render distance, five chunks
of simulation distance, 30 FPS, zero mipmaps and 50% entity distance.
The first-launch configuration selects OpenGL for Core4ES. TrimCraft
uses the local client JAR's data version for the settings file when
available. Existing instances keep their current `options.txt` settings.
[Java Edition options](https://minecraft.wiki/w/Options.txt_%28Java_Edition%29)
· [Client JAR version metadata](https://minecraft.wiki/w/Version.json)

The `balanced` and `maxfps` JVM profiles start with a 128 MiB heap and
grow up to 384 MiB. The Java 25 `trimui` profile retains the measured
256–448 MiB heap and the 256 MiB metaspace cap. Earlier Java runtimes
use the 128–384 MiB profile when `trimui` is selected, since the compact
object-header flag requires Java 25 in this configuration. The recorded
benchmark below predates these launcher defaults.
[JDK 25 release notes](https://www.oracle.com/java/technologies/javase/25all-relnotes.html)

## Step 2 — actual memory availability (device-probed 2026-12-26)

- `MemTotal` 997,816 kB (≈974 MiB usable, not 1 GiB).
- CMA pool only 64 MiB total; during atlas/menu rendering `CmaFree` fell
  60,312 → 8,176 kB (PowerVR contiguous allocations).
- Kernel 4.9.191 `sun50iw10`, **no zram**: no `/dev/zram*`, no zram in
  `/proc/modules`, `CONFIG_ZSMALLOC is not set` (also no zswap path).
  Codec choice is therefore moot — zram is unavailable on this kernel;
  do not spend more time on it. (Step 4 closed: unsupported.)
- No PSI (`/proc/pressure/memory` absent, kernel too old).
- Swap: `/opt/muswap` 512 MiB file on internal ext4 (mmcblk0p5, **not**
  the SD card). It was off during the fatal OOM runs; re-enabled for
  tests with swappiness 60. Earlier `-110` mmc errors occurred during a
  dual-instance thrash with swap on — single-instance discipline matters
  more than swap itself.
- tmpfs: `/tmp` 487 MiB cap, ~39 MiB used; `/dev/shm` empty.
- Idle residents worth ~110 MB that a menu launch suspends but SSH
  tests keep: `muxfrontend` ~36 MB, screensaver `ffplay` ~47 MB,
  `ascii_screensaver.py` ~25 MB.
- Slab ≈72–88 MB grows under load (page tables, kernel objects).

Budget after reservations: ≈974 − kernel/slab/CMA-GPU/misc ≈ 750–800 MB
anon available before swap. Java peak anon alone was 575–613 MB in the
fatal runs — hence kernel OOM.

## Step 3 — profiling (persistent sampler, survives OOM)

Sampler (`/tmp/sample_mem.sh` on device → `/opt/minecraft26/memprofile.log`)
polls every 5 s: java VmSize/VmRSS/Threads, `smaps_rollup` Rss, system
`MemAvailable/AnonPages/SwapFree`. Run recorded below (test2):

- java pid 12611, VmSize ≈3.37 GB (mmap reservations), 22–26 threads.
- Peak VmRSS 602,728 kB at 03:59:31 (atlas creation / menu entry);
  settled ≈549–563 MB in menu.
- System `AnonPages` peak ≈590 MB; `MemAvailable` fell to ≈85 MB.
- Swap used climbed to ≈216 MB and still rising slowly in menu —
  menu steady-state is **over-committed without swap**; swap is what
  makes menu survivable, not comfortable.
- GPU utilisation during atlas/menu: total 29%, 3D 7% (hardware path
  active; PowerVR server errors 0).

NMT (`-XX:NativeMemoryTracking=summary` + `jcmd VM.native_memory`)
not yet enabled — queued for the next controlled run (Step 5/9).
NMT overhead itself must be noted when comparing peaks.

## Step 9 — benchmark run record

**Run test2** (2026-12-26 03:57– , device `/tmp/test2.start`):
`-Xms256M -Xmx448M -XX:+UseSerialGC -XX:+UseCompactObjectHeaders
-XX:MaxMetaspaceSize=128M -XX:ReservedCodeCacheSize=64M
-XX:+DisableExplicitGC -Xss512k`, Temurin 25. Frontend trio killed
(menu-launch conditions), swap on (swappiness 60), options:
renderDistance 4, simulationDistance 5, mipmapLevels 0,
biomeBlendRadius 0, entityDistanceScaling 0.5, clouds off, particles
minimal, maxFps 30, glDebugVerbosity 0, fullscreen false.

| Metric | Value |
|---|---|
| Last stage reached | All texture atlases created (03:59:01) → title/menu rendering |
| Exit | alive in menu >1 min at first check; user saw loading screen → menu |
| Peak java RSS | 602,728 kB |
| Menu java RSS | ≈549–578 MB, 22–23 threads |
| Swap used | 168 → 216 MB (rising) |
| MemAvailable min | ≈85 MB |
| GPU | 29% total / 7% 3D, 0 server errors |
| Kernel OOM | none this run (swap + frontend-kill changes vs fatal runs) |

Previous fatal runs: 384M/128M and 288M/144M heap configs, swap **off**,
frontend resident, options drifted (renderDistance 8, mipmaps 2) —
kernel-OOM-killed after font loading, anon 575–613 MB.

## Interpretation / next experiments (one variable at a time)

1. Native split unknown until NMT run: heap is ≤448 MB committed, so
   ≥150 MB of the ~600 MB RSS is native (metaspace, thread stacks,
   direct buffers, Core4ES/PVR allocations, LWJGL mallocs).
2. Font loading itself completed; death in fatal runs was at/after
   atlas stitching + menu creation — the spike is the **combined**
   working set (fonts + atlases + sounds), not one stage (Step 6).
3. Candidates, individually: `-Xms64M` (less heap touched early),
   `-XX:ActiveProcessorCount=2` (fewer GC/compiler/worker threads —
   also cuts font/atlas worker concurrency), code cache 48M.
   Validate flags with `java -XX:+PrintFlagsFinal` on device JRE.
4. Milestone 2 = menu ≥5 min stable; milestone 3 = world load.
   If world OOMs, PC dedicated server removes integrated-server RAM.
5. Mods (Step 7): 26.4.1 is vanilla (no Forge build exists for it in
   this stack; RenderPearl is the new Mojang renderer). FerriteCore/
   ModernFix target Forge/Fabric loaders — not applicable until/unless
   a loader port exists. Do not chase mods for 26.4.1 now.
