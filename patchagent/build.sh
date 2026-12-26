#!/bin/bash
# Host build. Only ASM is packaged. Minecraft supplies LWJGL at runtime.
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
repo=https://repo.maven.apache.org/maven2/org
curl -fsSL "$repo/ow2/asm/asm/9.8/asm-9.8.jar" -o "$work/asm.jar"
javac --release 17 -cp "$work/asm.jar" -d "$work/classes" PatchAgent.java
(cd "$work/classes" && jar xf "$work/asm.jar" org/objectweb/asm)
cp ASM-LICENSE.txt "$work/classes/"
jar --create --file core4es-upload.jar --manifest manifest.mf -C "$work/classes" .
