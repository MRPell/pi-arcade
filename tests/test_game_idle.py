"""A game left running: after 5 minutes with no button it is quit, the player
is signed out, and the idle time is not counted against the profile.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest

REPO = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.dirname(__file__))

from arcade_profiles import gate_console, usage  # noqa: E402
from arcade_profiles.idle import GAME_IDLE_SECONDS  # noqa: E402
from arcade_profiles.pad import EV_KEY, PadDecoder  # noqa: E402
from test_idle_signout import SimTestBase  # noqa: E402


class SimGameIdleTest(SimTestBase):
    def play(self, pid='theo'):
        self.boot()
        self.sign_in(pid)
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')

    def counted(self):
        return usage.read(self.state_dir)['plays'][-1]['seconds']

    def test_five_minutes(self):
        self.assertEqual(GAME_IDLE_SECONDS, 300.0)

    def test_a_game_left_idle_is_quit_and_the_player_signed_out(self):
        self.play()
        self.assertEqual(self.wait(299)['view'], 'game')
        state = self.wait(1)
        self.assertEqual(state['view'], 'signin')
        self.assertIsNone(state['session'])

    def test_the_idle_time_is_not_counted(self):
        self.play()
        self.wait(200)
        self.tap('2')                       # last button, 200 s in
        self.wait(300)
        self.assertEqual(self.counted(), 200)

    def test_however_late_it_is_noticed_only_the_time_played_counts(self):
        self.play('matt')                   # the owner has no limit to stop it
        self.wait(100)
        self.tap('2')
        self.wait(21 * 3600)
        self.assertEqual(self.counted(), 100)

    def test_buttons_keep_the_game_running(self):
        self.play()
        for _ in range(4):
            self.wait(299)
            self.tap('2')
        self.assertEqual(self.sim.view, 'game')

    def test_flag_off_a_game_is_left_running(self):
        self.boot(enforce=False)
        self.tap('1')
        self.assertEqual(self.wait(3600)['view'], 'game')


class FakePad:
    """The panel's pad: an evdev device, faked at that boundary with a pipe."""

    def __init__(self):
        self._read, self._write = os.pipe()
        self._events = []

    def press(self):
        class Event:
            type, code, value = EV_KEY, 304, 1
        self._events.append(Event())
        os.write(self._write, b'x')

    def fileno(self):
        return self._read

    def read(self):
        os.read(self._read, 100)
        events, self._events = self._events, []
        return events

    def close(self):
        os.close(self._read)
        os.close(self._write)


class GuardIdleTest(unittest.TestCase):
    """The cabinet's guard, watching the pad beside a running game."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        os.environ['PI_ARCADE_STATE_DIR'] = self.dir
        self.addCleanup(os.environ.pop, 'PI_ARCADE_STATE_DIR')
        self.pad = FakePad()
        self.addCleanup(self.pad.close)
        self.stopped = []

    def guard(self, started_ago):
        mono = time.monotonic() - started_ago
        with usage.locked(self.dir) as ledger:
            ledger.start('matt', time.time() - started_ago, mono, runcommand=4321)
        decoder = PadDecoder({304: '1'}, 0, 1)
        gate_console.guard(mono, open_pad=lambda wait: (self.pad, decoder), stop=self.stopped.append)
        return usage.read(self.dir)['open']

    def test_a_game_with_no_button_for_five_minutes_is_stopped_uncounted(self):
        game = self.guard(started_ago=GAME_IDLE_SECONDS + 1)
        self.assertEqual(self.stopped, [4321])
        self.assertEqual((game['ended'], game['seconds']), ('idle', 0))

    def test_the_end_hook_signs_an_idle_player_out(self):
        with open(os.path.join(self.dir, 'session.json'), 'w') as f:
            json.dump({'profile': 'matt'}, f)
        self.guard(started_ago=GAME_IDLE_SECONDS + 1)
        gate_console.end()
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'session.json')))
        self.assertEqual(usage.read(self.dir)['plays'][-1]['seconds'], 0)


if __name__ == '__main__':
    unittest.main()
