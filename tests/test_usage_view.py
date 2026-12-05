"""Arcade profiles M-9: every game played is recorded with its profile, game
and seconds, and the admin on the owner's computer shows totals and a
breakdown by profile and game (AC-19). Plays recorded before M-9 have no game
and show as unknown. With arcade-profiles.enforce off the admin shows no
usage, as before."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from arcade_profiles import usage  # noqa: E402
from arcade_profiles.profiles import load_profiles  # noqa: E402
from test_admin import AdminTest, OFF_CABINET  # noqa: E402
from test_runcommand_hooks import ONEND, ONSTART, write_exe  # noqa: E402

PROFILES = load_profiles(os.path.join(REPO, 'config', 'profiles.json'))
GALAGA, PACMAN = 0, 1          # the simulator's game list


class UsageInAdminTest(AdminTest):
    def play_game(self, index, minutes):
        """From the game list: move to the game, start it, play, exit with Coin + Start."""
        self.sim.cursor = index
        self.tap('1')
        self.assertEqual(self.sim.view, 'game', self.text())
        self.clock.advance(minutes * 60)
        self.sim.kept_playing()
        self.sim.feed('coin', True)
        self.sim.feed('start', True)
        self.sim.feed('start', False)
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.view, 'menu')

    def usage(self):
        status, state = self.call('/api/cabinet')
        self.assertEqual(status, 200, state)
        return state.get('usage')

    def by_id(self, report):
        return {p['id']: p for p in report['profiles']}

    def test_ac19_theo_galaga_twice_and_pacman_once(self):
        self.sign_in('theo')
        self.tap('1')                                  # welcome -> game list
        self.play_game(GALAGA, 12)
        self.play_game(GALAGA, 8)
        self.play_game(PACMAN, 10)

        theo = self.by_id(self.usage())['theo']
        self.assertEqual((theo['plays'], theo['seconds']), (3, 1800))
        self.assertEqual([(g['title'], g['plays'], g['seconds']) for g in theo['games']],
                         [('Galaga', 2, 1200), ('Pac-Man', 1, 600)])

    def test_totals_across_profiles_and_every_profile_listed(self):
        self.sign_in('theo')
        self.tap('1')
        self.play_game(GALAGA, 10)
        self.sign_in('matt')
        self.tap('1')
        self.play_game(GALAGA, 5)
        self.play_game(PACMAN, 5)

        report = self.usage()
        self.assertEqual(report['total'], {'plays': 3, 'seconds': 1200})
        self.assertEqual([p['id'] for p in report['profiles']], ['matt', 'theo', 'john', 'guest'])
        john = self.by_id(report)['john']
        self.assertEqual((john['plays'], john['seconds'], john['games']), (0, 0, []))
        self.assertEqual([(g['title'], g['plays'], g['seconds']) for g in report['games']],
                         [('Galaga', 2, 900), ('Pac-Man', 1, 300)])

    def test_a_game_running_now_counts_its_time_so_far(self):
        self.sign_in('theo')
        self.tap('1')
        self.sim.cursor = GALAGA
        self.tap('1')
        self.clock.advance(4 * 60)
        self.sim.kept_playing()
        self.sim.state()                               # the heartbeat records the time so far
        theo = self.by_id(self.usage())['theo']
        self.assertEqual((theo['plays'], theo['seconds']), (1, 240))

    def test_plays_from_before_m9_show_as_unknown(self):
        with open(os.path.join(self.dir, usage.FILE), 'w') as f:
            json.dump({'since': 1764200000, 'open': None,
                       'plays': [{'profile': 'theo', 'start': 1764200100, 'seconds': 900.0}]}, f)
        theo = self.by_id(self.usage())['theo']
        self.assertEqual([(g['game'], g['title'], g['plays'], g['seconds']) for g in theo['games']],
                         [(None, 'Unknown game', 1, 900)])

    def test_a_removed_profile_keeps_its_plays_under_its_old_id(self):
        self.sign_in('john')
        self.tap('1')
        self.play_game(PACMAN, 6)
        profiles = self.call('/api/cabinet')[1]['profiles']
        profiles['profiles'] = [p for p in profiles['profiles'] if p['id'] != 'john']
        self.assertEqual(self.call('/api/profiles', {'profiles': profiles})[0], 200)
        john = self.by_id(self.usage())['john']
        self.assertEqual((john['name'], john['removed'], john['plays']), ('john', True, 1))


class UsageFlagOffTest(AdminTest):
    cabinet_config = OFF_CABINET

    def test_flag_off_the_admin_shows_no_usage_and_nothing_is_recorded(self):
        self.sim.cursor = GALAGA
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')
        self.clock.advance(600)
        self.sim.kept_playing()
        self.sim.feed('coin', True)
        self.sim.feed('start', True)
        status, state = self.call('/api/cabinet')
        self.assertEqual(status, 200, state)
        self.assertNotIn('usage', state)
        self.assertFalse(os.path.exists(os.path.join(self.dir, usage.FILE)))


class ReportTest(unittest.TestCase):
    def test_games_sorted_by_time_and_removed_profiles_last(self):
        plays = [{'profile': 'theo', 'start': 1, 'seconds': 60.0, 'game': 'nes/zelda', 'title': 'Zelda'},
                 {'profile': 'gone', 'start': 2, 'seconds': 30.0, 'game': 'nes/zelda', 'title': 'Zelda'},
                 {'profile': 'theo', 'start': 3, 'seconds': 120.4, 'game': 'snes/mario', 'title': 'Mario'}]
        report = usage.report({'since': 0, 'plays': plays, 'open': None}, PROFILES)
        ids = [p['id'] for p in report['profiles']]
        self.assertEqual(ids, ['matt', 'theo', 'john', 'guest', 'gone'])
        theo = report['profiles'][1]
        self.assertEqual([g['title'] for g in theo['games']], ['Mario', 'Zelda'])
        self.assertEqual(theo['seconds'], 180)
        self.assertEqual(report['total'], {'plays': 3, 'seconds': 210})


class GameOfTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        # game_of also reads ~/.emulationstation/gamelists; on the cabinet
        # (make test-pi) that is the owner's real one, which names galaga.zip
        # "Galaga (Namco rev. B)". Keep the tests off it.
        home = mock.patch.dict(os.environ, {'HOME': self.tmp})
        home.start()
        self.addCleanup(home.stop)

    def test_a_mame_rom_with_a_known_score_is_named_from_hiscores(self):
        self.assertEqual(usage.game_of('mame-libretro', '/home/pi/RetroPie/roms/mame-libretro/galaga.zip'),
                         ('mame-libretro/galaga', 'Galaga'))

    def test_the_gamelist_name_wins_over_the_file_name(self):
        roms = os.path.join(self.tmp, 'megadrive')
        os.makedirs(roms)
        with open(os.path.join(roms, 'gamelist.xml'), 'w') as f:
            f.write('<?xml version="1.0"?><gameList><game><path>./Aladdin (USA).md</path>'
                    '<name>Disney\'s Aladdin</name></game></gameList>')
        self.assertEqual(usage.game_of('megadrive', os.path.join(roms, 'Aladdin (USA).md')),
                         ('megadrive/Aladdin (USA)', "Disney's Aladdin"))

    def test_otherwise_the_file_name_without_its_extension(self):
        self.assertEqual(usage.game_of('ports', '/home/pi/RetroPie/roms/ports/LBreakout2.sh'),
                         ('ports/LBreakout2', 'LBreakout2'))

    def test_no_rom_given_is_unknown(self):
        self.assertEqual(usage.game_of(None, None), (None, None))


class HookRecordsTheGameTest(unittest.TestCase):
    """On the cabinet, runcommand passes the start hook the system and the rom."""

    def test_enforced_game_is_recorded_with_its_game(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        state = os.path.join(tmp, 'state')
        os.makedirs(state)
        with open(os.path.join(state, 'session.json'), 'w') as f:
            json.dump({'profile': 'matt'}, f)
        runcommand = os.path.join(tmp, 'runcommand.sh')
        write_exe(runcommand, '#!/bin/bash\nbash "%s" nes lr-fceumm "%s" cmd\nbash "%s"\n'
                              % (ONSTART, '/home/pi/RetroPie/roms/nes/Legend of Zelda.nes', ONEND))
        env = dict(os.environ, PI_ARCADE_DIR=REPO, PI_ARCADE_STATE_DIR=state,
                   ARCADE_PROFILES_ENFORCED='1')
        result = subprocess.run([runcommand], env=env, timeout=30,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        with open(os.path.join(state, usage.FILE)) as f:
            plays = json.load(f)['plays']
        self.assertEqual([(p['profile'], p['game'], p['title']) for p in plays],
                         [('matt', 'nes/Legend of Zelda', 'Legend of Zelda')])


if __name__ == '__main__':
    unittest.main()
