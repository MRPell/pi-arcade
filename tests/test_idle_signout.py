"""Idle sign-out (arcade-profiles M-10, G-11, AC-20).

A signed-in profile left on the EmulationStation menu with no button pressed
for 3 minutes is signed out and the sign-in screen shows; a button pressed
inside the 3 minutes restarts the count, and a running game is never signed
out by that count (a game left idle has its own, test_game_idle). With
arcade-profiles.enforce off nothing signs out.

Also AC-20 as M-7 shipped it: the bar on the menu says why play is refused
before anything is pressed.
"""

import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request

REPO = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from arcade_profiles import settings  # noqa: E402
from arcade_profiles.idle import IDLE_SECONDS, Idle  # noqa: E402
from arcade_profiles.profiles import load_profiles  # noqa: E402
from arcade_profiles.signin import SignIn  # noqa: E402
from sim.cabinet_sim import CabinetSim, SimClock  # noqa: E402

PROFILES_JSON = os.path.join(REPO, 'config', 'profiles.json')
PROFILES = load_profiles(PROFILES_JSON)
COMBOS = {p.id: p.combo for p in PROFILES}
FRI_4PM = dt.datetime(2026, 11, 27, 16, 0)


class IdleTimerTest(unittest.TestCase):
    def test_three_minutes(self):
        self.assertEqual(IDLE_SECONDS, 180.0)

    def test_due_after_three_minutes_without_a_touch(self):
        idle = Idle(0.0)
        self.assertFalse(idle.due(179.9))
        self.assertTrue(idle.due(180.0))

    def test_a_touch_restarts_the_count(self):
        idle = Idle(0.0)
        idle.touch(170.0)
        self.assertFalse(idle.due(349.0))
        self.assertTrue(idle.due(350.0))


class WelcomeIdleTest(unittest.TestCase):
    """The welcome screen ("Press any button to play") left alone signs out too,
    so the next person starts at sign-in rather than as the last player."""

    def tap(self, s, *names, now=0.0):
        for n in names:
            s.feed(n, True, now)
            s.feed(n, False, now)

    def test_welcome_left_three_minutes_goes_back_to_sign_in(self):
        s = SignIn(PROFILES, 0.0)
        self.tap(s, *COMBOS['theo'])
        s.tick(179.0)
        self.assertEqual(s.screen()['view'], 'welcome')
        s.tick(180.0)
        self.assertIsNone(s.signed_in)
        self.assertFalse(s.done)
        self.assertEqual(s.screen()['title'], 'Who is playing?')

    def test_a_button_held_on_welcome_is_not_idle(self):
        s = SignIn(PROFILES, 0.0)
        self.tap(s, *COMBOS['theo'])
        s.feed('up', True, 100.0)
        s.tick(250.0)
        self.assertIsNotNone(s.signed_in)


def frozen_clock():
    return SimClock(wall=FRI_4PM.timestamp(), mono_source=lambda: 0.0)


class SimTestBase(unittest.TestCase):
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

    def wait(self, seconds):
        self.clock.advance(seconds)
        return self.sim.state()

    def session(self):
        try:
            with open(os.path.join(self.state_dir, 'session.json')) as f:
                return json.load(f)['profile']
        except FileNotFoundError:
            return None


