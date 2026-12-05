"""Quick switch and who is playing (arcade-profiles M-7, AC-16, AC-17).

Hold Coin for 2 seconds on the EmulationStation menu or the welcome screen to
switch player; EmulationStation keeps running. Who is signed in and their time
left show on the welcome screen and in a bar over the menu (not during games).
"""

import datetime as dt
import gzip
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest

REPO = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from arcade_profiles import overlay, play, settings  # noqa: E402
from arcade_profiles.profiles import load_profiles  # noqa: E402
from arcade_profiles.signin import SignIn  # noqa: E402
from arcade_profiles.switch import CoinHold  # noqa: E402
from sim.cabinet_sim import CabinetSim, SimClock  # noqa: E402

PROFILES_JSON = os.path.join(REPO, 'config', 'profiles.json')
PROFILES = load_profiles(PROFILES_JSON)
COMBOS = {p.id: p.combo for p in PROFILES}
BY_ID = {p.id: p for p in PROFILES}
FRI_4PM = dt.datetime(2026, 11, 27, 16, 0)


class CoinHoldTest(unittest.TestCase):
    def test_coin_held_two_seconds_alone_fires_once(self):
        h = CoinHold()
        h.feed('coin', True, 0.0)
        self.assertFalse(h.tick(1.9))
        self.assertTrue(h.tick(2.0))
        self.assertFalse(h.tick(5.0))

    def test_short_tap_does_nothing(self):
        h = CoinHold()
        h.feed('coin', True, 0.0)
        h.feed('coin', False, 0.5)
        self.assertFalse(h.tick(3.0))

    def test_coin_with_another_input_is_not_a_switch(self):
        # Coin + Start exits a game, Coin + a button is a RetroArch hotkey (F-2).
        for other in ('start', '1', '6', 'up'):
            h = CoinHold()
            h.feed('coin', True, 0.0)
            h.feed(other, True, 0.5)
            h.feed(other, False, 0.6)
            self.assertFalse(h.tick(3.0), other)

    def test_coin_pressed_while_something_else_is_held_does_not_count(self):
        h = CoinHold()
        h.feed('start', True, 0.0)
        h.feed('coin', True, 0.1)
        h.feed('start', False, 0.2)
        self.assertFalse(h.tick(3.0))

    def test_reset_forgets_a_hold_in_progress(self):
        h = CoinHold()
        h.feed('coin', True, 0.0)
        h.reset()
        self.assertFalse(h.tick(3.0))


class WelcomeSwitchTest(unittest.TestCase):
    def tap(self, s, *names, now=0.0):
        for n in names:
            s.feed(n, True, now)
            s.feed(n, False, now)

    def test_holding_coin_on_welcome_goes_back_to_sign_in(self):
        s = SignIn(PROFILES, 0.0)
        self.tap(s, *COMBOS['theo'])
        self.assertEqual(s.signed_in.id, 'theo')
        self.assertIn('Hold Coin: switch player', s.screen()['lines'])
        s.feed('coin', True, 1.0)
        s.tick(3.0)
        self.assertIsNone(s.signed_in)
        self.assertFalse(s.done)
        self.assertEqual(s.screen()['view'], 'signin')
        s.feed('coin', False, 3.1)
        self.tap(s, *COMBOS['john'], now=4.0)
        self.assertEqual(s.signed_in.id, 'john')

    def test_coin_tap_on_welcome_neither_plays_nor_switches(self):
        s = SignIn(PROFILES, 0.0)
        self.tap(s, *COMBOS['theo'])
        self.tap(s, 'coin', now=1.0)
        s.tick(5.0)
        self.assertEqual(s.signed_in.id, 'theo')
        self.assertFalse(s.done)

    def test_switch_screen_says_switch_player(self):
        s = SignIn(PROFILES, 0.0, switching=True)
        self.assertEqual(s.screen()['title'], 'Switch player: who is playing?')


