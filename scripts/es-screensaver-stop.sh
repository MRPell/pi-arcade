#!/bin/bash
# es-screensaver-stop.sh: EmulationStation runs this when its screen saver
# stops (any button). install.sh links it in as
# /opt/retropie/configs/all/emulationstation/scripts/screensaver-stop/arcade-profiles.sh.
# See es-screensaver-start.sh; with the flag off it does nothing.
[[ "$ARCADE_PROFILES_ENFORCED" == 1 ]] || exit 0
rm -f "${PI_ARCADE_STATE_DIR:-/home/pi/.pi-arcade}/screensaver" 2>/dev/null
exit 0
