#!/bin/bash
# Keep one X client connected so Xwayland stays up for the whole game run.
# (Device-verified with MC 26.4.1 / Core4ES; see docs/GRAPHICS_2641.md.)
DIR="$(cd "$(dirname "$0")" && pwd)"
rm -f /tmp/xhold.ok
python3 "$DIR/xhold.py" &
XPID=$!
for i in $(seq 1 300); do
  [ -f /tmp/xhold.ok ] && break
  sleep 0.2
done
"$@"
rc=$?
kill $XPID 2>/dev/null
exit $rc
