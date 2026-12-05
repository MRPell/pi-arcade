"""Arcade profiles M-4: an idle cabinet rotates through every game's high score
and names the profile that holds each (AC-5); the owner changes who holds a
score from their computer and the rotating screen follows (AC-6); nothing at
the cabinet can change it (MH-1); with the flag off nothing changes (MH-4).

Walked in the simulator, which runs the real high-score code against the
hiscore saves its stand-in games write, and through the runcommand hooks the
Pi runs."""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from admin import server as admin  # noqa: E402
from arcade_profiles import scores, settings  # noqa: E402
from arcade_profiles.profiles import load_profiles  # noqa: E402
from sim import cabinet_sim  # noqa: E402
from sim.cabinet_sim import CabinetSim, SimClock  # noqa: E402
from sim.server import fresh_cabinet  # noqa: E402

PROFILES_JSON = os.path.join(REPO, 'config', 'profiles.json')
DEV_CABINET = os.path.join(REPO, 'config', 'cabinet.dev.json')
OFF_CABINET = os.path.join(REPO, 'config', 'cabinet.json')
PROFILES = load_profiles(PROFILES_JSON)
GAMES = scores.load_games()
SAT_10AM = dt.datetime(2026, 11, 28, 10, 0)
INPUTS = ('up', 'down', 'left', 'right', '1', '2', '3', '4', '5', '6', 'coin', 'start')
TITLES = [title for title, _ in cabinet_sim.GAMES]


class HiscoreFileTest(unittest.TestCase):
    def test_the_simulators_games_read_back_the_score_they_save(self):
        for game in (GAMES[rom] for _, rom in cabinet_sim.GAMES if rom):
            for score in (0, 7650, 123450):
                if score >= 10 ** (game.length * (2 if game.encoding == 'bcd-le' else 1)):
                    continue
                self.assertEqual(scores.decode(game, scores.encode(game, score)), score, game.rom)

    def test_factory_saves(self):
        # Donkey Kong ships with 7,650 at the top, saved as BCD 50 76 00.
        dkong = GAMES['dkong']
        self.assertEqual(scores.decode(dkong, b'\0' * 170 + bytes([0x50, 0x76, 0x00])), 7650)
        # Galaga's top score as screen digits, lowest first, blank 0x24: 20000.
        galaga = GAMES['galaga']
        self.assertEqual(scores.decode(galaga, b'\0' * 45 + bytes([0, 0, 0, 0, 2, 0x24])), 20000)

    def test_unreadable_saves_are_skipped(self):
        pacman = GAMES['pacman']
        self.assertIsNone(scores.decode(pacman, b'\x01'))              # too short
        self.assertIsNone(scores.decode(pacman, bytes([0xAB, 0, 0, 0])))  # not BCD

    def test_encode_keeps_the_rest_of_the_save(self):
        dkong = GAMES['dkong']
        data = bytes(range(200))
        out = scores.encode(dkong, 12300, data)
        self.assertEqual(len(out), 200)
        written = {i for start in (29, 63, 97, 131, 165, 170) for i in range(start, start + 3)}
        self.assertEqual([i for i in range(200) if out[i] != data[i] and i not in written], [])


FIXTURES = os.path.join(REPO, 'tests', 'fixtures', 'mame2003-hi')
SAVES = os.path.join(REPO, 'tests', 'fixtures', 'cabinet-saves')


