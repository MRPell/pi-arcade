"""Saved games per profile (arcade-profiles M-11): each profile's in-game
saves and save states are its own, so one player's save never loads into, or
overwrites, another's.

The owner keeps the place games have always saved to, beside each ROM
(RetroArch's default), so every save made before profiles is the owner's, and
with the flag off nothing changes. Every other profile saves under
STATE_DIR/saves/<profile id>/<system>/.

    python3 -m arcade_profiles.saves launch SYSTEM EMULATOR ROM_PATH
        runcommand-onlaunch.sh, after runcommand has written the RetroArch
        config it appends to the game's command (/dev/shm/retroarch.cfg) and
        just before the emulator starts: point the game's saves at the
        signed-in profile's.
    python3 -m arcade_profiles.saves end
        runcommand-onend.sh: put back a port's save files (below).
    python3 -m arcade_profiles.saves recover
        arcade-session.sh, at boot: the same, after a power cut mid-game.

RetroArch games: savefile_directory and savestate_directory are appended to
the config runcommand passes with --appendconfig, so later lines win. Arcade
cores (lr-mame*, lr-fbneo, lr-fba*) keep their in-game saves shared: there
they are the machine's high-score tables and settings, which the high-score
screen reads from beside the ROMs (arcade_profiles.scores). Their save states
are per profile like every other game's.

Ports keep their saves in their own files: for a profile other than the owner
those files are swapped for the profile's before the game and swapped back
after it (STATE_DIR/saves/live.json notes a swap in progress, so a power cut
mid-game is put right at the next boot or game). Space Cadet Pinball keeps no
saved game, only its settings and high scores, so it has none.
"""

import fnmatch
import json
import os
import shutil
import sys

from .session import read_session, state_dir

RETROARCH_APPEND = '/dev/shm/retroarch.cfg'
# Cores whose in-game save is the arcade machine's high-score table and settings.
SHARED_SAVEFILE_CORES = ('lr-mame', 'lr-fbneo', 'lr-fba')
# Ports with a saved game: runcommand system -> (directory, file pattern).
# LBreakout2's "Resume Last Game" is ~/.lgames/lbr2_save_<n>.
PORT_SAVES = {'lbreakout2': ('~/.lgames', 'lbr2_save_*')}
LIVE = 'live.json'
OWNER_STASH = '.owner'


def saves_root(directory):
    return os.path.join(directory, 'saves')


def _own(profile, system, directory):
    return os.path.join(saves_root(directory), profile.id, system)


def _keeps_place(profile):
    """The owner, or nobody signed in (flag off): games save where they always have."""
    return profile is None or profile.role == 'owner'


def save_dirs(profile, system, emulator, rom_path, directory):
    """(in-game save directory, save state directory) for a RetroArch game
    started for profile (None when no profile applies)."""
    content = os.path.dirname(rom_path)
    if _keeps_place(profile):
        return content, content
    own = _own(profile, system, directory)
    savefile = content if emulator.startswith(SHARED_SAVEFILE_CORES) else own
    return savefile, own


def retroarch_lines(profile, system, emulator, rom_path, directory):
    """Config lines to append for this game, [] when it saves where it always has."""
    if not emulator.startswith('lr-') or not rom_path:
        return []
    content = os.path.dirname(rom_path)
    savefile, savestate = save_dirs(profile, system, emulator, rom_path, directory)
    lines = []
    if savefile != content:
        lines += ['savefile_directory = "%s"' % savefile, 'savefiles_in_content_dir = "false"']
    if savestate != content:
        lines += ['savestate_directory = "%s"' % savestate, 'savestates_in_content_dir = "false"']
    return lines


def _matching(folder, pattern):
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    return sorted(n for n in names if fnmatch.fnmatch(n, pattern)
                  and os.path.isfile(os.path.join(folder, n)))


def _move_all(src, dst, pattern):
    os.makedirs(dst, exist_ok=True)
    for name in _matching(src, pattern):
        os.replace(os.path.join(src, name), os.path.join(dst, name))


def _write_live(directory, record):
    os.makedirs(saves_root(directory), exist_ok=True)
    path = os.path.join(saves_root(directory), LIVE)
    with open(path + '.tmp', 'w') as f:
        json.dump(record, f)
    os.replace(path + '.tmp', path)


def swap_in(profile, system, directory, port_saves=None):
    """Before a port game: the owner's save files make way for the profile's."""
    port_saves = PORT_SAVES if port_saves is None else port_saves
    if system not in port_saves or _keeps_place(profile):
        return
    folder, pattern = port_saves[system]
    folder = os.path.expanduser(folder)
    stash = os.path.join(saves_root(directory), OWNER_STASH, system)
    record = {'system': system, 'profile': profile.id, 'folder': folder, 'pattern': pattern}
    _write_live(directory, dict(record, step='stashing'))
    _move_all(folder, stash, pattern)
    _write_live(directory, dict(record, step='swapped'))
    own = os.path.join(saves_root(directory), profile.id, system)
    for name in _matching(own, pattern):
        shutil.copy2(os.path.join(own, name), os.path.join(folder, name))


def swap_out(directory):
    """After a port game (or at boot after a power cut): the profile's save
    files go back to its own folder, as the game left them, and the owner's
    come back. Does nothing when no swap is in progress."""
    path = os.path.join(saves_root(directory), LIVE)
    try:
        with open(path) as f:
            live = json.load(f)
    except (OSError, ValueError):
        return
    folder, pattern, system = live['folder'], live['pattern'], live['system']
    if live['step'] == 'swapped':
        own = os.path.join(saves_root(directory), live['profile'], system)
        for name in _matching(own, pattern):
            os.remove(os.path.join(own, name))
        _move_all(folder, own, pattern)
    _move_all(os.path.join(saves_root(directory), OWNER_STASH, system), folder, pattern)
    os.remove(path)


def signed_in_profile(directory):
    from .settings import load_profiles
    session = read_session(directory)
    if not session:
        return None
    return next((p for p in load_profiles() if p.id == session['profile']), None)


def launch(system, emulator, rom_path, append_path=None):
    directory = state_dir()
    swap_out(directory)
    profile = signed_in_profile(directory)
    lines = retroarch_lines(profile, system, emulator, rom_path, directory)
    if lines:
        savefile, savestate = save_dirs(profile, system, emulator, rom_path, directory)
        for folder in {savefile, savestate}:
            os.makedirs(folder, exist_ok=True)
        append_path = append_path or os.environ.get('ARCADE_PROFILES_RETROARCH_APPEND',
                                                    RETROARCH_APPEND)
        with open(append_path, 'a') as f:
            f.write(''.join(line + '\n' for line in lines))
    swap_in(profile, system, directory)
    return 0


def main(argv):
    if len(argv) == 4 and argv[0] == 'launch':
        return launch(*argv[1:])
    if argv in (['end'], ['recover']):
        swap_out(state_dir())
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
