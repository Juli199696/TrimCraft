# TrimCraft

Native Minecraft Java launcher for the **TrimUI Smart Pro** (Allwinner
A133P, PowerVR GE8300, 1 GB RAM) running **muOS** — fully self-contained.

TrimCraft is a self-contained muOS application: a controller-first
SDL2 UI, a stdlib-only Python launcher core (official version
manifests, shared SHA-1 cache, ARM64 native selection, Java runtime
selection, Forge/Fabric/NeoForge metadata), a native bootstrap that
mounts the WestonPack runtime and bind-mounts a patched Core4ES
`libGL.so`, gptokeyb2 controller translation, swap/SSH-priority
tweaks for the 1 GB memory budget, and a Python replacement for
`westonwrap.sh` (`launcher/westonmini.py`, opt-in).

## Compatibility

- **Minecraft 1.7.10 / 1.12.2 Forge**: proven playable via the legacy
  GL4ES stack (reference only; TrimCraft does not depend on it).
- **Minecraft 26.4.1** (Java 25, LWJGL 3.4.3, Core4ES GL 3.3-core →
  GLES 3.2 on the PowerVR hardware driver): tested on a local multiplayer server.
  Loading text, pause menu labels and chat rendered correctly on the device.
  Single-player still has a tighter memory budget. See
  `docs/GRAPHICS_2641.md` and
  `docs/MEMORY_OPTIMIZATION.md`.
- **Microsoft device-code sign-in** requires an approved application.
  Offline profiles support local play. See [authentication setup](docs/AUTHENTICATION.md).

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

## Install and play

1. Copy the launcher package (`launcher/`, `controls/`, and `scripts/`)
   into `/opt/trimcraft` or `/mnt/mmc/TrimCraft`. Copy the uppercase
   `TrimCraft.sh` into `ROMS/Ports/` as the muOS entry. The UI needs
   Python 3.10+ and either pygame or SDL2 with SDL2_ttf.
2. Provision the WestonPack squashfs and controller binaries under
   `libs/`. Open the **Java** tab and press **A** on a missing runtime to
   download it. Manually installed ARM64 Java lives under `runtimes/jre<N>`.
   Legacy Minecraft
   also needs the patched ARM64 LWJGL 2 natives under
   `cache/versions/1.7.10/natives-linux-arm64/` or the matching version's
   `natives-linux-arm64/` directory.
3. On a fresh install, TrimCraft creates vanilla 1.12.2 and 26.4.1
   instances. Open **Downloads**, choose a release with Up/Down, and
   press **A** to install it. Left/Right switches between releases,
   snapshots, classic builds, and existing instances. The official
   Java Edition list is cached after the first connection. A downloaded
   release gets an instance on Home. Older versions, snapshots, and
   imported loaders may require their own compatible Java and natives.
4. Press **A** again on a completed download to play that instance, or
   select it under **Home / Play**. Press **Y** in Downloads to verify and
   repair files for the selected version. A launch setup error appears
   on Home. Minecraft logs are under the instance's `game/logs/`.

Minecraft uses the PowerVR hardware through WestonPack's GL4ES backend
for legacy versions and Core4ES/OpenGL for modern versions. First-launch
handheld settings reduce render distance and frame rate on the 1 GB
device. Shader caches persist under each instance directory.

## In-game controls

In **Settings**, use D-pad left/right to adjust **Camera sensitivity**
(2–15, default 5) or **Dead zone** (5–40%, default 20%). X resets the
selected value. Changes save to `controls/minecraft.gptk` for the next
Play. Increase the dead zone if the player or camera moves at rest.
Keep your mapping file when updating the launcher to retain these values.

The left stick sends WASD with the muOS stick orientation. The right
stick moves the camera with a default 20% dead zone. The D-pad sends arrow keys.
Start opens the game menu. A jumps, B drops an item, X opens inventory
and Y opens chat. L1 and R1 change hotbar slots. L2 uses an item and
R2 attacks.

With a text field focused, hold Select and tap Y for text or X for
a server address. Use up and down to choose a character, right to
insert, left to delete, Start to finish and Select to cancel.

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

### Device graphics and loading

Copy the entire `patchagent/` and `scripts/` directories with the launcher.
Keep `scripts/legacy/xrandr` executable. The Java 25 Core4ES launch for 26.4.1
loads `patchagent/core4es-upload.jar` automatically. Run `patchagent/build.sh`
with JDK 17+ and curl on a host to rebuild it. Set `TRIMCRAFT_NO_AGENT=1`
to disable the upload workaround.
The agent explicitly binds the destination texture for both direct and
buffer uploads while preserving Minecraft's OpenGL error checks.
The fast profile uses the default bitmap font. The TrimUI JVM profile
uses C1 compilation on 26.4.1 with Java 25 to shorten startup, which may
trade some sustained performance for faster loading.

For Linux ARM64 LWJGL replacements, mirror each original Maven path under
`cache/arm64-natives/`, including the original filename. Use the same
LWJGL artifact and version as the target game. The launcher checks the
native ELF architecture and keeps these files separate from Mojang downloads.
Game files and device-specific native packages are provisioned locally.

The animated bar indicates activity during JVM startup. It follows the new
instance log and closes at resource loading or after three minutes.
Set `TRIMCRAFT_SPLASH=0` to disable both launch screens.
