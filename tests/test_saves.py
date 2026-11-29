"""Saves per profile (arcade-profiles M-11, AC-21): each profile's in-game
saves and save states are its own; the owner keeps the saves already on the
cabinet; with the flag off games save where they always have.

The cabinet tests run the real runcommand hooks around a stand-in RetroArch
that, like the real one, saves to savefile_directory / savestate_directory
from the config runcommand appends (last line wins), else beside the ROM."""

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

from arcade_profiles import saves  # noqa: E402
from arcade_profiles.profiles import Profile  # noqa: E402

SCRIPTS = os.path.join(REPO, 'scripts')
POKEMON = 'Pokemon - Emerald Version (USA).gba'

# Stand-in RetroArch: `retroarch ROM CFG ACTION [VALUE]`. ACTION is
# save (in-game save), state (save state), load (print the in-game save the
# game starts from), loadstate (print the save state).
FAKE_RETROARCH = r'''
import os, sys
rom, cfg, action = sys.argv[1:4]
conf = {}
if os.path.exists(cfg):
    for line in open(cfg):
        if '=' in line:
            k, v = line.split('=', 1)
            conf[k.strip()] = v.strip().strip('"')
content = os.path.dirname(rom)
stem = os.path.splitext(os.path.basename(rom))[0]
srm = os.path.join(conf.get('savefile_directory', content), stem + '.srm')
state = os.path.join(conf.get('savestate_directory', content), stem + '.state')
if action == 'save':
    open(srm, 'w').write(sys.argv[4])
elif action == 'state':
    open(state, 'w').write(sys.argv[4])
elif action == 'load':
    print(open(srm).read() if os.path.exists(srm) else 'NEW GAME')
elif action == 'loadstate':
    print(open(state).read() if os.path.exists(state) else 'NO STATE')
'''

# Stand-in runcommand.sh, in RetroPie's order: onstart, write the config it
# appends (fresh each game), onlaunch, the emulator, onend.
FAKE_RUNCOMMAND = r'''#!/bin/bash
SYSTEM="$1"; EMULATOR="$2"; ROM="$3"; shift 3
bash "{scripts}/runcommand-onstart.sh" "$SYSTEM" "$EMULATOR" "$ROM" cmd || exit 1
rm -f "$ARCADE_PROFILES_RETROARCH_APPEND"
echo 'video_fullscreen = "true"' > "$ARCADE_PROFILES_RETROARCH_APPEND"
bash "{scripts}/runcommand-onlaunch.sh" "$SYSTEM" "$EMULATOR" "$ROM" cmd
"{python}" "{fake}" "$ROM" "$ARCADE_PROFILES_RETROARCH_APPEND" "$@"
bash "{scripts}/runcommand-onend.sh" "$SYSTEM" "$EMULATOR" "$ROM" cmd
'''

ALL_DAY = {'hours': {'weekdays': '00:00-23:59', 'weekends': '00:00-23:59'},
           'time': {'minutes': 600, 'per': 'day', 'rollover': False}}


