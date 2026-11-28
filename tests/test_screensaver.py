"""Screen saver with scores and guide (arcade-profiles M-8, AC-18).

The screen saver started from the EmulationStation home page (Coin there:
"launch screensaver") shows the high scores, naming who holds each, and the
cabinet guide (docs/cabinet-guide/guide.html), cycling: every high score, then
the next guide page (Q-6). Any button returns to the menu. With
arcade-profiles.enforce off the screen saver dims the screen as before.
"""

import datetime as dt
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from arcade_profiles import guide, preflight, screensaver, settings  # noqa: E402
from arcade_profiles.profiles import load_profiles  # noqa: E402
from sim.cabinet_sim import CabinetSim, SimClock  # noqa: E402

PROFILES_JSON = os.path.join(REPO, 'config', 'profiles.json')
COMBOS = {p.id: p.combo for p in load_profiles(PROFILES_JSON)}
FRI_4PM = dt.datetime(2026, 11, 27, 16, 0)
INPUTS = ('up', 'down', 'left', 'right', '1', '2', '3', '4', '5', '6', 'coin', 'start')
FOOTER = 'Press any button to return to the menu'
SCORE_ROWS = [
    {'game': 'galaga', 'title': 'Galaga', 'score': 2000, 'holder': 'john', 'holder_name': 'John'},
    {'game': 'pacman', 'title': 'Pac-Man', 'score': 300, 'holder': 'theo', 'holder_name': 'Theo'},
]


class GuideTest(unittest.TestCase):
    """The guide pages come from the printable cabinet guide itself."""

    @classmethod
    def setUpClass(cls):
        cls.pages = guide.load_pages()

    def page(self, heading):
        found = [p for p in self.pages if p['heading'] == heading]
        self.assertEqual(len(found), 1, [p['heading'] for p in self.pages])
        return found[0]

    def test_every_part_of_the_printed_guide_has_a_page(self):
        sections = {p['section'] for p in self.pages}
        self.assertEqual(sections, {'What should I play?', 'How to play', 'Game moves'})
        headings = [p['heading'] for p in self.pages]
        for heading in ('Never played? Start with these', 'High Score Showdown', 'Long Journeys',
                        'The panel', 'Hold Coin and press…', 'Arcade games',
                        'Arcade', 'NES', 'PlayStation', 'Ports'):
            self.assertIn(heading, headings)

    def test_a_game_list_page(self):
        page = self.page('High Score Showdown')
        text = '\n'.join(page['lines'])
        self.assertIn('3–10 MIN', text)
        self.assertIn('One life, one number.', text)
        self.assertRegex(text, r'\* Pac-Man +ARC')
        self.assertRegex(text, r'Galaga +ARC NES')
        self.assertIn('Saves only stick if you quit with Coin + Start.', text)

    def test_the_hotkeys_page(self):
        text = '\n'.join(self.page('Hold Coin and press…')['lines'])
        self.assertRegex(text, r'Coin \+ Start +Quit the game \(and save your progress\)')
        self.assertRegex(text, r'Coin \+ R +Save state')

    def test_the_panel_table_keeps_its_columns(self):
        lines = self.page('The panel')['lines']
        row = next(line for line in lines if line.startswith('Y  '))
        self.assertRegex(row, r'^Y +Fire / main action +A +Square$')

    def test_a_game_moves_page(self):
        text = '\n'.join(self.page('Arcade')['lines'])
        self.assertIn('Donkey Kong: Y jump', text)
        self.assertIn('Street Fighter II: Punches Y X L · kicks B A R (light → heavy)', text)

    def test_every_page_fits_the_cabinet_screen(self):
        # The TV shows 120 x 33 characters in the cabinet's console font; a
        # page keeps to 72 x 26 so it also reads on a smaller screen.
        for page in self.pages:
            self.assertLessEqual(len(page['lines']), 26, page['heading'])
            for line in page['lines']:
                self.assertLessEqual(len(line), 72, line)

    def test_only_characters_the_console_font_has(self):
        for page in self.pages:
            for line in page['lines'] + [page['heading'], page['section']]:
                self.assertNotIn('★', line)
                self.assertNotIn('α', line)

    def test_a_missing_guide_gives_no_pages(self):
        self.assertEqual(guide.load_pages('/nonexistent/guide.html'), [])


