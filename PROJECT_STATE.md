# TrimCraft — project state

Native Minecraft Java launcher core for TrimUI Smart Pro (ARM64, 1 GB
RAM, muOS). **Native muOS app — fully self-contained**
(see AGENTS.md). The SDL2 launcher and 26.4.1 multiplayer client have run on the device.
See README.md for current compatibility. The notes below record earlier work.

## Design decision: own thin layer, not minecraft-launcher-lib

Researched `minecraft-launcher-lib` 8.0 (PyPI, Python ≥3.10, BSD-2):
a solid library (install, command building, MS auth, Forge/Fabric/
NeoForge/Quilt support), but it depends on `requests` and assumes a
host-grade Python/desktop environment. TrimCraft needs, specifically:

- ARM64 native classifier override/stripping (LWJGL2 `natives-linux`
  is x86-only; modern standalone `natives-linux` must be ELF-verified),
- shared cache layout + `.part`/atomic/SHA1/space-check downloader,
- Java runtime selection by `javaVersion.component/majorVersion`
  (`jre8…jre25` device dirs, Temurin aarch64-glibc URLs),
- TrimUI JVM/optimizer profiles (384M SerialGC on 1 GB; options.txt
  with simulationDistance ≥5 floor for 1.18+/26.x),
- graphics-backend injection (crusty_glx_core4es bind-mounted patched
  libGL for 26.4.1; crusty_glx_gl4es for 1.12.2),
- native muOS bootstrap (own home detection, weston squashfs mount,
  SDL env, cleanup) with no external package-manager involvement,
- gameDir on internal storage, offline-username fallback.

None of that maps cleanly onto the library's MS-login/host assumptions,
and device Python shouldn't need pip/`requests`. **Decision: own
stdlib-only core** (`urllib` only), structured like the library's
concepts (manifest → resolve → download → command) so a future port to
wrapping it stays possible.

## Status

- [x] Core package `launcher/`: models, downloader, natives,
      java_manager, command, optimizer, instances, forge, loaders,
      bootstrap, run, main (CLI).
- [x] Tests: 61 unittest cases, synthetic fixtures only, no network,
      no proprietary files. Run: `python3 -m unittest discover -s tests -t .`
- [x] Live resolve verified against piston-meta (host):
      `1.12.2` → jre8, legacy args, 34/39 libs allowed on linux/arm64,
      LWJGL2/jinput/text2speech x86 natives correctly stripped;
      `26.4.1` → jre25 (`java-runtime-epsilon`), modern args,
      67/115 libs allowed, 11× `natives-linux` selected.
- [x] Live `forge 1.12.2` → recommended 14.23.5.2859 (promotions),
      `fabric 1.20.1`, `neoforge` metadata resolvers return URLs.
- [x] `bootstrap-plan` on host: no squashfs found → warning (expected;
      bundled copy is a device payload).

## Blockers / known gaps

- **Auth**: core only knows offline profiles (deterministic
  `OfflinePlayer:<name>` UUID, token `"offline"`). Real Microsoft/MSA
  login needs UI + network flow — out of scope here, tracked as auth
  blocker for the UI layer.
- **Graphics**: `crusty_glx_core4es` (26.4.1) / `crusty_glx_gl4es`
  (1.12.2) patched `libGL.so` files + `weston_pkg_0.2.squashfs` are
  device payloads under `$TRIMCRAFT_HOME/libs/`; bootstrap mounts and
  bind-mounts them, but correctness on real muOS weston is unverified
  on host. Bundling/downloading those payloads is a packaging step.
- **1.12.2 ARM64 natives**: Mojang's LWJGL2/jinput `natives-linux`
  jars are x86; core strips them. Running 1.12.2 on device needs
  port-side arm64 native jars registered via
  `natives.ARM64_NATIVE_OVERRIDES` (or supplied in the instance) —
  the existing working stack solved this outside core.
- **26.4.1 `natives-linux` ELF arch**: classifier is selected; the
  contained `.so` arch is verified at extract time (`elf_machine`).
  Assumes Mojang's linux build matches (existing `/opt/minecraft26`
  stack works per device notes) — confirm on device.
- **Forge/NeoForge installer execution**: heavy processor step, done
  PC-side ahead of time. Core resolves metadata/URLs and parses the
  generated version JSON; it does not run installers on device.
- **JRE provisioning**: URL builders only. Downloading/extracting
  Temurin aarch64 JREs into `runtimes/jre<N>` is a packaging/device
  step (existing stacks ship jre8/jre25 already).
- **Device Python version**: assumed ≥3.10 (muOS `/opt/python`);
  code avoids post-3.10-only APIs (no `tomllib` dependency — config is
  a tiny `KEY=VALUE` parser). Confirm on device.
- **UI**: none (by design). `trimcraft.sh` is the muOS entry script;
  it calls `launcher.run`, which mounts, launches the JVM, cleans up.
  *(Superseded: SDL2 UI + auth landed in the same commit — see
  `docs/UI.md` and `launcher/{ui,auth,controller,diagnostics}.py`.)*

## Post-core additions (same commit a4d54b7 unless noted)

- SDL2 handheld UI (8 screens, controller nav, device-code screen):
  `docs/UI.md`. Headless self-test passes on host.
- Microsoft auth module: legitimate device-code chain, client ID from
  config only; **Azure app approval still pending** (`docs/AUTHENTICATION.md`).
- Research: `docs/RESEARCH.md`, `GRAPHICS.md`, `NATIVE_MUOS.md`,
  `COMPATIBILITY.md` (uncommitted when written).
- **MC 26.4.1 graphics**: shader-cache fix verified (94 files, no
  recompiles); loading screen reached; current blocker is kernel OOM
  after font loading — `docs/GRAPHICS_2641.md`.

## Device reference stacks (never modify from here)

- `/opt/minecraft26` — MC 26.4.1, Java 25 (working).
- Original legacy port — 1.7.10/1.12.2 Forge, Java 8 (working).
  Legacy reference only; TrimCraft does not use it at runtime.