def write_exe(path, body):
    with open(path, 'w') as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class CabinetSavesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state = os.path.join(self.tmp, 'state')
        os.makedirs(self.state)
        self.roms = os.path.join(self.tmp, 'roms')
        for system in ('gba', 'mame-libretro'):
            os.makedirs(os.path.join(self.roms, system))
        open(os.path.join(self.roms, 'gba', POKEMON), 'w').close()
        bindir = os.path.join(self.tmp, 'bin')
        os.mkdir(bindir)
        # The clock is set from the network, so Theo's hours can apply.
        write_exe(os.path.join(bindir, 'timedatectl'), '#!/bin/sh\necho yes\n')
        fake = os.path.join(self.tmp, 'retroarch.py')
        with open(fake, 'w') as f:
            f.write(FAKE_RETROARCH)
        self.runcommand = os.path.join(self.tmp, 'runcommand.sh')
        write_exe(self.runcommand, FAKE_RUNCOMMAND.format(scripts=SCRIPTS, python=sys.executable,
                                                          fake=fake))
        self.home = os.path.join(self.tmp, 'home')
        os.makedirs(os.path.join(self.home, '.lgames'))
        self.env = dict(os.environ, PI_ARCADE_DIR=REPO, PI_ARCADE_STATE_DIR=self.state,
                        HOME=self.home, PATH=bindir + os.pathsep + os.environ['PATH'],
                        ARCADE_PROFILES_RETROARCH_APPEND=os.path.join(self.tmp, 'retroarch.cfg'))
        self.env.pop('ARCADE_PROFILES_ENFORCED', None)
        with open(os.path.join(REPO, 'config', 'profiles.json')) as f:
            profiles = json.load(f)
        for p in profiles['profiles']:
            if p['role'] != 'owner':
                p['limits'] = ALL_DAY
        with open(os.path.join(self.state, 'profiles.json'), 'w') as f:
            json.dump(profiles, f)

    def sign_in(self, pid):
        with open(os.path.join(self.state, 'session.json'), 'w') as f:
            json.dump({'profile': pid}, f)

    def play(self, *action, system='gba', emulator='lr-mgba', rom=POKEMON, enforced=True):
        env = dict(self.env)
        if enforced:
            env['ARCADE_PROFILES_ENFORCED'] = '1'
        result = subprocess.run([self.runcommand, system, emulator,
                                 os.path.join(self.roms, system, rom)] + list(action),
                                env=env, timeout=60, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return result.stdout.decode().strip()

    def test_ac21_each_profile_starts_from_its_own_save_and_leaves_the_others_alone(self):
        self.sign_in('matt')
        self.play('save', 'matt: 5 badges')
        self.play('state', 'matt: in Lavaridge')
        # Matt signs out; Theo signs in and plays the same game.
        self.sign_in('theo')
        self.assertEqual(self.play('load'), 'NEW GAME')
        self.assertEqual(self.play('loadstate'), 'NO STATE')
        self.play('save', 'theo: 1 badge')
        self.play('state', 'theo: in Petalburg')
        self.assertEqual(self.play('load'), 'theo: 1 badge')
        self.assertEqual(self.play('loadstate'), 'theo: in Petalburg')
        # Matt again: as he left them.
        self.sign_in('matt')
        self.assertEqual(self.play('load'), 'matt: 5 badges')
        self.assertEqual(self.play('loadstate'), 'matt: in Lavaridge')

    def test_saves_made_before_profiles_belong_to_the_owner(self):
        with open(os.path.join(self.roms, 'gba', 'Pokemon - Emerald Version (USA).srm'), 'w') as f:
            f.write('from before profiles')
        self.sign_in('john')
        self.assertEqual(self.play('load'), 'NEW GAME')
        self.sign_in('matt')
        self.assertEqual(self.play('load'), 'from before profiles')

    def test_the_owner_saves_beside_the_rom_as_before(self):
        self.sign_in('matt')
        self.play('save', 'x')
        self.assertTrue(os.path.exists(os.path.join(self.roms, 'gba',
                                                    'Pokemon - Emerald Version (USA).srm')))
        with open(self.env['ARCADE_PROFILES_RETROARCH_APPEND']) as f:
            self.assertEqual(f.read(), 'video_fullscreen = "true"\n')

    def test_flag_off_every_game_saves_beside_the_rom_as_before(self):
        self.sign_in('theo')      # a session left over makes no difference
        self.play('save', 'flag off', enforced=False)
        with open(self.env['ARCADE_PROFILES_RETROARCH_APPEND']) as f:
            self.assertEqual(f.read(), 'video_fullscreen = "true"\n')
        with open(os.path.join(self.roms, 'gba', 'Pokemon - Emerald Version (USA).srm')) as f:
            self.assertEqual(f.read(), 'flag off')
        self.assertFalse(os.path.exists(os.path.join(self.state, 'saves')))

    def test_arcade_high_score_tables_stay_shared_but_save_states_are_per_profile(self):
        open(os.path.join(self.roms, 'mame-libretro', 'galaga.zip'), 'w').close()
        arcade = dict(system='mame-libretro', emulator='lr-mame2003', rom='galaga.zip')
        self.sign_in('matt')
        self.play('state', 'matt stage 3', **arcade)
        self.sign_in('theo')
        self.play('save', 'hi table', **arcade)
        self.assertEqual(self.play('loadstate', **arcade), 'NO STATE')
        self.play('state', 'theo stage 1', **arcade)
        # The in-game save (where lr-mame2003 keeps mame2003/hi) is still beside the ROM.
        self.assertTrue(os.path.exists(os.path.join(self.roms, 'mame-libretro', 'galaga.srm')))
        self.sign_in('matt')
        self.assertEqual(self.play('loadstate', **arcade), 'matt stage 3')

    def test_lbreakout2_resume_last_game_is_per_profile(self):
        lgames = os.path.join(self.home, '.lgames')
        resume = os.path.join(lgames, 'lbr2_save_0')
        with open(resume, 'w') as f:
            f.write('matt level 9')
        with open(os.path.join(lgames, 'lbreakout2.conf'), 'w') as f:
            f.write('settings')
        port = dict(system='lbreakout2', emulator='lbreakout2', rom='')
        seen = os.path.join(self.tmp, 'seen')
        # The port "game": note the resume file it finds, then leave one of its own.
        with open(os.path.join(self.tmp, 'retroarch.py'), 'w') as f:
            f.write('import os, sys\np = %r\nopen(%r, "w").write(open(p).read() if os.path.exists(p) '
                    'else "none")\nif len(sys.argv) > 4: open(p, "w").write(sys.argv[4])\n'
                    % (resume, seen))

        def play(*value):
            self.play('game', *value, **port)
            with open(seen) as f:
                return f.read()
        self.sign_in('theo')
        self.assertEqual(play('theo level 2'), 'none')
        with open(resume) as f:
            self.assertEqual(f.read(), 'matt level 9')       # back for the owner afterwards
        self.assertEqual(play(), 'theo level 2')
        self.sign_in('matt')
        self.assertEqual(play(), 'matt level 9')
        with open(os.path.join(lgames, 'lbreakout2.conf')) as f:
            self.assertEqual(f.read(), 'settings')            # settings are not saves

    def test_after_a_power_cut_mid_game_the_owners_port_save_comes_back_at_boot(self):
        lgames = os.path.join(self.home, '.lgames')
        resume = os.path.join(lgames, 'lbr2_save_0')
        with open(resume, 'w') as f:
            f.write('matt level 9')
        theo = Profile('theo', 'Theo', 'player', ('1',), None)
        old_home = os.environ.get('HOME')
        os.environ['HOME'] = self.home
        self.addCleanup(os.environ.__setitem__, 'HOME', old_home)
        saves.swap_in(theo, 'lbreakout2', self.state)
        with open(resume, 'w') as f:
            f.write('theo level 4')                            # then the power goes
        # Boot: arcade-session.sh, flag off, before EmulationStation starts.
        bindir = os.path.join(self.tmp, 'bin')
        write_exe(os.path.join(bindir, 'emulationstation'), '#!/bin/sh\nexit 0\n')
        subprocess.run(['bash', os.path.join(SCRIPTS, 'arcade-session.sh')], timeout=30,
                       env=dict(self.env, PI_ARCADE_CABINET_CONFIG=os.path.join(
                           REPO, 'config', 'cabinet.json')))
        with open(resume) as f:
            self.assertEqual(f.read(), 'matt level 9')
        with open(os.path.join(self.state, 'saves', 'theo', 'lbreakout2', 'lbr2_save_0')) as f:
            self.assertEqual(f.read(), 'theo level 4')


class SimSavesTest(unittest.TestCase):
    """AC-21 walked in the simulator (make sim): Pokemon Emerald's in-game save
    and save state, placed by the same arcade_profiles.saves as the cabinet."""

    def setUp(self):
        sys.path.insert(0, REPO)
        from tests.test_cabinet_sim import COMBOS, cabinet, frozen_clock
        self.combos = COMBOS
        self.state_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state_dir)
        self.clock = frozen_clock()
        self.boot = lambda enforce: cabinet(self.state_dir, enforce, self.clock)

    def tap(self, *names):
        for n in names:
            self.sim.feed(n, True)
            self.sim.feed(n, False)

    def chord(self, *names):
        for n in names:
            self.sim.feed(n, True)
        for n in reversed(names):
            self.sim.feed(n, False)

    def sign_in(self, pid):
        self.tap(*self.combos[pid])
        self.assertEqual(self.sim.view, 'welcome')
        self.tap('1')
        self.assertEqual(self.sim.view, 'menu')

    def switch_player(self):
        self.sim.feed('coin', True)
        self.clock.advance(2.0)
        self.sim.state()
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.view, 'signin')

    def start_pokemon(self):
        from sim.cabinet_sim import GAMES
        while GAMES[self.sim.cursor][0] != 'Pokemon Emerald':
            self.tap('down')
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')
        return self.sim.state()['game']['saves']

    def badges(self):
        return self.sim.state()['game']['saves']['badges']

    def test_ac21_theo_starts_from_his_own_save_and_matts_is_as_he_left_it(self):
        self.sim = self.boot(True)
        self.sign_in('matt')
        self.assertEqual(self.start_pokemon()['message'], 'New game: no save')
        self.tap('1', '1', '1', '1', '1')
        self.tap('5')                               # in-game save: 5 badges
        self.tap('1')
        self.chord('coin', '6')                     # save state: 6 badges
        self.chord('coin', 'start')
        self.switch_player()                        # Matt signs out
        self.sign_in('theo')
        self.assertEqual(self.start_pokemon(), {'badges': 0, 'message': 'New game: no save',
                                               'unit': 'badges', 'in_game': True})
        self.chord('coin', '3')
        self.assertEqual(self.sim.state()['game']['saves']['message'], 'No save state')
        self.tap('1')
        self.tap('5')                               # Theo saves: 1 badge
        self.chord('coin', '6')
        self.chord('coin', 'start')
        paths = {f['path']: f['badges'] for f in self.sim.state()['saves']}
        self.assertEqual(paths, {
            'roms/gba/Pokemon - Emerald Version (USA).srm': 5,
            'roms/gba/Pokemon - Emerald Version (USA).state': 6,
            'saves/theo/gba/Pokemon - Emerald Version (USA).srm': 1,
            'saves/theo/gba/Pokemon - Emerald Version (USA).state': 1})
        self.switch_player()
        self.sign_in('matt')
        self.assertEqual(self.start_pokemon()['message'], 'Continued from the save: 5 badges')
        self.chord('coin', '3')
        self.assertEqual(self.badges(), 6)

    def test_flag_off_everyone_saves_beside_the_rom_as_before(self):
        self.sim = self.boot(False)
        self.assertEqual(self.sim.view, 'menu')
        self.start_pokemon()
        self.tap('1', '1', '5')
        self.chord('coin', 'start')
        self.assertEqual([f['path'] for f in self.sim.state()['saves']],
                         ['roms/gba/Pokemon - Emerald Version (USA).srm'])