class CabinetSavesTest(unittest.TestCase):
    """M-5: the saves lr-mame2003 wrote on the real cabinet, copied from its
    roms/mame-libretro/mame2003/hi folder. Their tables' first entries (9,350,
    25,720, 7,650 and 800) are the top scores config/hiscores.json must find."""

    def test_real_cabinet_saves_decode_to_their_top_scores(self):
        tops = {rom: scores.read_top(GAMES[rom], FIXTURES)
                for rom in ('pacman', 'galaga', 'dkong', 'invaders')}
        self.assertEqual(tops, {'pacman': 9350, 'galaga': 25720, 'dkong': 7650, 'invaders': 800})

    def test_every_listed_game_decodes_from_the_cabinets_saves(self):
        hi = os.path.join(SAVES, 'mame2003', 'hi')
        ports = os.path.join(SAVES, 'ports')
        tops = {rom: scores.read_top(game, ports if os.path.isabs(game.file) else hi)
                for rom, game in GAMES.items()}
        self.assertEqual(tops, {
            'pacman': 11710, 'galaga': 27590, 'dkong': 11400, 'invaders': 1110,
            '1942': 43210, 'centiped': 16543, 'digdug': 10790, 'frogger': 8350,
            'mario': 12000, 'joust': 23310, 'qbert': 4200, 'sf2': 339304,
            'mslug': 217099, 'mslug2': 462479, 'mslugx': 487935, 'mslug3': 180649,
            'lbreakout2': 300000,
            'spacecadet': None,                         # no ball has scored yet
            'thps2-hangar': 40864, 'thps2-school2': 60000, 'thps2-marseille': 80000,
            'thps2-nyc': 100000, 'thps2-venice': 120000, 'thps2-skatestreet': 140000,
            'thps2-philadelphia': 160000, 'thps2-bullring': 180000,
            'apotris': 536})

    def test_second_and_third_places_come_from_each_games_own_table(self):
        hi = os.path.join(SAVES, 'mame2003', 'hi')
        ports = os.path.join(SAVES, 'ports')
        places = {rom: scores.read_places(game, ports if os.path.isabs(game.file) else hi)
                  for rom, game in GAMES.items()}
        self.assertEqual(places, {
            'pacman': [11710], 'invaders': [1110],           # these save one score only
            'galaga': [27590, 25720, 20000], 'dkong': [11400, 7650, 6100],
            '1942': [43210, 40000, 35000], 'centiped': [16543, 15432, 14320],
            'digdug': [10790, 10000, 10000], 'frogger': [8350, 5080, 4660],
            'mario': [12000, 9000, 8000], 'joust': [23310, 22917, 22552],
            'qbert': [4200, 4100, 3000], 'sf2': [339304, 50000, 45000],
            'mslug': [217099, 139297, 107400], 'mslug2': [462479, 199701, 107400],
            'mslugx': [487935, 241932, 216149], 'mslug3': [180649, 109187, 107400],
            'lbreakout2': [300000, 200000, 150000], 'spacecadet': [],
            'thps2-hangar': [40864, 40000, 35000], 'thps2-school2': [60000, 55000, 50000],
            'thps2-marseille': [80000, 75000, 70000], 'thps2-nyc': [100000, 95000, 90000],
            'thps2-venice': [120000, 115000, 110000],
            'thps2-skatestreet': [140000, 135000, 130000],
            'thps2-philadelphia': [160000, 155000, 150000],
            'thps2-bullring': [180000, 175000, 170000],
            'apotris': [536, 182]})                      # played on the Pi's lr-mgba

    def test_the_best_of_every_profiles_memory_card_counts(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        ports = os.path.join(tmp, 'ports')
        shutil.copytree(os.path.join(SAVES, 'ports'), ports)
        game = GAMES['thps2-hangar']
        self.assertEqual(scores.read_top(game, ports), 40864)          # the owner's card
        os.remove(os.path.join(ports, os.path.basename(game.file)))
        self.assertEqual(scores.read_top(game, ports), 40000)          # John's

    def test_a_gba_profiles_own_save_counts_beside_the_owners(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        game = GAMES['apotris']
        theirs = os.path.join(tmp, 'saves', 'john', 'gba')
        os.makedirs(theirs)
        shutil.copy(os.path.join(SAVES, 'ports', 'Apotris.srm'), theirs)
        self.assertEqual(scores.read_places(game, tmp), [536, 182])     # the owner has none yet
        with open(os.path.join(tmp, 'Apotris.srm'), 'wb') as f:
            f.write(bytes(game.offset) + (900).to_bytes(4, 'little') + bytes(80))
        self.assertEqual(scores.read_places(game, tmp), [900, 536, 182])

    def test_an_apotris_save_with_no_blitz_game_shows_no_row(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        hi = os.path.join(tmp, 'hi')
        os.makedirs(hi)
        with open(os.path.join(hi, 'Apotris.srm'), 'wb') as f:
            f.write(bytes(32768))
        scores.sync(tmp, None, 0, {'apotris': GAMES['apotris']}, hi)
        self.assertEqual(scores.rows(tmp, PROFILES, GAMES), [])

    def test_space_cadet_pinballs_best_score(self):
        ini = b'[Pinball][Settings]\n0.Name=A\n0.Score=1250000\n1.Score=-999\n'
        self.assertEqual(scores.decode(GAMES['spacecadet'], ini), 1250000)

    def test_a_score_that_counts_continues_says_how_many(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        scores.sync(tmp, None, 0, GAMES, os.path.join(SAVES, 'mame2003', 'hi'))
        board = {r['game']: r for r in scores.rows(tmp, PROFILES, GAMES)}
        self.assertEqual(board['mslugx']['continues'], 5)
        self.assertNotIn('continues', board['pacman'])

    def test_the_cabinet_reads_where_its_mame_cores_save(self):
        # RetroArch on the cabinet has no savefile_directory, so each MAME core
        # saves beside the roms: lr-mame2003 (the cabinet's default) and
        # lr-mame2003-plus (picked per game in the runcommand menu).
        env = os.environ.pop('PI_ARCADE_HISCORE_DIR', None)
        if env is not None:
            self.addCleanup(os.environ.__setitem__, 'PI_ARCADE_HISCORE_DIR', env)
        self.assertEqual(scores.hi_dirs(), [
            '/home/pi/RetroPie/roms/mame-libretro/mame2003/hi',
            '/home/pi/RetroPie/roms/mame-libretro/mame2003-plus/hi'])

    def test_the_save_a_game_wrote_last_wins_across_cores(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        old, new = os.path.join(tmp, 'mame2003'), os.path.join(tmp, 'mame2003-plus')
        for d, score, when in ((old, 9350, 1000), (new, 12000, 2000)):
            os.makedirs(d)
            path = os.path.join(d, GAMES['pacman'].file)
            with open(path, 'wb') as f:
                f.write(scores.encode(GAMES['pacman'], score))
            os.utime(path, (when, when))
        os.environ['PI_ARCADE_HISCORE_DIR'] = os.pathsep.join([old, new])
        self.addCleanup(os.environ.pop, 'PI_ARCADE_HISCORE_DIR')
        self.assertEqual(scores.read_top(GAMES['pacman']), 12000)
        os.utime(os.path.join(old, GAMES['pacman'].file), (3000, 3000))
        self.assertEqual(scores.read_top(GAMES['pacman']), 9350)
        self.assertIsNone(scores.read_top(GAMES['galaga']))     # never played: no save


class BoardTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.hi = os.path.join(self.dir, 'hi')
        os.makedirs(self.hi)

    def save(self, rom, score):
        game = GAMES[rom]
        with open(os.path.join(self.hi, game.file), 'wb') as f:
            f.write(scores.encode(game, score))

    def sync(self, holder):
        return scores.sync(self.dir, holder, 0, GAMES, self.hi)

    def test_a_new_top_score_goes_to_who_played_and_an_unchanged_one_stays(self):
        self.save('pacman', 1000)
        self.assertEqual(self.sync(None), ['pacman'])      # before a game: set before profiles
        self.save('pacman', 2500)
        self.save('galaga', 3000)
        self.assertEqual(sorted(self.sync('theo')), ['galaga', 'pacman'])
        self.assertEqual(self.sync('john'), [])
        board = {r['game']: r for r in scores.rows(self.dir, PROFILES, GAMES)}
        self.assertEqual((board['pacman']['score'], board['pacman']['holder_name']), (2500, 'Theo'))
        self.assertEqual(board['galaga']['holder'], 'theo')

    def places(self, rom, place):
        found = {r['game']: r for r in scores.rows(self.dir, PROFILES, GAMES, place)}
        return (found[rom]['score'], found[rom]['holder']) if rom in found else None

    def add(self, rom, score):
        """The game entering score in the table it already saved."""
        game = GAMES[rom]
        path = os.path.join(self.hi, game.file)
        data = b''
        if os.path.exists(path):
            with open(path, 'rb') as f:
                data = f.read()
        with open(path, 'wb') as f:
            f.write(scores.encode(game, score, data))

    def test_a_beaten_score_moves_down_a_place_with_its_holder(self):
        self.add('galaga', 1000)
        self.sync(None)
        for holder, score in (('theo', 2000), ('john', 3000), ('matt', 2500)):
            self.add('galaga', score)
            self.sync(holder)
        self.assertEqual([self.places('galaga', n) for n in (1, 2, 3)],
                         [(3000, 'john'), (2500, 'matt'), (2000, 'theo')])

    def test_places_first_read_from_a_board_that_had_only_the_top_hold_no_profile(self):
        self.add('galaga', 1000)
        self.add('galaga', 2000)
        with open(os.path.join(self.dir, scores.FILE), 'w') as f:
            json.dump({'games': {'galaga': {'score': 2000, 'holder': 'john', 'set_at': 5}}}, f)
        self.sync('theo')
        self.assertEqual([self.places('galaga', n) for n in (1, 2)], [(2000, 'john'), (1000, None)])

    def test_owner_assigns_a_lower_place(self):
        self.add('galaga', 1000)
        self.add('galaga', 2000)
        self.sync(None)
        scores.assign(self.dir, {'galaga#2': 'theo'}, PROFILES)
        self.assertEqual([self.places('galaga', n) for n in (1, 2)], [(2000, None), (1000, 'theo')])
        with self.assertRaises(scores.ScoreError):
            scores.assign(self.dir, {'galaga#3': 'theo'}, PROFILES)      # no third score

    def test_owner_reassigns_all_or_nothing(self):
        self.save('pacman', 1000)
        self.save('galaga', 2000)
        self.sync('theo')
        with self.assertRaises(scores.ScoreError):
            scores.assign(self.dir, {'pacman': 'john', 'galaga': 'nobody'}, PROFILES)
        with self.assertRaises(scores.ScoreError):
            scores.assign(self.dir, {'frogger': 'john'}, PROFILES)
        self.assertEqual({r['holder'] for r in scores.rows(self.dir, PROFILES, GAMES)}, {'theo'})
        scores.assign(self.dir, {'pacman': 'john', 'galaga': None}, PROFILES)
        board = {r['game']: r['holder'] for r in scores.rows(self.dir, PROFILES, GAMES)}
        self.assertEqual(board, {'pacman': 'john', 'galaga': None})

    def test_a_removed_profiles_score_shows_no_profile(self):
        self.save('pacman', 1000)
        self.sync('theo')
        rest = [p for p in PROFILES if p.id != 'theo']
        self.assertIsNone(scores.rows(self.dir, rest, GAMES)[0]['holder_name'])


class TableTest(unittest.TestCase):
    @staticmethod
    def rows(n, **extra):
        return [dict({'game': 'g%d' % i, 'title': 'Game %02d' % i, 'score': 1000 + i,
                      'holder': None, 'holder_name': None}, **extra) for i in range(n)]

    def test_one_line_a_game_with_score_holder_and_continues(self):
        row = {'game': 'mslug', 'title': 'Metal Slug', 'score': 217099, 'holder': 'john',
               'holder_name': 'John', 'continues': 9}
        (page,) = scores.table_pages([row])
        self.assertRegex(page[0], r'^Metal Slug +217,099 +John +\+9 coins$')
        (page,) = scores.table_pages(self.rows(1))
        self.assertRegex(page[0], r'^Game 00 +1,000 +- *$')

    def test_every_score_the_cabinet_has_fits_one_screen(self):
        (page,) = scores.table_pages(self.rows(len(GAMES), continues=9, holder_name='Theo'))
        text = '\n'.join(page)
        for i in range(len(GAMES)):
            self.assertIn('Game %02d' % i, text)
        self.assertLessEqual(len(page), scores.TABLE_ROWS)
        self.assertLessEqual(max(map(len, page)), 112)
        self.assertEqual(len(set(map(len, page))), 1)       # columns stay lined up when centred

    def test_more_than_a_screenful_goes_on_pages(self):
        self.assertEqual(len(scores.table_pages(self.rows(scores.TABLE_ROWS * 2 + 1))), 2)


class AttractTest(unittest.TestCase):
    ROWS = [{'game': 'galaga', 'title': 'Galaga', 'score': 3000, 'holder': 'john', 'holder_name': 'John'},
            {'game': 'pacman', 'title': 'Pac-Man', 'score': 1200, 'holder': None, 'holder_name': None}]

    BOARDS = [('High scores', ROWS), ('2nd highest scores', ROWS[:1])]

    def test_second_places_follow_on_their_own_screen(self):
        a = scores.Attract(0.0)
        a.tick(30.0, True)
        self.assertEqual(a.screen(30.0, self.BOARDS)['title'], 'High scores')
        second = a.screen(40.0, self.BOARDS)
        self.assertEqual(second['title'], '2nd highest scores')
        self.assertRegex(second['lines'][0], r'^Galaga +3,000')
        self.assertEqual(a.screen(50.0, self.BOARDS)['title'], 'High scores')

    def test_idle_then_shows_every_score_then_any_input_wakes(self):
        a = scores.Attract(0.0)
        self.assertFalse(a.tick(29.9, True))
        self.assertTrue(a.tick(30.0, True))
        lines = a.screen(30.0, self.BOARDS[:1])['lines']
        self.assertRegex(lines[0], r'^Galaga +3,000 +John')
        self.assertRegex(lines[1], r'^Pac-Man +1,200 +-')
        self.assertEqual(lines[-1], 'Press any button to sign in')
        self.assertTrue(a.input(41.0))
        self.assertFalse(a.active)
        self.assertFalse(a.input(42.0))      # sign-in is up: inputs go to it
        self.assertFalse(a.tick(71.0, True))
        self.assertTrue(a.tick(72.0, True))

    def test_never_without_scores_or_while_a_combo_is_being_entered(self):
        a = scores.Attract(0.0)
        self.assertFalse(a.tick(100.0, False))


class SimScoresTest(unittest.TestCase):
    cabinet_config = DEV_CABINET

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        fresh_cabinet(self.dir, self.cabinet_config, PROFILES_JSON)
        self.mono = 0.0
        self.clock = SimClock(wall=SAT_10AM.timestamp(), mono_source=lambda: self.mono)
        self.sim = CabinetSim(self.dir, self.clock)

    def wait(self, seconds):
        self.mono += seconds

    def tap(self, *names):
        for n in names:
            self.sim.feed(n, True)
            self.sim.feed(n, False)

    def combo(self, pid):
        return next(p.combo for p in self.sim.profiles if p.id == pid)

    def sign_in(self, pid):
        self.assertEqual(self.sim.view, 'signin')
        self.tap(*self.combo(pid))
        self.assertEqual(self.sim.view, 'welcome')
        self.tap('1')
        self.assertEqual(self.sim.view, 'menu')

    def play(self, title, *presses):
        while TITLES[self.sim.cursor] != title:
            self.tap('down')
        self.tap('1')
        self.assertEqual(self.sim.view, 'game', self.sim.state().get('screen'))
        self.tap(*presses)
        self.sim.feed('coin', True)
        self.sim.feed('start', True)
        self.sim.feed('start', False)
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.view, 'menu')

    def quit_es(self):
        self.tap('start', '1')

    def board_shown(self):
        """{title: (score, holder)} on the idle high-score screen."""
        state = self.sim.state()
        self.assertEqual(state['view'], 'scores', state.get('screen'))
        found = (re.match(r'(\S+(?: \S+)*?) {2,}([\d,]+) {2}(\S+)', line)
                 for line in state['screen']['lines'])
        return {m.group(1): (m.group(2), m.group(3)) for m in found if m}

    def setup_scores(self):
        """Theo sets Pac-Man, John sets Galaga, the owner sets Donkey Kong."""
        self.sign_in('theo')
        self.play('Pac-Man', '1', '1', '2')           # 1,200
        self.quit_es()
        self.sign_in('john')
        self.play('Galaga', '2', '2', '2')            # 3,000
        self.quit_es()
        self.sign_in('matt')
        self.play('Donkey Kong', *['2'] * 9)          # 9,000
        self.quit_es()

    def test_ac5_idle_cabinet_shows_every_high_score_and_names_its_holder(self):
        self.setup_scores()
        self.assertEqual(self.sim.view, 'signin')
        self.wait(29)
        self.assertEqual(self.sim.state()['view'], 'signin')
        self.wait(1)
        self.assertEqual(self.board_shown(), {'Donkey Kong': ('9,000', 'Matt'),
                                              'Galaga': ('3,000', 'John'),
                                              'Pac-Man': ('1,200', 'Theo')})

    def test_ac5_a_press_brings_sign_in_back_and_is_not_part_of_a_combo(self):
        self.setup_scores()
        self.wait(30)
        self.assertEqual(self.sim.state()['view'], 'scores')
        combo = self.combo('theo')
        self.tap(combo[0])                       # wakes the screen only
        state = self.sim.state()
        self.assertEqual(state['view'], 'signin')
        self.assertEqual(state['screen']['entered'], 0)
        self.tap(*combo)
        self.assertEqual(self.sim.view, 'welcome')

    def to_game_list(self):
        if self.sim.view == 'signin':
            self.sign_in('theo')
        self.assertEqual(self.sim.view, 'menu')

    def saved(self, rom):
        with open(os.path.join(self.dir, 'hi', GAMES[rom].file), 'rb') as f:
            return scores.decode(GAMES[rom], f.read())

    def test_bg1_a_score_past_what_the_game_can_save_stops_at_its_top_and_exits(self):
        self.to_game_list()
        self.play('Space Invaders', *['2'] * 19)     # 19,000 asked of a 4-digit game; play() checks the exit
        self.assertEqual(self.saved('invaders'), 9999)

    def test_bg1_the_game_shows_the_score_it_will_save(self):
        self.to_game_list()
        while TITLES[self.sim.cursor] != 'Space Invaders':
            self.tap('down')
        self.tap('1', *['2'] * 12)
        self.assertEqual(self.sim.state()['game']['score'], 9999)

    def test_a_beaten_score_moves_to_the_new_holder_and_a_lower_one_does_not(self):
        self.setup_scores()
        self.sign_in('john')
        self.play('Pac-Man', '2', '2')           # 2,000 beats Theo's 1,200
        self.play('Galaga', '1')                 # 100 does not beat his own 3,000
        board = {r['title']: (r['score'], r['holder_name']) for r in self.sim.state()['scores']}
        self.assertEqual(board['Pac-Man'], (2000, 'John'))
        self.assertEqual(board['Galaga'], (3000, 'John'))

    def test_no_scores_yet_sign_in_stays_up(self):
        self.wait(120)
        self.assertEqual(self.sim.state()['view'], 'signin')

    def test_a_half_entered_combo_is_not_interrupted(self):
        self.setup_scores()
        self.tap(self.combo('theo')[0])
        self.wait(4)
        self.assertEqual(self.sim.state()['view'], 'signin')
        self.wait(26)        # the entry cleared after 5 s; 30 s since the last input
        self.assertEqual(self.sim.state()['view'], 'scores')


class FlagOffScoresTest(SimScoresTest):
    cabinet_config = OFF_CABINET

    def test_mh4_flag_off_no_sign_in_no_high_score_screen_and_nothing_credited(self):
        self.assertEqual(self.sim.view, 'menu')
        self.play('Pac-Man', '2')
        self.wait(600)
        self.assertEqual(self.sim.state()['view'], 'menu')
        self.assertFalse(os.path.exists(os.path.join(self.dir, scores.FILE)))

    def test_a_score_set_with_the_flag_off_holds_no_profile_once_on(self):
        self.play('Pac-Man', '2')
        settings.write({'enforce': True}, self.dir)
        self.quit_es()
        self.sign_in('theo')
        self.play('Galaga', '1')
        board = {r['title']: r['holder_name'] for r in self.sim.state()['scores']}
        self.assertEqual(board, {'Pac-Man': None, 'Galaga': 'Theo'})

    test_ac5_idle_cabinet_shows_every_high_score_and_names_its_holder = None
    test_ac5_a_press_brings_sign_in_back_and_is_not_part_of_a_combo = None
    test_a_beaten_score_moves_to_the_new_holder_and_a_lower_one_does_not = None
    test_no_scores_yet_sign_in_stays_up = None
    test_a_half_entered_combo_is_not_interrupted = None


class AdminScoresTest(SimScoresTest):
    def setUp(self):
        super().setUp()
        self.httpd = admin.make_server(0, admin.sim_cabinet(self.dir))
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data,
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode())

    def board_file(self):
        with open(os.path.join(self.dir, scores.FILE), 'rb') as f:
            return f.read()

    def test_ac6_owner_changes_who_holds_a_score_and_the_rotating_screen_follows(self):
        self.setup_scores()
        status, state = self.call('/api/cabinet')
        self.assertEqual(status, 200, state)
        self.assertIn({'game': 'pacman', 'title': 'Pac-Man', 'score': 1200,
                       'holder': 'theo', 'holder_name': 'Theo'}, state['scores'])
        self.wait(30)
        self.assertEqual(self.board_shown()['Pac-Man'], ('1,200', 'Theo'))
        # The rotation is up while the owner makes the change.
        status, state = self.call('/api/scores', {'game': 'pacman', 'holder': 'john'})
        self.assertEqual(status, 200, state)
        self.assertEqual(self.board_shown()['Pac-Man'], ('1,200', 'John'))

    def test_ac6_a_score_with_no_profile_is_given_one(self):
        self.play_with_flag_off_first()
        status, state = self.call('/api/scores', {'game': 'pacman', 'holder': 'theo'})
        self.assertEqual(status, 200, state)
        self.wait(30)
        self.assertEqual(self.board_shown()['Pac-Man'], ('2,000', 'Theo'))
        status, state = self.call('/api/scores', {'game': 'pacman', 'holder': None})
        self.assertEqual(status, 200, state)
        self.assertEqual(self.board_shown()['Pac-Man'], ('2,000', '-'))

    def play_with_flag_off_first(self):
        hi = os.path.join(self.dir, 'hi')
        os.makedirs(hi, exist_ok=True)
        with open(os.path.join(hi, GAMES['pacman'].file), 'wb') as f:
            f.write(scores.encode(GAMES['pacman'], 2000))   # set before profiles
        self.sign_in('theo')
        self.play('Galaga', '1')                            # the game-start check notes it
        self.quit_es()
        board = {r['game']: r['holder'] for r in self.call('/api/cabinet')[1]['scores']}
        self.assertIsNone(board['pacman'])

    def test_bad_score_changes_are_refused_and_change_nothing(self):
        self.setup_scores()
        before = self.board_file()
        for body in ({'game': 'pacman', 'holder': 'nobody'}, {'game': 'frogger', 'holder': 'theo'},
                     {'game': 'pacman', 'holder': 3}, {'holder': 'theo'}):
            status, answer = self.call('/api/scores', body)
            self.assertIn(status, (400, 502), body)
            self.assertIn('error', answer)
        self.assertEqual(self.board_file(), before)

    def test_mh1_no_control_at_the_cabinet_changes_who_holds_a_score(self):
        self.setup_scores()
        before = scores.read_board(self.dir)['games']
        self.wait(30)
        for view in ('scores', 'signin'):
            for n in INPUTS:
                self.tap(n)
                self.sim.feed('coin', True)
                self.tap(n)
                self.sim.feed('coin', False)
            self.wait(30)
        # Every input on every screen, games included (a game played may set a
        # new score of its own); none of the scores already there changed hands.
        after = scores.read_board(self.dir)['games']
        self.assertEqual({rom: after[rom] for rom in before}, before)


class GuestNameTest(unittest.TestCase):
    """A score a guest holds can carry the guest's own name, given in the admin."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.hi = os.path.join(self.dir, 'hi')
        os.makedirs(self.hi)
        self.profiles = settings.load_profiles(self.dir)
        self.set_score(500)

    def set_score(self, score, holder='guest'):
        path = os.path.join(self.hi, GAMES['dkong'].file)
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except FileNotFoundError:
            data = b''
        with open(path, 'wb') as f:
            f.write(scores.encode(GAMES['dkong'], score, data))
        scores.sync(self.dir, holder, 0, GAMES, self.hi)

    def change(self, **body):
        settings.write(settings.score_change(dict(body, game='dkong')), self.dir)

    def row(self, place=1):
        return scores.rows(self.dir, self.profiles, GAMES, place)[0]

    def test_the_name_shows_in_place_of_guest(self):
        self.change(holder='guest', name=' Sam ')
        row = self.row()
        self.assertEqual((row['holder'], row['holder_name'], row['guest_name']), ('guest', 'Sam', 'Sam'))
        self.assertIn('Sam', scores.table_pages([row])[0][0])

    def test_the_name_stays_with_its_score_down_a_place(self):
        self.change(holder='guest', name='Sam')
        self.set_score(900, 'theo')
        self.assertEqual(self.row()['holder_name'], 'Theo')
        self.assertEqual(self.row(2)['holder_name'], 'Sam')

    def test_a_new_guest_score_has_no_name_yet(self):
        self.change(holder='guest', name='Sam')
        self.set_score(900)
        self.assertEqual(self.row()['holder_name'], 'Guest')
        self.assertNotIn('guest_name', self.row())

    def test_an_empty_name_or_another_holder_drops_it(self):
        for body in ({'holder': 'guest', 'name': ''}, {'holder': 'guest'}, {'holder': 'theo'}):
            self.change(holder='guest', name='Sam')
            self.change(**body)
            self.assertNotIn('guest_name', self.row(), body)

    def test_only_a_guest_score_takes_a_name_of_up_to_eight_characters(self):
        for body in ({'holder': 'theo', 'name': 'Sam'}, {'holder': None, 'name': 'Sam'},
                     {'holder': 'guest', 'name': 'Bartholomew'}, {'holder': 'guest', 'name': 7}):
            with self.assertRaises(settings.SettingsError, msg=body):
                self.change(**body)
        self.assertEqual(self.row()['holder_name'], 'Guest')


class HookScoresTest(unittest.TestCase):
    """The runcommand hooks on the Pi read the hiscore saves and credit them."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state = os.path.join(self.tmp, 'state')
        self.hi = os.path.join(self.tmp, 'hi')
        os.makedirs(self.hi)
        os.makedirs(self.state)
        self.env = dict(os.environ, PI_ARCADE_DIR=REPO, PI_ARCADE_STATE_DIR=self.state,
                        PI_ARCADE_HISCORE_DIR=self.hi, PYTHONPATH=os.path.join(REPO, 'src'))
        self.env.pop('ARCADE_PROFILES_ENFORCED', None)

    def save(self, rom, score):
        with open(os.path.join(self.hi, GAMES[rom].file), 'wb') as f:
            f.write(scores.encode(GAMES[rom], score))

    def gate(self, *args):
        return subprocess.run([sys.executable, '-m', 'arcade_profiles.gate_console'] + list(args),
                              env=self.env, timeout=30, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_start_and_end_credit_a_new_top_score_to_who_played(self):
        self.save('dkong', 7650)                     # the factory score
        with open(os.path.join(self.state, 'session.json'), 'w') as f:
            json.dump({'profile': 'matt'}, f)
        result = self.gate('start', str(os.getpid()))
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.save('dkong', 12300)                    # the game saved a new top score on exit
        result = self.gate('end')
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        board = scores.read_board(self.state)['games']
        self.assertEqual((board['dkong']['score'], board['dkong']['holder']), (12300, 'matt'))

    def test_settings_command_reassigns_on_the_cabinet(self):
        self.save('pacman', 500)
        scores.sync(self.state, 'theo', 0, GAMES, self.hi)
        result = subprocess.run([sys.executable, '-m', 'arcade_profiles.settings', 'write'],
                                input=json.dumps({'scores': {'pacman': 'john'}}).encode(),
                                env=self.env, timeout=30, stdout=subprocess.PIPE)
        self.assertEqual(result.returncode, 0)
        shown = json.loads(result.stdout.decode())
        self.assertEqual(shown['scores'][0]['holder_name'], 'John')


if __name__ == '__main__':
    unittest.main()
