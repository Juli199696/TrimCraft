#!/bin/bash
# TrimCraft -- native muOS app entry point (NO PortMaster).
#
# Install layout (see docs/UI.md):
#   copy trimcraft/        -> /mnt/mmc/TrimCraft/          (TRIMCRAFT_HOME)
#   copy or link this file -> /mnt/mmc/ROMS/Ports/TrimCraft.sh
# muOS launches this script from the Ports menu; it resolves the real
# TrimCraft home, finds python3, and execs the UI. exec (not a child call)
# means no shell/python process lingers after the UI exits and control
# returns cleanly to the muOS frontend. The UI itself further execs the
# game launcher on Play (see launcher/ui.py handoff_to_launch), so nothing
# TrimCraft-owned is resident while Minecraft runs. Weston mount/cleanup
# and runtime setup are owned by the core-side bootstrap, not by this file.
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
if [ -n "${TRIMCRAFT_HOME:-}" ] && [ -f "$TRIMCRAFT_HOME/launcher/ui.py" ]; then
  :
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
export TRIMCRAFT_HOME
cd "$TRIMCRAFT_HOME" || exit 1

# --- find python3 -------------------------------------------------------------
if [ -x "/opt/python/bin/python3" ]; then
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
stop_frontend
# Run UI as a child (NOT exec): Play execs launcher.run, which may
# re-exec this UI on return; this shell waits through all of it, then
# resumes the frontend. B / Exit row in the UI ends the loop.
"$PYTHON_BIN" -m launcher.ui "$@"
rc=$?
resume_frontend
exit $rc