class RotationTest(unittest.TestCase):
    GUIDE = [{'section': 'How to play', 'heading': 'Page %d' % i, 'lines': ['line %d' % i]}
             for i in range(3)]

    def at(self, seconds, rows=SCORE_ROWS, pages=GUIDE):
        return screensaver.screen(seconds, rows, pages)

    def test_every_high_score_then_the_next_guide_page(self):
        first = self.at(0)
        self.assertEqual(first['title'], 'High scores')
        self.assertEqual(first['lines'][:3], ['Galaga', '2,000', 'Held by John'])
        self.assertEqual(self.at(4.9)['lines'][0], 'Galaga')
        self.assertEqual(self.at(5)['lines'][:3], ['Pac-Man', '300', 'Held by Theo'])
        g = self.at(10)
        self.assertEqual(g['kind'], 'guide')
        self.assertEqual(g['title'], 'Cabinet guide: How to play')
        self.assertEqual(g['lines'][0], 'Page 0')
        self.assertEqual(self.at(19.9)['lines'][0], 'Page 0')
        self.assertEqual(self.at(20)['lines'][0], 'Galaga')      # scores again
        self.assertEqual(self.at(30)['lines'][0], 'Page 1')      # then the next page
        self.assertEqual(self.at(50)['lines'][0], 'Page 2')
        self.assertEqual(self.at(70)['lines'][0], 'Page 0')

    def test_every_card_says_how_to_leave(self):
        for t in (0, 5, 10):
            self.assertEqual(self.at(t)['lines'][-1], FOOTER)

    def test_a_score_no_profile_holds(self):
        rows = [dict(SCORE_ROWS[0], holder=None, holder_name=None)]
        self.assertEqual(self.at(0, rows)['lines'][2], 'Held by no profile')

    def test_no_high_scores_yet_shows_the_guide(self):
        self.assertEqual([self.at(t, [])['lines'][0] for t in (0, 10, 20)],
                         ['Page 0', 'Page 1', 'Page 2'])

    def test_no_guide_shows_the_scores(self):
        self.assertEqual([self.at(t, pages=[])['lines'][0] for t in (0, 5, 10)],
                         ['Galaga', 'Pac-Man', 'Galaga'])

    def test_nothing_to_show_still_says_how_to_leave(self):
        s = self.at(0, [], [])
        self.assertEqual(s['lines'][-1], FOOTER)


class DismissTest(unittest.TestCase):
    """The cabinet's helper shows the saver while EmulationStation's is on and
    leaves at the first button pressed after it started."""

    def test_shows_while_emulationstation_says_so(self):
        s = screensaver.Watch()
        self.assertFalse(s.update(None))
        self.assertTrue(s.update(100.0))
        self.assertFalse(s.update(None))

    def test_a_press_after_it_started_dismisses_it(self):
        s = screensaver.Watch()
        s.update(100.0)
        self.assertTrue(s.press(100.5))
        self.assertFalse(s.update(100.0))

    def test_the_press_that_launched_it_does_not(self):
        # Coin on the home page launches it; that press is read after the start.
        s = screensaver.Watch()
        s.update(100.0)
        self.assertFalse(s.press(99.9))
        self.assertTrue(s.update(100.0))

    def test_started_again_after_it_stopped(self):
        s = screensaver.Watch()
        s.update(100.0)
        s.press(101.0)
        s.update(None)
        self.assertTrue(s.update(200.0))

    def test_rotation_restarts_each_time(self):
        s = screensaver.Watch()
        s.update(100.0, now=7.0)
        self.assertEqual(s.elapsed(9.0), 2.0)
        s.update(None, now=10.0)
        s.update(200.0, now=50.0)
        self.assertEqual(s.elapsed(50.0), 0.0)