class WhoBarTest(unittest.TestCase):
    def ledger(self):
        from arcade_profiles.usage import Ledger
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        return Ledger(d, FRI_4PM.timestamp() - 86400)

    def test_player_bar_names_them_and_time_left(self):
        wall = FRI_4PM.timestamp()
        ledger = self.ledger()
        ledger.data['plays'].append({'profile': 'theo', 'start': wall - 3600, 'seconds': 1200.0})
        decision = play.check(PROFILES, BY_ID['theo'], wall, ledger, True)
        self.assertEqual(play.who_bar(PROFILES, BY_ID['theo'], decision, wall),
                         ['Signed in: Theo', 'Time left: 40 min (play until 4:40 pm)',
                          'Hold Coin: switch player'])

    def test_owner_and_refused_bars(self):
        wall = FRI_4PM.timestamp()
        ledger = self.ledger()
        d = play.check(PROFILES, BY_ID['matt'], wall, ledger, True)
        self.assertEqual(play.who_bar(PROFILES, BY_ID['matt'], d, wall)[1], 'No time limit')
        ledger.data['plays'].append({'profile': 'john', 'start': wall - 3600, 'seconds': 3600.0})
        d = play.check(PROFILES, BY_ID['john'], wall, ledger, True)
        self.assertEqual(play.who_bar(PROFILES, BY_ID['john'], d, wall)[1], 'Time is used up')

    def test_nobody_signed_in(self):
        self.assertEqual(play.who_bar(PROFILES, None, None, 0),
                         ['Nobody is signed in', 'Hold Coin: switch player'])


class OverlayTextTest(unittest.TestCase):
    """The cabinet draws the bar and the switch sign-in with the console font."""

    def font_file(self, width=16, height=32):
        # A PSF2 font whose 'A' is solid and every other glyph blank.
        row_bytes = (width + 7) // 8
        size = row_bytes * height
        glyphs = bytearray(size * 256)
        glyphs[ord('A') * size:(ord('A') + 1) * size] = b'\xff' * size
        header = struct.pack('<IIIIIIII', 0x864ab572, 0, 32, 0, 256, size, height, width)
        path = os.path.join(tempfile.mkdtemp(), 'f.psf.gz')
        self.addCleanup(shutil.rmtree, os.path.dirname(path))
        with gzip.open(path, 'wb') as f:
            f.write(header + bytes(glyphs))
        return path

    def test_psf2_font_loads(self):
        font = overlay.load_psf(self.font_file())
        self.assertEqual((font.width, font.height), (16, 32))

    def test_text_is_drawn_in_rgb565(self):
        font = overlay.load_psf(self.font_file())
        image = overlay.draw_text(font, ['A '], 32, 32, fg=0xFFFF, bg=0x0000)
        self.assertEqual(len(image), 32 * 32 * 2)
        row = image[:64]
        self.assertEqual(row[:32], b'\xff' * 32)     # 'A' fills its 16 pixels
        self.assertEqual(row[32:], b'\x00' * 32)     # space is background

    def test_lines_past_the_image_are_dropped(self):
        font = overlay.load_psf(self.font_file())
        image = overlay.draw_text(font, ['A', 'A', 'A'], 16, 32, fg=0xFFFF, bg=0)
        self.assertEqual(len(image), 16 * 32 * 2)


def frozen_clock():
    return SimClock(wall=FRI_4PM.timestamp(), mono_source=lambda: 0.0)


class SimSwitchTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state_dir)
        self.clock = frozen_clock()

    def boot(self, enforce=True):
        with open(PROFILES_JSON) as f:
            settings.write({'enforce': enforce, 'profiles': json.load(f)}, self.state_dir)
        self.sim = CabinetSim(self.state_dir, self.clock)
        return self.sim

    def tap(self, *names):
        for n in names:
            self.sim.feed(n, True)
            self.sim.feed(n, False)

    def sign_in(self, pid):
        self.tap(*COMBOS[pid])
        self.assertEqual(self.sim.view, 'welcome')
        self.tap('1')
        self.assertEqual(self.sim.view, 'menu')

    def hold_coin(self):
        self.sim.feed('coin', True)
        self.clock.advance(2.0)
        self.sim.kept_playing()
        state = self.sim.state()
        self.sim.feed('coin', False)
        return state

    def play_minutes(self, minutes):
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')
        self.clock.advance(minutes * 60)
        self.sim.kept_playing()
        self.sim.feed('coin', True)
        self.sim.feed('start', True)
        self.sim.feed('start', False)
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.view, 'menu')

    def session(self):
        with open(os.path.join(self.state_dir, 'session.json')) as f:
            return json.load(f)

    def test_ac16_john_switches_in_without_quitting_emulationstation(self):
        self.boot()
        self.sign_in('theo')
        self.tap('down', 'down')                 # Theo was on Donkey Kong
        self.play_minutes(20)
        state = self.hold_coin()
        self.assertEqual(state['view'], 'signin')
        self.assertTrue(state['switching'])
        self.assertEqual(state['screen']['title'], 'Switch player: who is playing?')
        self.sign_in('john')
        state = self.sim.state()
        self.assertEqual(state['menu']['cursor'], 2)   # same EmulationStation, not restarted
        self.assertEqual(self.session()['profile'], 'john')
        self.assertEqual(state['who'][0], 'Signed in: John')
        self.assertIn('Time left: 1 h 00 min', state['who'][1])
        # Theo's 20 minutes still count against Theo.
        self.hold_coin()
        self.tap(*COMBOS['theo'])
        self.assertIn('Time left: 40 min (play until 5:00 pm)', self.sim.state()['screen']['lines'])

    def test_john_plays_under_his_own_rules_after_the_switch(self):
        self.boot()
        self.sign_in('theo')
        self.tap('1')
        self.clock.advance(3600)                 # Theo's hour runs out in the game
        self.sim.kept_playing()
        self.assertEqual(self.sim.state()['view'], 'timeup')
        self.clock.advance(play.DISMISS_SECONDS)
        self.sim.kept_playing()
        self.assertEqual(self.sim.state()['view'], 'menu')
        self.tap('1')
        self.assertEqual(self.sim.view, 'refused')
        self.clock.advance(play.DISMISS_SECONDS)
        self.sim.kept_playing()
        self.assertEqual(self.sim.state()['view'], 'menu')
        self.hold_coin()
        self.sign_in('john')
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')

    def test_switch_from_welcome(self):
        self.boot()
        self.tap(*COMBOS['theo'])
        state = self.hold_coin()
        self.assertEqual(state['view'], 'signin')
        self.assertIsNone(state['session'])
        self.sign_in('john')
        self.assertEqual(self.session()['profile'], 'john')

    def test_holding_coin_in_a_game_does_not_switch(self):
        self.boot()
        self.sign_in('theo')
        self.tap('1')
        self.sim.feed('coin', True)
        self.clock.advance(3.0)
        self.sim.kept_playing()
        self.assertEqual(self.sim.state()['view'], 'game')
        self.sim.feed('coin', False)
        self.assertEqual(self.session()['profile'], 'theo')

    def test_exit_chord_held_into_the_menu_does_not_switch(self):
        self.boot()
        self.sign_in('theo')
        self.tap('1')
        self.sim.feed('coin', True)
        self.sim.feed('start', True)            # game exits here, Coin still held
        self.sim.feed('start', False)
        self.clock.advance(3.0)
        self.sim.kept_playing()
        self.assertEqual(self.sim.state()['view'], 'menu')
        self.sim.feed('coin', False)

    def test_ac17_menu_names_who_and_time_left_and_it_falls(self):
        self.boot()
        self.sign_in('theo')
        self.play_minutes(20)
        state = self.sim.state()
        self.assertEqual(state['who'][0], 'Signed in: Theo')
        self.assertEqual(state['who'][1], 'Time left: 40 min (play until 5:00 pm)')
        self.play_minutes(10)
        self.assertEqual(self.sim.state()['who'][1], 'Time left: 30 min (play until 5:00 pm)')

    def test_who_is_not_shown_in_a_game(self):
        self.boot()
        self.sign_in('theo')
        self.tap('1')
        self.assertNotIn('who', self.sim.state())

    def test_flag_off_no_bar_and_coin_hold_does_nothing(self):
        self.boot(enforce=False)
        self.assertEqual(self.sim.view, 'menu')
        state = self.hold_coin()
        self.assertEqual(state['view'], 'menu')
        self.assertNotIn('who', state)
        self.assertFalse(state['switching'])


