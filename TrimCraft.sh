#!/bin/bash
# TrimCraft -- native muOS app entry point (self-contained).
#
# Install layout (see docs/UI.md):
#   copy trimcraft/        -> /mnt/mmc/TrimCraft/          (TRIMCRAFT_HOME)
#   copy or link this file -> /mnt/mmc/ROMS/Ports/TrimCraft.sh
# muOS runs this shell while the UI and game own the display.
# The same shell resumes the frontend when the UI finally exits.
set -u

# --- resolve this script's real location (follows symlinks) -----------------
SOURCE="${BASH_SOURCE[0]:-$0}"
while [ -L "$SOURCE" ]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  TARGET="$(readlink "$SOURCE")"
  case "$TARGET" in
    /*) SOURCE="$TARGET" ;;
    *)  SOURCE="$DIR/$TARGET" ;;
  esac
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"

# --- find TrimCraft home -----------------------------------------------------
# Normal case: this script sits in ROMS/Ports and TrimCraft/ is a sibling
# tree on the same card. Also accept being run from inside TRIMCRAFT_HOME.
if [ -n "${TRIMCRAFT_HOME:-}" ]; then
  if [ ! -f "$TRIMCRAFT_HOME/launcher/ui.py" ]; then
    echo "TrimCraft: launcher/ui.py missing from $TRIMCRAFT_HOME" >&2
    exit 1
  fi
elif [ -f "/opt/trimcraft/launcher/ui.py" ]; then
  TRIMCRAFT_HOME="/opt/trimcraft"
elif [ -f "$SCRIPT_DIR/launcher/ui.py" ]; then
  TRIMCRAFT_HOME="$SCRIPT_DIR"
elif [ -f "$SCRIPT_DIR/../../TrimCraft/launcher/ui.py" ]; then
  # ROMS/Ports/TrimCraft.sh -> ../../TrimCraft == /mnt/mmc/TrimCraft
  TRIMCRAFT_HOME="$(cd -P "$SCRIPT_DIR/../../TrimCraft" && pwd)"
elif [ -f "/mnt/mmc/TrimCraft/launcher/ui.py" ]; then
  TRIMCRAFT_HOME="/mnt/mmc/TrimCraft"
else
  echo "TrimCraft: launcher/ui.py not found (looked in $SCRIPT_DIR and /mnt/mmc/TrimCraft)" >&2
  exit 1
fi
cd "$TRIMCRAFT_HOME" || exit 1
TRIMCRAFT_HOME="$(pwd -P)"
export TRIMCRAFT_HOME

# --- find python3 -------------------------------------------------------------
if [ -n "${TRIMCRAFT_PYTHON:-}" ]; then
  PYTHON_BIN="$TRIMCRAFT_PYTHON"
elif [ -x "/opt/python/bin/python3" ]; then
  PYTHON_BIN="/opt/python/bin/python3"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  echo "TrimCraft: python3 not found (/opt/python/bin/python3 missing and not in PATH)" >&2
  exit 1
fi

# Optional auth client id may be provided by the environment; never hard-code
# one here. If unset, Accounts screen + auth.py report "approval pending".
export TRIMCRAFT_MS_CLIENT_ID="${TRIMCRAFT_MS_CLIENT_ID:-}"

# --- frontend lifecycle -----------------------------------------------------
# Stop the muOS frontend while TrimCraft/game owns the display (SIGSTOP,
# like muOS's own app launcher); resume it when TrimCraft exits so it
# repaints cleanly. Without this, frontend + game present competing
# frames -> flicker. No-ops off-device (patterns absent).
stop_frontend() {
  pkill -STOP -x muxfrontend 2>/dev/null || true
  pkill -STOP -f "ascii_emoji.mp4" 2>/dev/null || true
  pkill -STOP -f "ascii_screensaver" 2>/dev/null || true
}
resume_frontend() {
  pkill -CONT -x muxfrontend 2>/dev/null || true
  pkill -CONT -f "ascii_emoji.mp4" 2>/dev/null || true
  pkill -CONT -f "ascii_screensaver" 2>/dev/null || true
}
trap resume_frontend EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
stop_frontend
# Run UI as a child (NOT exec): Play execs launcher.run, which may
# re-exec this UI on return; this shell waits through all of it, then
# resumes the frontend. MENU or the Exit row ends the UI loop.
"$PYTHON_BIN" -m launcher.ui --fullscreen "$@"