def frozen_clock():
    return SimClock(wall=FRI_4PM.timestamp(), mono_source=lambda: 0.0)


class SimScreenSaverTest(unittest.TestCase):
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
        self.tap('1')
        self.assertEqual(self.sim.view, 'menu')

    def score(self, game_index, presses):
        """Play the game at game_index in the list and score with Button 2."""
        self.sim.cursor = game_index
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')
        self.tap(*['2'] * presses)
        self.sim.feed('coin', True)
        self.tap('start')
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.view, 'menu')

    def switch_to(self, pid):
        self.sim.feed('coin', True)
        self.clock.advance(2.0)
        self.sim.tick()
        self.sim.feed('coin', False)
        self.sign_in(pid)

    def home(self):
        self.tap('2')                      # back from the game list
        self.assertEqual(self.sim.view, 'home')

    def test_ac18_scores_with_holders_and_the_guide_any_button_returns(self):
        self.boot()
        self.sign_in('theo')
        self.score(1, 1)                   # Pac-Man 1,000 by Theo
        self.switch_to('john')
        self.score(0, 3)                   # Galaga 3,000 by John
        self.home()
        self.tap('coin')                   # "launch screensaver" on the home page
        state = self.sim.state()
        self.assertEqual(state['view'], 'saver')
        self.assertEqual(state['screen']['lines'][:3], ['Galaga', '3,000', 'Held by John'])
        self.clock.advance(5)
        self.assertEqual(self.sim.state()['screen']['lines'][:3], ['Pac-Man', '1,000', 'Held by Theo'])
        self.clock.advance(5)
        state = self.sim.state()
        self.assertEqual(state['screen']['kind'], 'guide')
        self.assertEqual(state['screen']['title'], 'Cabinet guide: What should I play?')
        self.assertNotIn('who', state)
        for name in INPUTS:
            self.assertEqual(self.sim.view, 'saver')
            self.tap(name)
            self.assertEqual(self.sim.state()['view'], 'home', name)
            self.tap('coin')

    def test_the_button_that_returns_does_nothing_else(self):
        self.boot()
        self.sign_in('theo')
        self.home()
        self.tap('coin')
        self.tap('1')                      # would open the game list on the home page
        self.assertEqual(self.sim.view, 'home')
        self.tap('coin')
        self.tap('start')                  # would open the main menu
        self.assertEqual(self.sim.view, 'home')

    def test_coin_on_the_game_list_does_not_launch_it(self):
        self.boot()
        self.sign_in('theo')
        self.tap('coin')
        self.assertEqual(self.sim.view, 'menu')

    def test_holding_coin_on_the_home_page_still_switches_player(self):
        self.boot()
        self.sign_in('theo')
        self.home()
        self.sim.feed('coin', True)
        self.assertEqual(self.sim.view, 'saver')
        self.clock.advance(2.0)
        state = self.sim.state()
        self.assertEqual(state['view'], 'signin')
        self.assertTrue(state['switching'])
        self.sim.feed('coin', False)
        self.tap(*COMBOS['john'])
        self.tap('1')
        self.assertEqual(self.sim.view, 'home')

    def test_home_page_shows_who_is_playing(self):
        self.boot()
        self.sign_in('theo')
        self.home()
        state = self.sim.state()
        self.assertEqual(state['who'][0], 'Signed in: Theo')
        self.tap('1')
        self.assertEqual(self.sim.view, 'menu')

    def test_flag_off_the_screen_saver_dims_as_before(self):
        self.boot(enforce=False)
        self.home()
        self.tap('coin')
        state = self.sim.state()
        self.assertEqual(state['view'], 'dim')
        self.assertNotIn('screen', state)
        self.clock.advance(30)
        self.assertEqual(self.sim.state()['view'], 'dim')
        self.tap('down')
        self.assertEqual(self.sim.view, 'home')