class SessionScriptHudTest(unittest.TestCase):
    """arcade-session.sh runs the who-is-playing helper beside an
    EmulationStation under profiles only, and stops it when that quits."""

    def setUp(self):
        import stat
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state = os.path.join(self.tmp, 'state')
        os.mkdir(self.state)
        repo = os.path.join(self.tmp, 'repo')
        shutil.copytree(os.path.join(REPO, 'src'), os.path.join(repo, 'src'))
        shutil.copytree(os.path.join(REPO, 'config'), os.path.join(repo, 'config'))
        pkg = os.path.join(repo, 'src', 'arcade_profiles')
        with open(os.path.join(pkg, 'signin_console.py'), 'w') as f:
            f.write('import sys\nsys.exit(0)\n')        # no pad here: signs in at once
        self.hud_pid = os.path.join(self.tmp, 'hud.pid')
        with open(os.path.join(pkg, 'hud.py'), 'w') as f:
            f.write('import os, time\nopen(%r, "w").write(str(os.getpid()))\n'
                    'time.sleep(60)\n' % self.hud_pid)
        bindir = os.path.join(self.tmp, 'bin')
        os.mkdir(bindir)
        self.calls = os.path.join(self.tmp, 'calls')
        # Stand-in EmulationStation: notes whether the helper is up beside it,
        # then the owner turns the flag off so the next quit ends the session.
        fake_es = os.path.join(bindir, 'emulationstation')
        with open(fake_es, 'w') as f:
            f.write('#!/bin/bash\n'
                    'for i in $(seq 50); do [[ -s "%s" ]] && break; sleep 0.1; done\n'
                    'if [[ -s "%s" ]] && kill -0 "$(cat "%s")" 2>/dev/null; then h=1; else h=0; fi\n'
                    'echo "es enforced=${ARCADE_PROFILES_ENFORCED:-0} hud=$h" >> "%s"\n'
                    'echo \'{"arcade-profiles.enforce": false}\' > "%s/cabinet.json"\n'
                    'exit 7\n' % (self.hud_pid, self.hud_pid, self.hud_pid, self.calls, self.state))
        os.chmod(fake_es, os.stat(fake_es).st_mode | stat.S_IEXEC)
        self.env = dict(os.environ, PATH=bindir + os.pathsep + os.environ['PATH'],
                        PI_ARCADE_DIR=repo, PI_ARCADE_STATE_DIR=self.state,
                        PI_ARCADE_CABINET_CONFIG=os.path.join(repo, 'config', 'cabinet.json'))
        self.env.pop('ARCADE_PROFILES_ENFORCED', None)

    def run_session(self, enforce):
        with open(os.path.join(self.state, 'cabinet.json'), 'w') as f:
            json.dump({'arcade-profiles.enforce': enforce}, f)
        import subprocess
        result = subprocess.run(['bash', os.path.join(REPO, 'scripts', 'arcade-session.sh')],
                                env=self.env, timeout=30,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 7, result.stderr.decode())
        with open(self.calls) as f:
            return f.read().splitlines()

    def test_flag_on_helper_runs_beside_emulationstation_and_stops_after(self):
        self.assertEqual(self.run_session(True), ['es enforced=1 hud=1'])
        with open(self.hud_pid) as f:
            pid = int(f.read())
        import time
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, 9)
            self.fail('the helper was left running after EmulationStation quit')

    def test_flag_off_no_helper(self):
        self.assertEqual(self.run_session(False), ['es enforced=0 hud=0'])


if __name__ == '__main__':
    unittest.main()
