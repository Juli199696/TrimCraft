#!/bin/sh
# TrimCraft -- native muOS entry script (copy/symlink into the muOS Apps
# path). Self-contained: no control.txt sourcing, no external package manager,
# no PM_CAN_MOUNT/get_controls. Self-contained: detects its home itself.
#
# Layout picked up automatically:
#   TRIMCRAFT_HOME (env) > /opt/trimcraft (internal ext4) > /mnt/mmc/TrimCraft
# Instance name may be passed as $1 (default: mc112).

set -eu

if [ -z "${TRIMCRAFT_HOME:-}" ]; then
    if [ -d /opt/trimcraft ]; then
        TRIMCRAFT_HOME=/opt/trimcraft
    elif [ -d /mnt/mmc/TrimCraft ]; then
        TRIMCRAFT_HOME=/mnt/mmc/TrimCraft
    else
        TRIMCRAFT_HOME="$(dirname "$0")"
    fi
fi
INSTANCE="${1:-mc112}"
cd "$TRIMCRAFT_HOME"
TRIMCRAFT_HOME="$(pwd -P)"
export TRIMCRAFT_HOME
# Prefer the device Python (/opt/python on muOS); fall back to PATH.
PYTHON="${TRIMCRAFT_PYTHON:-/opt/python/bin/python3}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"
exec "$PYTHON" -m launcher.run --instance "$INSTANCE"