def write_exe(path, body):
    with open(path, 'w') as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class EventScriptTest(unittest.TestCase):
    """EmulationStation runs scripts/es-screensaver-*.sh when its screen saver
    starts and stops (install.sh links them into its scripts folders)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state = os.path.join(self.tmp, 'state')
        self.env = dict(os.environ, PI_ARCADE_DIR=REPO, PI_ARCADE_STATE_DIR=self.state)
        self.env.pop('ARCADE_PROFILES_ENFORCED', None)
        self.marker = os.path.join(self.state, screensaver.MARKER)

    def fire(self, event, **env):
        script = os.path.join(REPO, 'scripts', 'es-screensaver-%s.sh' % event)
        result = subprocess.run(['bash', script], env=dict(self.env, **env), timeout=10,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_under_profiles_start_and_stop_tell_the_helper(self):
        self.fire('start', ARCADE_PROFILES_ENFORCED='1')
        self.assertTrue(os.path.exists(self.marker))
        self.fire('stop', ARCADE_PROFILES_ENFORCED='1')
        self.assertFalse(os.path.exists(self.marker))

    def test_flag_off_they_do_nothing(self):
        self.fire('start')
        self.assertFalse(os.path.exists(self.state))
        os.makedirs(self.state)
        open(self.marker, 'w').close()
        self.fire('stop')
        self.assertTrue(os.path.exists(self.marker))


class SessionClearsMarkerTest(unittest.TestCase):
    def test_a_saver_left_from_before_is_not_shown_on_a_new_emulationstation(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        state = os.path.join(tmp, 'state')
        os.mkdir(state)
        repo = os.path.join(tmp, 'repo')
        shutil.copytree(os.path.join(REPO, 'src'), os.path.join(repo, 'src'))
        shutil.copytree(os.path.join(REPO, 'config'), os.path.join(repo, 'config'))
        pkg = os.path.join(repo, 'src', 'arcade_profiles')
        write_exe(os.path.join(pkg, 'signin_console.py'), 'import sys\nsys.exit(0)\n')
        write_exe(os.path.join(pkg, 'hud.py'), 'import time\ntime.sleep(60)\n')
        bindir = os.path.join(tmp, 'bin')
        os.mkdir(bindir)
        marker = os.path.join(state, screensaver.MARKER)
        calls = os.path.join(tmp, 'calls')
        write_exe(os.path.join(bindir, 'emulationstation'),
                  '#!/bin/bash\n[[ -e "%s" ]] && echo marker >> "%s" || echo none >> "%s"\n'
                  'echo \'{"arcade-profiles.enforce": false}\' > "%s/cabinet.json"\nexit 0\n'
                  % (marker, calls, calls, state))
        with open(os.path.join(state, 'cabinet.json'), 'w') as f:
            json.dump({'arcade-profiles.enforce': True}, f)
        open(marker, 'w').close()
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ['PATH'],
                   PI_ARCADE_DIR=repo, PI_ARCADE_STATE_DIR=state,
                   PI_ARCADE_CABINET_CONFIG=os.path.join(repo, 'config', 'cabinet.json'))
        subprocess.run(['bash', os.path.join(REPO, 'scripts', 'arcade-session.sh')], env=env,
                       timeout=30, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with open(calls) as f:
            self.assertEqual(f.read().split(), ['none'])


class PreflightSaverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def link(self):
        for event, script in preflight.SAVER_SCRIPTS:
            d = os.path.join(self.tmp, 'emulationstation', 'scripts', event)
            os.makedirs(d, exist_ok=True)
            os.symlink(os.path.join(REPO, 'scripts', script), os.path.join(d, 'arcade-profiles.sh'))

    def test_linked(self):
        self.link()
        self.assertEqual(preflight._saver(self.tmp, REPO)[0], preflight.OK)

    def test_not_linked_says_to_run_the_installer(self):
        status, detail = preflight._saver(self.tmp, REPO)
        self.assertEqual(status, preflight.FAIL)
        self.assertIn('make install', detail)


if __name__ == '__main__':
    unittest.main()