class SimIdleTest(SimTestBase):
    def test_ac20_theo_idle_on_the_menu_is_signed_out_to_sign_in(self):
        self.boot()
        self.sign_in('theo')
        state = self.wait(179)
        self.assertEqual(state['view'], 'menu')
        self.assertEqual(self.session(), 'theo')
        state = self.wait(1)
        self.assertEqual(state['view'], 'signin')
        self.assertIsNone(state['session'])
        self.assertEqual(state['screen']['title'], 'Who is playing?')

    def test_ac20_a_button_inside_three_minutes_restarts_the_count(self):
        self.boot()
        self.sign_in('theo')
        self.wait(170)
        self.tap('down')
        self.assertEqual(self.wait(170)['view'], 'menu')
        self.assertEqual(self.session(), 'theo')
        self.assertEqual(self.wait(10)['view'], 'signin')

    def test_ac20_the_menu_count_does_not_run_in_a_game(self):
        self.boot()
        self.sign_in('theo')
        self.wait(100)
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')
        state = self.wait(299)                      # past the menu's 3 minutes
        self.assertEqual(state['view'], 'game')
        self.assertEqual(self.session(), 'theo')
        self.sim.feed('coin', True)
        self.sim.feed('start', True)
        self.sim.feed('start', False)
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.view, 'menu')
        # The count starts again when the game ends.
        self.assertEqual(self.wait(179)['view'], 'menu')
        self.assertEqual(self.wait(1)['view'], 'signin')

    def test_every_emulationstation_page_counts_as_the_menu(self):
        for keys, view in ((('2',), 'home'), (('start',), 'esmenu'), (('2', 'coin'), 'saver')):
            self.boot()
            self.sign_in('theo')
            self.tap(*keys)
            self.assertEqual(self.sim.view, view)
            self.assertEqual(self.wait(180)['view'], 'signin', view)
            self.assertIsNone(self.session(), view)

    def test_next_player_signs_in_to_the_same_emulationstation(self):
        self.boot()
        self.sign_in('theo')
        self.tap('down', 'down')
        self.wait(180)
        self.sign_in('john')
        state = self.sim.state()
        self.assertEqual(state['view'], 'menu')
        self.assertEqual(state['menu']['cursor'], 2)
        self.assertEqual(state['who'][0], 'Signed in: John')
        # And John is signed out in his turn.
        self.assertEqual(self.wait(180)['view'], 'signin')

    def test_welcome_screen_left_alone_goes_back_to_sign_in(self):
        self.boot()
        self.tap(*COMBOS['theo'])
        self.assertEqual(self.sim.view, 'welcome')
        state = self.wait(180)
        self.assertEqual(state['view'], 'signin')
        self.assertIsNone(self.session())

    def test_flag_off_nothing_signs_out(self):
        self.boot(enforce=False)
        self.assertEqual(self.sim.view, 'menu')
        state = self.wait(30 * 60)
        self.assertEqual(state['view'], 'menu')
        self.assertNotIn('who', state)


class SimRefusedBarTest(SimTestBase):
    """AC-20 (M-7): the bar on the menu says why play is refused, before a press."""

    def use_up(self, pid):
        self.sign_in(pid)
        self.tap('1')
        self.clock.advance(3600)
        self.sim.kept_playing()
        self.assertEqual(self.sim.state()['view'], 'timeup')
        self.clock.advance(2)
        self.tap('1')
        self.assertEqual(self.sim.view, 'menu')

    def test_theo_used_up_bar_reads_time_is_used_up(self):
        self.boot()
        self.use_up('theo')
        self.assertEqual(self.sim.state()['who'][1], 'Time is used up')

    def test_guest_paused_bar_reads_guest_play_is_paused(self):
        self.boot()
        self.use_up('theo')
        self.clock.advance(180)                 # idle sign-out, then a visitor
        self.assertEqual(self.sim.state()['view'], 'signin')
        self.sign_in('guest')
        self.assertEqual(self.sim.state()['who'][1], 'Guest play is paused')


class SimIdleHttpTest(unittest.TestCase):
    """The checker's route: the simulator's clock panel lets 3 minutes pass."""

    def setUp(self):
        from sim.server import make_server
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.httpd = make_server(0, os.path.join(REPO, 'config', 'cabinet.dev.json'),
                                 PROFILES_JSON, self.tmp, clock=frozen_clock())
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(),
                                     {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req) as r:
            return json.load(r)

    def test_three_minutes_on_the_clock_panel_signs_out(self):
        for name in COMBOS['theo'] + ('1',):
            self.post('/api/input', {'input': name, 'pressed': True})
            state = self.post('/api/input', {'input': name, 'pressed': False})
        self.assertEqual(state['view'], 'menu')
        for _ in range(2):
            state = self.post('/api/clock', {'advance': 60})
        self.assertEqual(state['view'], 'menu')
        state = self.post('/api/clock', {'advance': 60})
        self.assertEqual(state['view'], 'signin')
        self.assertIsNone(state['session'])


if __name__ == '__main__':
    unittest.main()
