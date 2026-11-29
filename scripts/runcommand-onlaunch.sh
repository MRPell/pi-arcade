#!/bin/bash
# runcommand-onlaunch.sh: RetroPie's runcommand runs this just before it starts
# the emulator, after writing the RetroArch config it appends to the game's
# command (/dev/shm/retroarch.cfg). install.sh links it in as
# /opt/retropie/configs/all/runcommand-onlaunch.sh.
#
# Saves per profile (arcade-profiles M-11): points the game's in-game saves
# and save states at the signed-in profile's own. Does nothing unless
# arcade-profiles is enforcing (see runcommand-onstart.sh), so with the flag
# off games save where they always have.
#
# A failure here would leave the game on the owner's saves, so the game is
# stopped instead, as runcommand-onstart.sh stops a refused one: the end hook
# runs (the game is not counted on), then runcommand ($PPID) is ended before
# it starts the emulator.
[[ "$ARCADE_PROFILES_ENFORCED" == 1 ]] || exit 0

REPO_DIR="${PI_ARCADE_DIR:-/home/pi/pi-arcade}"
PYTHONPATH="$REPO_DIR/src" python3 -m arcade_profiles.saves launch "$1" "$2" "$3" \
  || { bash "$REPO_DIR/scripts/runcommand-onend.sh"; kill -TERM "$PPID"; }
