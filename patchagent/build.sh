#!/bin/bash
# Build the TrimCraft diagnostic/fix javaagent (agent.jar).
# Requires a JDK 25 javac (Temurin/Adoptium) and ASM 9.8 (auto-downloaded).
set -euo pipefail
cd "$(dirname "$0")"
JAVAC="${JAVAC:-javac}"
JAR="${JAR:-jar}"
if [ ! -f asm.jar ]; then
  curl -sL -o asm.jar https://repo1.maven.org/maven2/org/ow2/asm/asm/9.8/asm-9.8.jar
fi
rm -rf classes && mkdir classes
"$JAVAC" -cp asm.jar -d classes PatchAgent.java PatchLog.java
(cd classes && "$JAR" xf ../asm.jar)
rm -f agent.jar
"$JAR" --create --file agent.jar --manifest manifest.mf -C classes .
echo "built agent.jar (deploy to \$TRIMCRAFT_HOME/patch/agent.jar)"
