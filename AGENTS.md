# TrimCraft — agent notes

TrimCraft is a **native muOS application** for the TrimUI Smart Pro
(ARM64, 1 GB RAM). It is self-contained: no PortMaster dependency
(no `control.txt` sourcing, no harbourmaster, no `PM_CAN_MOUNT` /
`get_controls`). PortMaster appears only as an *optional legacy fallback
search path* for an already-on-card `weston_pkg_0.2.squashfs`
(`/mnt/mmc/MUOS/PortMaster/libs/`); TrimCraft bundles its own copy first.

## Device layout (all configurable)

- Entry script `trimcraft.sh` lives in the muOS Apps path and execs
  `python3 -m launcher.run --instance <name>` (device Python `/opt/python`
  preferred). It detects `TRIMCRAFT_HOME` itself:
  `$TRIMCRAFT_HOME` > `/opt/trimcraft` (internal ext4, preferred for
  payload/cache) > `/mnt/mmc/TrimCraft` > script directory.
- Under `TRIMCRAFT_HOME`: `cache/` (shared downloads: `versions/`,
  `libraries/`, `assets/`), `instances/<name>/game` (isolated gameDirs),
  `runtimes/jre8|jre17|jre21|jre25`, `libs/` (bundled weston squashfs +
  patched libGL), `trimcraft.conf` (optional `KEY=VALUE`, see
  `launcher/bootstrap.py:ENV_KEYS`).
- Env overrides: `TRIMCRAFT_HOME`, `TRIMCRAFT_CACHE`,
  `TRIMCRAFT_RUNTIMES`, `TRIMCRAFT_WESTON_SQUASHFS`,
  `TRIMCRAFT_WESTON_MOUNT`, `TRIMCRAFT_GRAPHICS_BACKEND`,
  `TRIMCRAFT_LIBGL_DIR`, `TRIMCRAFT_SDL_VIDEODRIVER`,
  `TRIMCRAFT_XDG_RUNTIME_DIR`.

## Bootstrap (launcher/bootstrap.py)

Locates `weston_pkg_0.2.squashfs`, loop-mounts it, bind-mounts the
patched libGL for the backend (`crusty_glx_core4es` ⇒ 26.x / ≥1.13,
`crusty_glx_gl4es` ⇒ 1.12.2-era), sets SDL/weston env, launches the JVM
via `launcher/run.py`, and on exit/signal unmounts in reverse order and
kills the JVM process group. Planning is pure/testable on host;
execution takes an injectable runner.

## Core rules

- **Stdlib only** (`urllib`, no `requests`): must run on device Python
  and host. Python ≥3.10 assumed; avoid post-3.10 syntax/APIs.
- **Own thin layer, not minecraft-launcher-lib**: see PROJECT_STATE.md
  "Design decision". Do not vendor minecraft-launcher-lib.
- **Never commit/redistribute proprietary Minecraft jars** (see
  `.gitignore`). Tests use synthetic fixtures only — no network, no
  real game files. Metadata JSON from piston-meta in tests is allowed
  but we prefer synthetic.
- **No credentials handling in core.** Auth is a profile object;
  offline fallback (`command.offline_profile`, Mojang
  `OfflinePlayer:<name>` MD5 UUID) is the default. Real Microsoft/MSA
  login is a UI-layer blocker, not core.
- Existing device stacks are reference only, **never modify**:
  `/opt/minecraft26` (MC 26.4.1, Java 25) and the original PortMaster
  port (1.7.10/1.12.2 Forge, Java 8). This repo is host-side code.

## Modules (launcher/)

`models.py` manifest v2 + version JSON + `inheritsFrom` + rules ·
`downloader.py` shared cache, SHA1, `.part`+atomic rename, retries,
space check · `natives.py` linux/arm64 classifier selection, x86 strip,
ELF-arch verify at extract · `java_manager.py` `javaVersion` → `jre<N>`
dirs, Adoptium aarch64 URL builders (never downloads a JRE in tests) ·
`command.py` legacy+modern argv, TrimUI JVM profiles, offline auth,
graphics-backend env · `optimizer.py` maxfps/balanced/quality
`options.txt` profiles (simulationDistance ≥5 floor), 384M SerialGC ·
`instances.py` instance records + isolated gameDirs · `forge.py`
Forge maven/promotions resolution + installer URLs (installer
*execution* is PC-side generation) · `loaders.py` Fabric/NeoForge
metadata resolvers · `bootstrap.py` native muOS mounts/env/cleanup ·
`run.py` device entry · `main.py` CLI (`resolve`, `download`
(dry-run default), `plan-command`, `forge`, `fabric`, `neoforge`,
`bootstrap-plan`).

## Verify

```
python3 -m unittest discover -s tests -t .      # host, no network
python3 -m launcher.main --arch arm64 resolve 26.4.1
python3 -m launcher.main --arch arm64 resolve 1.12.2
python3 -m launcher.main --arch arm64 download 1.12.2 --dry-run
```
