# COMPATIBILITY — Minecraft Java versions × TrimUI Smart Pro (status skeleton)

Date: 2026-12-25. Legend: ✅ verified working · ⚠ reaches stage, crashes/issues · ❌ blocked/not attempted · — n/a.
Evidence column: **[Local]** on-device verified (task brief) · **[Src]** cited source · **[Speculation]**.

| Version | Java | GL backend path | Downloadable | Launches | Menu | World (single-player) | Playable | Evidence / notes |
|---|---|---|---|---|---|---|---|---|
| 1.7.10 (vanilla/Forge) | 8 | A: GL4ES via crusty_glx_gl4es | ✅ **[Local]** | ✅ | ✅ | ✅ | ✅ **[Local]** | Verified via PortMaster; upstream script: `1.7.10.start` [Src: https://raw.githubusercontent.com/Dia2809/Minecraft-startfiles-PortMaster/main/1.7.10.start]. Offline token `0` only. |
| 1.12.2 (Forge) | 8 | A: GL4ES | ✅ | ✅ | ✅ | ✅ | ✅ **[Local]** | Verified; device layout has `1.12.2-Forge.start` **[Local]** (upstream filename differs, see RESEARCH.md §1.2). |
| 1.16.5 (Fabric) | 17 | B: LWJGL3 3.3.2 arm64 natives + GL4ES (upstream template) | ✅ (jars exist [Src: lwjgl.org 3.3.2]) | ❓ | ❓ | ❓ | ❌ unproven | Upstream `1.16.5-Fabric.start` exists but Notes empty; GL4ES=GL2.1 vs LWJGL3 — needs device test. [Speculation] |
| 1.18.2 | 17 | C/D: GL3.2 core required | ❓ (launcher-lib can fetch [Src: pypi]) | ❌ not attempted | — | — | ❌ | No arm64-Linux GL3.2-core success documented; blocked on Core4ES/MobileGlues. |
| 1.20.1 | 17 | C/D: GL3.2 core | ❓ | ❌ not attempted | — | — | ❌ | Same blocker; Forge/Fabric loaders themselves are arch-neutral Java. |
| 1.21.x | 21 | C/D: GL3.2 (≤1.21.8) / GL3.3 (≥1.21.9) [Src: pcgamingwiki/java snapshot 25w37a] | ❓ | ❌ not attempted | — | — | ❌ | 1.21.9+ raises bar to GL3.3 — prefer ≤1.21.8 for any C/D attempt. |
| 26.4.1 | 25 | C: Core4ES (GL3.3→GLES3.2), SDL3/RenderPearl; Vulkan unavailable | ✅ **[Local]** | ✅ to loading screen | ❌ crashes during/after loading | ❌ | ❌ | **[Local]: launches to loading, crash under investigation** — shader-link flood hypothesis + test in GRAPHICS.md §1. One device OOM/swap reboot during bring-up **[Local]** — memory budget is a real constraint for every row above 1.12.2. |

## How to fill this table (device agent)

For each cell change: version jar hash/source, Java runtime squashfs+version, backend
invocation line (`westonwrap.sh …`), log excerpt path, `-Xmx`, outcome screenshot/log tail.
“Playable” = menu→world→60 s survival movement without crash, controller input via
gptokeyb (legacy) — not merely “window opens”.
RAM note: upstream scripts give `384M` on <3 GB devices [Src: Dia2809 scripts];
any ≥1.17 attempt must record actual `-Xmx` and swap behaviour separately.