class SaveDirsTest(unittest.TestCase):
    owner = Profile('matt', 'Matt', 'owner', ('1',), None)
    theo = Profile('theo', 'Theo', 'player', ('2',), None)
    guest = Profile('guest', 'Guest', 'guest', ('start',), None)
    rom = '/home/pi/RetroPie/roms/snes/Zelda.sfc'

    def test_owner_and_nobody_save_beside_the_rom(self):
        for profile in (self.owner, None):
            self.assertEqual(saves.save_dirs(profile, 'snes', 'lr-snes9x2010', self.rom, '/s'),
                             ('/home/pi/RetroPie/roms/snes',) * 2)
            self.assertEqual(saves.retroarch_lines(profile, 'snes', 'lr-snes9x2010', self.rom, '/s'), [])

    def test_every_other_profile_saves_in_its_own_folder_per_system(self):
        self.assertEqual(saves.save_dirs(self.theo, 'snes', 'lr-snes9x2010', self.rom, '/s'),
                         ('/s/saves/theo/snes',) * 2)
        self.assertEqual(saves.save_dirs(self.guest, 'snes', 'lr-snes9x2010', self.rom, '/s'),
                         ('/s/saves/guest/snes',) * 2)

    def test_emulators_outside_retroarch_get_no_config(self):
        self.assertEqual(saves.retroarch_lines(self.theo, 'n64', 'mupen64plus-auto', self.rom, '/s'), [])


if __name__ == '__main__':
    unittest.main()
