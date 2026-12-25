# TrimCraft

Native Minecraft Java launcher for the **TrimUI Smart Pro** (Allwinner
A133P, PowerVR GE8300, 1 GB RAM) running **muOS** — no PortMaster
dependency.

TrimCraft is a self-contained muOS application: a controller-first
SDL2 UI, a stdlib-only Python launcher core (official version
manifests, shared SHA-1 cache, ARM64 native selection, Java runtime
selection, Forge/Fabric/NeoForge metadata), a native bootstrap that
mounts the WestonPack runtime and bind-mounts a patched Core4ES
`libGL.so`, gptokeyb2 controller translation, swap/SSH-priority
tweaks for the 1 GB memory budget, and a Python replacement for
`westonwrap.sh` (`launcher/westonmini.py`, opt-in).

## Status (honest)

- **Minecraft 1.7.10 / 1.12.2 Forge**: proven playable via the legacy
  GL4ES stack (reference only; TrimCraft does not depend on it).
- **Minecraft 26.4.1** (Java 25, LWJGL 3.4.3, Core4ES GL 3.3-core →
  GLES 3.2 on the PowerVR hardware driver): reaches the **main menu**
  and created a world; world loading currently crashes in a font
  glyph texture upload (`GL error 1281` in Core4ES) — under
  investigation. See `docs/GRAPHICS_2641.md` and
  `docs/MEMORY_OPTIMIZATION.md`.
- **Launcher core + UI**: unit-tested on host (68 tests) and
  dry-run/UI verified on device. Microsoft device-code auth is
  implemented but **blocked on Mojang application approval** —
  offline profiles work meanwhile. See `docs/AUTHENTICATION.md`.

## Layout on device

```
<Roms>/Ports/TrimCraft.sh     muOS menu entry (shim)
TRIMCRAFT_HOME (/opt/trimcraft preferred, ext4)
  cache/          shared downloads (versions/libraries/assets)
  instances/      per-instance gameDirs + instance.json
  runtimes/       jre8/jre17/jre21/jre25 (aarch64)
  libs/           weston squashfs + patched libGL payloads
  controls/       mapping.json, minecraft.gptk
```

## Development

```sh
python3 -m unittest discover -s tests -t .   # host, no network
python3 -m launcher.main --arch arm64 resolve 26.4.1
python3 -m launcher.ui --headless-selftest
```

See `AGENTS.md` (agent/developer notes), `PROJECT_STATE.md`, and
`docs/` for research, graphics backends, memory profiling results,
and the compatibility matrix.

## Notes

- **No game files are included** — official Minecraft files are
  downloaded at runtime from Mojang's servers (`.gitignore` enforces
  this). You must own Minecraft Java Edition.
- No credentials, tokens, or personal paths are stored in this repo.
- Hardware rendering only: no llvmpipe/software GL for gameplay.
