"""Is the cabinet ready for arcade-profiles.enforce to go on? (M-5, launch)

Run on the cabinet by `make preflight` from the owner's computer. Reads only:
it changes nothing. Prints one line per check, `ok`, `FAIL` (with what to do)
or `info`, and exits 1 if any check fails.

Usage: python3 -m arcade_profiles.preflight --timezone <owner's time zone>
"""

import argparse
import os
import subprocess
import sys

from . import play, scores
from .console import PAD_NAME
from .profiles import ProfileError
from .session import state_dir
from .settings import REPO_DIR, enforce_on, load_raw_profiles, check_profiles

OK, FAIL, INFO = 'ok', 'FAIL', 'info'
CONFIGS_DIR = '/opt/retropie/configs/all'
HOOKS = ('runcommand-onstart.sh', 'runcommand-onlaunch.sh', 'runcommand-onend.sh')
SAVER_SCRIPTS = (('screensaver-start', 'es-screensaver-start.sh'),
                 ('screensaver-stop', 'es-screensaver-stop.sh'))
CONSOLE_FONT = '/usr/share/consolefonts/Lat15-TerminusBold32x16.psf.gz'


def _autostart(configs_dir):
    path = os.path.join(configs_dir, 'autostart.sh')
    try:
        with open(path) as f:
            hooked = 'arcade-session.sh' in f.read()
    except OSError:
        return FAIL, '%s is missing' % path
    if not hooked:
        return FAIL, 'EmulationStation does not start through arcade-session.sh; run make install'
    return OK, 'EmulationStation starts through arcade-session.sh'


def _hooks(configs_dir, repo_dir):
    wrong = []
    for hook in HOOKS:
        path = os.path.join(configs_dir, hook)
        target = os.path.join(repo_dir, 'scripts', hook)
        if not (os.path.islink(path) and os.path.realpath(path) == os.path.realpath(target)):
            wrong.append(hook)
    if wrong:
        return FAIL, ('%s not linked to %s/scripts; run make install (a hook of your own '
                      'there must be moved aside first)' % (', '.join(wrong), repo_dir))
    return OK, 'runcommand checks every game before and after it runs, and gives it the profile\'s saves'


def _saver(configs_dir, repo_dir):
    wrong = []
    for event, script in SAVER_SCRIPTS:
        path = os.path.join(configs_dir, 'emulationstation', 'scripts', event, 'arcade-profiles.sh')
        target = os.path.join(repo_dir, 'scripts', script)
        if not (os.path.islink(path) and os.path.realpath(path) == os.path.realpath(target)):
            wrong.append(event)
    if wrong:
        return FAIL, ('EmulationStation %s script not linked to %s/scripts, so its screen saver '
                      'only dims; run make install' % (', '.join(wrong), repo_dir))
    return OK, 'the screen saver shows the high scores and the cabinet guide'


def _controls(pad_names):
    if PAD_NAME in pad_names:
        return OK, '%r found' % PAD_NAME
    return FAIL, '%r not found, so nobody can sign in; is pi-arcade-gpio running? (make status)' % PAD_NAME


def _font(font):
    if os.path.exists(font):
        return OK, os.path.basename(font)
    return FAIL, '%s missing: sign-in will be in the small console font' % font


def _clock(synced):
    if synced:
        return OK, 'set from the network'
    return FAIL, 'not set from the network yet: only the owner can play until it is'


def _time_zone(cabinet_timezone, timezone):
    if cabinet_timezone == timezone:
        return OK, cabinet_timezone
    return FAIL, ('cabinet is on %s, this computer on %s, so play hours are counted in the wrong '
                  'time zone; fix: ssh to the cabinet and run sudo timedatectl set-timezone %s'
                  % (cabinet_timezone or 'an unknown time zone', timezone, timezone))


def _high_scores(hi_dirs):
    if not any(os.path.isdir(d) for d in hi_dirs):
        return FAIL, 'no MAME hiscore folder (%s): play a MAME game once' % ', '.join(hi_dirs)
    parts = []
    for game in sorted(scores.load_games().values(), key=lambda g: g.title):
        # A save outside MAME has its own full path, not a place in the hi folders.
        dirs = [None] if os.path.isabs(game.file) else hi_dirs
        found = [p for p in (scores.save_path(game, d) for d in dirs) if p]
        if not found:
            parts.append('%s no save yet' % game.title)
            continue
        last = max(found, key=os.path.getmtime)
        top = scores.read_top(game, None if os.path.isabs(game.file) else
                              next(d for d in dirs if scores.save_path(game, d) == last))
        parts.append('%s %s' % (game.title, 'no score' if top is None else scores.score_text(top)))
    return OK, '; '.join(parts)


