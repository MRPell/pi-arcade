"""Who is playing, and switch player, over a running EmulationStation (M-7).

Started by scripts/arcade-session.sh beside an EmulationStation under profiles
(arcade-profiles.enforce on) and stopped when it quits; never run otherwise.

    python3 -m arcade_profiles.hud

While no game is running (no runcommand):
  - a bar across the top of the screen names who is signed in and their time
    left (play.who_bar), worked out again every few seconds;
  - holding Coin for 2 seconds (arcade_profiles.switch) brings up the sign-in
    screen over EmulationStation, which keeps running underneath. The pad is
    grabbed while it is up, so nothing pressed there reaches EmulationStation.
  - a signed-in player who leaves the menu with no button pressed for 3
    minutes (arcade_profiles.idle) is signed out: the sign-in screen comes
    up over EmulationStation, as for switch player. Time in a game never
    counts, and the count starts again when it ends.
  - with nobody signed in (a game left idle was quit and its player signed
    out, arcade_profiles.gate_console) sign-in comes up the same way.
  - while EmulationStation's screen saver is on (STATE_DIR/screensaver, which
    scripts/es-screensaver-start.sh and -stop.sh make and remove), the high
    scores and the cabinet guide rotate full screen over it
    (arcade_profiles.screensaver). Any button ends EmulationStation's screen
    saver; this one goes at the same press.
During a game nothing is shown and Coin is not read for switching.
"""

import os
import select
import signal
import sys
import time

from . import guide, overlay, play, scores, screensaver
from .idle import Idle
from .console import PAD_NAME, open_pad, render
from .session import read_session, state_dir
from .settings import ProfilesWatch
from .signin import SignIn
from .signin_console import run as run_signin
from .switch import CoinHold
from .usage import boot_id, locked

BAR_SECONDS = 5.0


RUNCOMMAND = 'runcommand.sh'
SHELLS = ('bash', 'sh')


def game_running(proc='/proc'):
    """True while runcommand (a game, or its launch or refusal screen) runs.

    RetroPie's runcommand.sh starts with #!/usr/bin/env bash, so its process
    name (/proc/PID/comm) is "bash", not runcommand.sh; it is found by its
    command line instead: bash with runcommand.sh as the script it runs. A
    shell that only mentions runcommand.sh in a command (bash -c "...") is not
    a game."""
    for name in os.listdir(proc):
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc, name, 'cmdline'), 'rb') as f:
                argv = [a.decode('utf-8', 'replace') for a in f.read().split(b'\0')]
        except OSError:
            continue
        names = [os.path.basename(a) for a in argv[:2]]
        if names[:1] == [RUNCOMMAND] or (names[0] in SHELLS and names[1:] == [RUNCOMMAND]):
            return True
    return False


def saver_started(directory):
    """When EmulationStation's screen saver started (the marker's mtime), or None."""
    try:
        return os.stat(os.path.join(directory, screensaver.MARKER)).st_mtime
    except OSError:
        return None


def bar_text(watch, directory):
    profiles = watch.current()
    session = read_session(directory)
    profile = next((p for p in profiles if session and p.id == session['profile']), None)
    decision = None
    wall = time.time()
    if profile is not None:
        synced = play.network_time_synced()
        with locked(directory) as ledger:
            ledger.recover(boot_id())
            wall = time.time()
            decision = play.check(profiles, profile, wall, ledger, synced)
    return '   |   '.join(play.who_bar(profiles, profile, decision, wall))


