"""Arcade profiles M-12: the switch screen no longer flashes (AC-22, F-6), no
signed-in readout during a game and the bar flush to the top (AC-23, F-7,
Q-8), and a Mega Drive save state made with Coin + Button 6 exists for the
profile and loads again (AC-24, F-8).

Causes, found on the cabinet (2026-11-28):
  - F-7 and F-8: the hud told a game was running by a process named
    runcommand.sh, but RetroPie's runcommand.sh starts with
    #!/usr/bin/env bash, so its process is named "bash". The hud never saw a
    game: it kept the bar over every game, and Coin held 2 seconds (or 3
    minutes with no press) in a game brought the sign-in screen up over it
    with the pad grabbed, so RetroArch got no Coin + Button 6 and saved no
    state.
  - F-6: each redraw of the overlay took the old picture off the screen in
    one display update and put the new one on in the next, so for a frame
    EmulationStation showed through; the switch screen redraws several times
    as it comes up and goes away.
  - The bar's gap above it: RetroPie's overscan_scale=1 with overscan on
    insets every layer, EmulationStation and games too, 48 pixels from the
    TV's edges; the bar is at the top of that picture (preflight's screen
    edge line).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from arcade_profiles import hud, overlay, preflight  # noqa: E402
from arcade_profiles.profiles import load_profiles  # noqa: E402
from arcade_profiles.signin import SignIn  # noqa: E402

PROFILES = load_profiles(os.path.join(REPO, 'config', 'profiles.json'))
RUNCOMMAND = '/opt/retropie/supplementary/runcommand/runcommand.sh'


class FakeProc:
    """A stand-in /proc: one directory per process with its comm and cmdline."""

    def __init__(self, test):
        self.root = tempfile.mkdtemp()
        test.addCleanup(shutil.rmtree, self.root)
        self.pids = 100

    def add(self, comm, *argv):
        self.pids += 1
        d = os.path.join(self.root, str(self.pids))
        os.makedirs(d)
        with open(os.path.join(d, 'comm'), 'w') as f:
            f.write(comm + '\n')
        with open(os.path.join(d, 'cmdline'), 'wb') as f:
            f.write(b''.join(a.encode() + b'\0' for a in argv))
        return self


class GameRunningTest(unittest.TestCase):
    """AC-23: the hud must know a game is running to hide the bar, and to
    leave Coin to the game (AC-24)."""

    def everyday(self):
        return (FakeProc(self)
                .add('bash', 'bash', '/opt/retropie/configs/all/autostart.sh')
                .add('emulationstatio', '/opt/retropie/supplementary/emulationstation/emulationstation')
                .add('python3', 'python3', '-m', 'arcade_profiles.hud'))

    def test_a_game_started_by_emulationstation_is_seen(self):
        # What EmulationStation runs for a Mega Drive game, as the cabinet's
        # ps shows it: the script's #!/usr/bin/env bash names the process bash.
        proc = self.everyday().add('bash', 'bash', RUNCOMMAND, '0', '_SYS_', 'megadrive',
                                   '/home/pi/RetroPie/roms/megadrive/Aladdin (USA).zip')
        self.assertTrue(hud.game_running(proc.root))

    def test_runcommand_run_directly_is_seen(self):
        proc = self.everyday().add('runcommand.sh', RUNCOMMAND, '0', '_SYS_', 'nes', 'x.nes')
        self.assertTrue(hud.game_running(proc.root))

    def test_the_menu_is_not_a_game(self):
        self.assertFalse(hud.game_running(self.everyday().root))

    def test_a_shell_that_only_mentions_runcommand_is_not_a_game(self):
        proc = self.everyday().add('bash', 'bash', '-c', 'while pgrep -x runcommand.sh; do sleep 1; done')
        self.assertFalse(hud.game_running(proc.root))

    def test_a_process_gone_while_looking_is_skipped(self):
        proc = self.everyday()
        os.makedirs(os.path.join(proc.root, '999'))      # no cmdline: it exited
        self.assertFalse(hud.game_running(proc.root))

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'needs Linux /proc (make test-pi)')
    def test_a_real_env_bash_script_named_runcommand_is_seen(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        script = os.path.join(d, 'runcommand.sh')
        with open(script, 'w') as f:
            f.write('#!/usr/bin/env bash\nsleep 5\n')
        os.chmod(script, 0o755)
        p = subprocess.Popen([script, '0', '_SYS_', 'megadrive', 'Aladdin (USA).zip'])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        deadline = time.monotonic() + 3
        while not hud.game_running() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(hud.game_running())


class FakeDispmanx:
    """libbcm_host's dispmanx calls, recording what each display update leaves on screen."""

    def __init__(self):
        self.on_screen = {}       # element -> resource
        self.resources = set()
        self.frames = []          # what was on screen after each submitted update
        self._next = 1
        self._pending = None

    def _handle(self):
        self._next += 1
        return self._next

    def bcm_host_init(self):
        pass

    def graphics_get_display_size(self, display, w, h):
        w._obj.value, h._obj.value = 1920, 1080
        return 0

    def vc_dispmanx_display_open(self, n):
        return 7

    def vc_dispmanx_display_close(self, display):
        pass

    def vc_dispmanx_resource_create(self, kind, width, height, handle):
        r = self._handle()
        self.resources.add(r)
        return r

    def vc_dispmanx_resource_write_data(self, resource, kind, pitch, buf, rect):
        assert resource in self.resources

    def vc_dispmanx_resource_delete(self, resource):
        assert resource not in self.on_screen.values(), 'deleted a picture still on screen'
        self.resources.remove(resource)

    def vc_dispmanx_update_start(self, priority):
        self._pending = dict(self.on_screen)
        return 1

    def vc_dispmanx_element_add(self, update, display, layer, dst, resource, src, protect,
                                alpha, clamp, transform):
        e = self._handle()
        self._pending[e] = resource
        return e

    def vc_dispmanx_element_remove(self, update, element):
        del self._pending[element]

    def vc_dispmanx_element_change_source(self, update, element, resource):
        self._pending[element] = resource

    def vc_dispmanx_update_submit_sync(self, update):
        self.on_screen = self._pending
        self.frames.append(dict(self.on_screen))


