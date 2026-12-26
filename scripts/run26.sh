#!/bin/sh
# Compatibility entry used inside WestonPack for legacy and modern Minecraft.
exec "${TRIMCRAFT_PYTHON:-python3}" -m launcher.game_process "$@"