class Screen:
    """The bar and the full-screen sign-in on the dispmanx layer."""

    def __init__(self, layer=None, font=None):
        self.font = font or overlay.load_psf()
        self.layer = layer or overlay.Layer()
        w, h = self.layer.screen
        self.width = w - w % 16
        self.height = h
        self.shown = None
        self._lines = {}

    def bar(self, text):
        if self.shown == ('bar', text):
            return
        cols = self.width // self.font.width
        margin = (overlay.BAR_BG).to_bytes(2, 'little') * self.width * 8
        image = overlay.draw_text(self.font, [text.center(cols)], self.width, self.font.height,
                                  bg=overlay.BAR_BG)
        self.layer.show(margin + image + margin, 0, 0, self.width, self.font.height + 16)
        self.shown = ('bar', text)

    def full(self, screen):
        cols, rows = self.width // self.font.width, self.height // self.font.height
        lines = render(screen, cols, rows)
        # The switch screen is drawn once by switch_player and again by the
        # sign-in loop as it starts; the same picture is not drawn twice.
        if self.shown == ('full', tuple(lines)):
            return
        if len(self._lines) > 500:
            self._lines.clear()
        image = overlay.draw_text(self.font, lines, self.width,
                                  self.height - self.height % self.font.height,
                                  line_cache=self._lines)
        self.layer.show(image, 0, 0, self.width, self.height - self.height % self.font.height)
        self.shown = ('full', tuple(lines))

    def saver(self, page):
        key = (page['title'], tuple(page['lines']))
        if self.shown != ('saver', key):
            self.full(page)
            self.shown = ('saver', key)

    def hide(self):
        if self.shown is not None:
            self.layer.hide()
            self.shown = None


def switch_player(pad, decoder, screen, watch, directory, switching=True):
    """The sign-in screen over EmulationStation until someone signs in:
    switching for switch player, not for an idle sign-out.

    The pad is grabbed only once Coin is let go, and let go only once every
    button is up again, so EmulationStation sees each press with its release
    and nothing pressed on the sign-in screen."""
    screen.full(SignIn(watch.current(), time.monotonic(), switching=switching).screen())
    _wait_released(pad)
    pad.grab()
    try:
        run_signin(pad, decoder, screen.full, watch, directory, switching=switching)
        _wait_released(pad)
    finally:
        _drain(pad)
        pad.ungrab()
        screen.hide()


def _wait_released(pad):
    while pad.active_keys():
        time.sleep(0.05)


def _drain(pad):
    try:
        for _ in pad.read():
            pass
    except BlockingIOError:
        pass


def _stop(signum, frame):
    raise SystemExit(0)


def main():
    # arcade-session.sh stops this with SIGTERM when EmulationStation quits;
    # end through the finally below so the layer comes off the screen.
    signal.signal(signal.SIGTERM, _stop)
    directory = state_dir()
    watch = ProfilesWatch()
    pad, decoder = open_pad()
    if pad is None:
        print('hud: %r not found; is pi-arcade-gpio running?' % PAD_NAME, file=sys.stderr)
        return 1
    try:
        screen = Screen()
    except OSError as e:
        print('hud: cannot draw over EmulationStation: %s' % e, file=sys.stderr)
        return 1
    hold = CoinHold()
    saver = screensaver.Watch()
    guide_pages = guide.load_pages()
    games = scores.load_games()
    bar_at = 0.0
    idle = Idle(time.monotonic())
    try:
        while True:
            now = time.monotonic()
            if game_running():
                idle.touch(now)
                hold.reset()
                screen.hide()
                bar_at = 0.0
            else:
                if saver.update(saver_started(directory), now):
                    boards = scores.boards(directory, watch.current(), games)
                    screen.saver(screensaver.screen(saver.elapsed(now), boards, guide_pages))
                elif now - bar_at >= BAR_SECONDS or (screen.shown or ('',))[0] == 'saver':
                    screen.bar(bar_text(watch, directory))
                    bar_at = now
                if hold.tick(now):
                    hold.reset()
                    switch_player(pad, decoder, screen, watch, directory)
                    idle.touch(time.monotonic())
                    # EmulationStation's screen saver, if on, stays on under
                    # the pad grab until the next button; ours ends here.
                    saver.dismiss()
                    bar_at = 0.0
                    continue
                if not pad.active_keys() and (read_session(directory) is None or idle.due(now)):
                    switch_player(pad, decoder, screen, watch, directory, switching=False)
                    saver.dismiss()
                    idle.touch(time.monotonic())
                    bar_at = 0.0
                    continue
            ready, _, _ = select.select([pad], [], [], 0.2)
            if not ready:
                continue
            running = game_running()
            for event in pad.read():
                for name, pressed in decoder.feed(event.type, event.code, event.value):
                    if running:
                        continue
                    idle.touch(time.monotonic())
                    if pressed and saver.press(event.timestamp()):
                        continue          # ends the screen saver and does nothing else
                    hold.feed(name, pressed, time.monotonic())
    finally:
        screen.layer.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
