#!/bin/bash
# es-screensaver-start.sh: EmulationStation runs this when its screen saver
# starts. install.sh links it in as
# /opt/retropie/configs/all/emulationstation/scripts/screensaver-start/arcade-profiles.sh.
#
# Only EmulationStation started by arcade-session.sh with arcade-profiles.enforce
# on carries ARCADE_PROFILES_ENFORCED=1; then this tells arcade_profiles.hud to
# show the high scores and the cabinet guide over the screen saver. Otherwise
# it does nothing and the screen saver dims the screen as before.
# EmulationStation waits for it, so it only writes a file, and never fails.
[[ "$ARCADE_PROFILES_ENFORCED" == 1 ]] || exit 0
STATE_DIR="${PI_ARCADE_STATE_DIR:-/home/pi/.pi-arcade}"
mkdir -p "$STATE_DIR" 2>/dev/null
: > "$STATE_DIR/screensaver" 2>/dev/null
exit 0