class SwitchScreenFlashTest(unittest.TestCase):
    """AC-22: the switch screen comes up, follows the combo and goes away
    without a frame where the layer is missing (EmulationStation showing
    through is the flash)."""

    def setUp(self):
        self.bcm = FakeDispmanx()
        self.layer = overlay.Layer(bcm=self.bcm)
        font = overlay.Font(16, 32, [[(False,) * 16] * 32] * 256, {})
        self.screen = hud.Screen(self.layer, font)

    def test_redraws_never_leave_the_screen_without_the_layer(self):
        self.screen.bar('Signed in: Theo')
        signin = SignIn(PROFILES, 0.0, switching=True)
        self.screen.full(signin.screen())                       # switch screen comes up
        for entered in range(1, 4):                              # a combo is entered
            self.screen.full(dict(signin.screen(), entered=entered))
        self.screen.full(dict(signin.screen(), view='welcome', title='Signed in: John', lines=[]))
        self.screen.bar('Signed in: John')                      # and goes away to the bar
        self.assertTrue(self.bcm.frames)
        for frame in self.bcm.frames:
            self.assertEqual(len(frame), 1, 'a frame with %d overlay pictures' % len(frame))
        # Every old picture was let go; only the one on screen is held.
        self.assertEqual(self.bcm.resources, set(self.bcm.on_screen.values()))

    def test_the_same_switch_screen_is_drawn_once(self):
        signin = SignIn(PROFILES, 0.0, switching=True)
        self.screen.full(signin.screen())
        self.screen.full(signin.screen())        # the sign-in loop's first draw
        self.assertEqual(len(self.bcm.frames), 1)

    def test_hide_takes_it_off_and_frees_it(self):
        self.screen.bar('Signed in: Theo')
        self.screen.hide()
        self.assertEqual(self.bcm.on_screen, {})
        self.assertEqual(self.bcm.resources, set())

    def test_the_bar_is_on_the_top_edge_of_the_picture(self):
        shown = []
        self.layer.show = lambda image, x, y, w, h: shown.append((x, y, w, h))
        self.screen.bar('Signed in: Theo')
        self.assertEqual(shown[0][:2], (0, 0))
        self.assertEqual(shown[0][2], 1920)


class ScreenEdgeTest(unittest.TestCase):
    """Q-8: where the bar sits on the TV, said by make preflight (read-only)."""

    def test_overscan_scaled_layers_say_the_border_and_the_fix(self):
        # The cabinet's own settings (vcgencmd get_config, 2026-11-28).
        status, detail = preflight._screen_edge(
            {'disable_overscan': '0', 'overscan_scale': '1', 'overscan_top': '0'})
        self.assertEqual(status, preflight.INFO)
        self.assertIn('48 pixels', detail)
        self.assertIn('disable_overscan=1', detail)

    def test_no_overscan_is_flush(self):
        for display in ({'disable_overscan': '1', 'overscan_scale': '1'},
                        {'disable_overscan': '0', 'overscan_scale': '0'}):
            self.assertEqual(preflight._screen_edge(display)[0], preflight.OK)


class SimMegaDriveSaveStateTest(unittest.TestCase):
    """AC-24 walked in the simulator (make sim): Aladdin's save state."""

    def setUp(self):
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

    def start_aladdin(self):
        from sim.cabinet_sim import GAMES
        while GAMES[self.sim.cursor][0] != 'Aladdin':
            self.tap('down')
        self.tap('1')
        self.assertEqual(self.sim.view, 'game')
        return self.sim.state()['game']['saves']

    def saves(self):
        return {f['path']: f['badges'] for f in self.sim.state()['saves']}

    def test_ac24_theos_state_is_saved_for_him_and_loads_again(self):
        self.sim = self.boot(True)
        self.tap(*self.combos['theo'])
        self.tap('1')
        self.assertEqual(self.start_aladdin()['message'], 'New game')
        self.tap('1', '1')                       # two levels cleared
        self.sim.feed('coin', True)              # Coin held a while before Button 6
        self.clock.advance(2.5)
        self.sim.state()
        self.tap('6')
        self.sim.feed('coin', False)
        self.assertEqual(self.sim.state()['view'], 'game')
        self.assertEqual(self.sim.state()['game']['saves']['message'], 'State saved: 2 levels')
        self.assertEqual(self.saves(), {'saves/theo/megadrive/Aladdin (USA).state': 2})
        self.chord('coin', 'start')              # quit
        self.start_aladdin()                     # come back
        self.chord('coin', '3')
        state = self.sim.state()['game']['saves']
        self.assertEqual((state['badges'], state['message']), (2, 'State loaded: 2 levels'))

    def test_button_5_is_no_save_in_aladdin(self):
        self.sim = self.boot(True)
        self.tap(*self.combos['theo'])
        self.tap('1')
        self.start_aladdin()
        self.tap('1', '5')
        self.assertEqual(self.saves(), {})

    def test_flag_off_the_state_is_beside_the_rom_as_before(self):
        self.sim = self.boot(False)
        self.start_aladdin()
        self.tap('1')
        self.chord('coin', '6')
        self.assertEqual(self.saves(), {'roms/megadrive/Aladdin (USA).state': 1})


if __name__ == '__main__':
    unittest.main()