def _screen_edge(display):
    """Where the who-is-playing bar sits on the TV. With overscan on and
    overscan_scale=1 (RetroPie's config.txt) the firmware scales every layer,
    EmulationStation, games and the bar alike, into a frame inset from the
    TV's edges (48 pixels on a 1080p TV unless overscan_top says otherwise),
    so the bar is flush with the top of the picture but that far below the
    TV's top edge. Only the cabinet's display settings move it; nothing drawn
    can go into the border."""
    if display.get('disable_overscan') == '1' or display.get('overscan_scale') != '1':
        return OK, 'the picture fills the TV, so the who-is-playing bar sits on its top edge'
    border = display.get('overscan_top', '0')
    border = '48 pixels' if border in ('0', '') else '%s pixels' % border
    return INFO, ('the picture (EmulationStation, games and the who-is-playing bar) is inset '
                  '%s from the TV\'s edges by overscan; to put the bar on the TV\'s top edge, '
                  'set disable_overscan=1 in /boot/config.txt and reboot (everything then '
                  'fills the screen, with the flag off too)' % border)


def _profiles(state):
    try:
        profiles = check_profiles(load_raw_profiles(state))
    except (OSError, ValueError, ProfileError) as e:
        return FAIL, 'profiles cannot be read (%s): fix them in make admin' % e
    names = ['%s (owner)' % p.name if p.role == 'owner' else p.name for p in profiles]
    return OK, ', '.join(names)


def _flag(state):
    if enforce_on(state):
        return INFO, 'arcade-profiles.enforce is on; it applies from the next EmulationStation quit'
    return INFO, 'arcade-profiles.enforce is off; turn it on in make admin'


def _phone(state, service_active):
    from .phone import PARENT_LABELS, PORT, read_parents
    if not service_active:
        return FAIL, ("pi-arcade-phone is not running, so the parents' phone page is down; "
                      'run make install')
    set_pins = read_parents(state)
    missing = [PARENT_LABELS[pid].lower() for pid in PARENT_LABELS if pid not in set_pins]
    if missing:
        return INFO, ('on port %d; no PIN yet for %s: set it in make admin'
                      % (PORT, ' or '.join(missing)))
    return OK, 'on port %d, PINs set for %s' % (PORT, ' and '.join(p['name'] for p in set_pins.values()))


def checks(timezone, cabinet_timezone, synced, pad_names, configs_dir, repo_dir, font, hi_dirs, state,
           display=None, phone_service=None):
    """[(status, name, detail)] for every launch check."""
    results = [
        ('autostart', _autostart(configs_dir)),
        ('game hooks', _hooks(configs_dir, repo_dir)),
        ('screen saver', _saver(configs_dir, repo_dir)),
        ('controls', _controls(pad_names)),
        ('sign-in font', _font(font)),
        ('clock', _clock(synced)),
        ('time zone', _time_zone(cabinet_timezone, timezone)),
        ('high scores', _high_scores(hi_dirs)),
        ('profiles', _profiles(state)),
        ('flag', _flag(state)),
    ]
    if display is not None:
        results.insert(-2, ('screen edge', _screen_edge(display)))
    if phone_service is not None:
        results.insert(-2, ('phone page', _phone(state, phone_service)))
    return [(status, name, detail) for name, (status, detail) in results]


def cabinet_time_zone():
    try:
        out = subprocess.run(['timedatectl', 'show', '-p', 'Timezone', '--value'],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        return out.stdout.decode().strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def display_settings():
    """The firmware's display settings that place the picture on the TV, or {} off a Pi."""
    out = {}
    for key in ('disable_overscan', 'overscan_scale', 'overscan_top'):
        try:
            got = subprocess.run(['vcgencmd', 'get_config', key], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=5).stdout.decode().strip()
        except (OSError, subprocess.SubprocessError):
            return {}
        if '=' in got:
            out[key] = got.split('=', 1)[1]
    return out


def phone_service_active():
    try:
        out = subprocess.run(['systemctl', 'is-active', 'pi-arcade-phone'],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.stdout.decode().strip() == 'active'


def pad_names():
    try:
        import evdev
    except ImportError:
        return []
    names = []
    for path in evdev.list_devices():
        try:
            names.append(evdev.InputDevice(path).name)
        except OSError:
            pass
    return names


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--timezone', required=True, help="the owner's time zone, e.g. America/Denver")
    args = parser.parse_args(argv)
    results = checks(args.timezone, cabinet_time_zone(), play.network_time_synced(), pad_names(),
                     CONFIGS_DIR, REPO_DIR, CONSOLE_FONT, scores.hi_dirs(), state_dir(),
                     display_settings() or None, phone_service_active())
    for status, name, detail in results:
        print('%-5s %s: %s' % (status, name, detail))
    return 1 if any(status == FAIL for status, _, _ in results) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
