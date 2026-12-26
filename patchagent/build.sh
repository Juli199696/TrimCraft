#!/bin/bash
# Host build. Only ASM is packaged. Minecraft supplies LWJGL at runtime.
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
repo=https://repo.maven.apache.org/maven2/org
curl -fsSL "$repo/ow2/asm/asm/9.8/asm-9.8.jar" -o "$work/asm.jar"
for module in lwjgl lwjgl-opengl; do
    curl -fsSL "$repo/lwjgl/$module/3.3.6/$module-3.3.6.jar" -o "$work/$module.jar"
done
javac --release 17 -cp "$work/*" -d "$work/classes" PatchAgent.java TrimCraftUpload.java
(cd "$work/classes" && jar xf "$work/asm.jar" org/objectweb/asm)
cp ASM-LICENSE.txt "$work/classes/"
jar --create --file core4es-upload.jar --manifest manifest.mf -C "$work/classes" .
