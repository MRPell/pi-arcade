"""A stand-in for the cabinet's boot flow, for walking arcade profiles without
the Pi: the real sign-in logic (arcade_profiles.signin) and the real play
rules (arcade_profiles.play) in front of a simplified EmulationStation and game.

It follows scripts/arcade-session.sh and the runcommand hooks: flag off, boot
straight to EmulationStation, games start with no checks, and quitting it
drops to the console, as before profiles. Flag on, sign-in first; starting a
game is checked against the signed-in profile's hours and time left, a game
is stopped when its time runs out, and quitting EmulationStation returns to
sign-in.

The flag and the profiles are read from the cabinet's settings in state_dir
(arcade_profiles.settings), which the admin on the owner's computer writes
(make admin-sim): the flag each time EmulationStation quits, the profiles on
every screen, as on the cabinet.

The stand-in games score points (Button 1: 100, Button 2: 1,000) and, like
the cabinet's MAME core, save their score table to a hiscore file in state_dir/hi
when they exit; the real high-score code (arcade_profiles.scores) reads it
from there. An idle sign-in screen rotates through the high scores.

Holding Coin for 2 seconds on the EmulationStation menu (or the welcome screen)
switches player: the sign-in screen comes up over EmulationStation, which keeps
running underneath, as the cabinet's arcade_profiles.hud does. The menu shows
who is signed in and their time left, as the cabinet's bar over it does.

Button 2 on the game list goes back to EmulationStation's home page, where
Coin launches its screen saver ("launch screensaver"). With the flag on it
shows the high scores and the cabinet guide, as the cabinet's
arcade_profiles.hud draws over EmulationStation's; off, it dims the screen as
before. Any button returns to the home page, and does nothing else.

Pokemon Emerald and Aladdin keep saved games, as RetroArch games do on the
cabinet: Button 1 wins a badge (Aladdin: clears a level), Button 5 saves in
Pokemon (its .srm, read back when the game starts; Aladdin, a Mega Drive game,
has no in-game save), Coin + Button 6 saves a state and Coin + Button 3 loads
it (RetroArch's hotkeys on the cabinet). Where they are kept is decided by the
real arcade_profiles.saves, as runcommand-onlaunch.sh does on the cabinet:
beside the ROM (state_dir/roms/<system>) for the owner and with the flag off,
and state_dir/saves/<profile>/<system> for everyone else.

A signed-in player who leaves EmulationStation (with no game running) or the
welcome screen for 3 minutes with no button pressed is signed out and the
sign-in screen shows, over EmulationStation as for switch player
(arcade_profiles.idle). A game with no button for 5 minutes is quit and its
player signed out, and the idle time is not counted. The clock panel's +1 min
lets time pass without a button.
"""

import datetime as dt
import os
import time
import uuid

from arcade_profiles import guide, play, saves, scores, screensaver
from arcade_profiles.idle import GAME_IDLE_SECONDS, Idle
from arcade_profiles.session import clear_session, read_session, write_session
from arcade_profiles.settings import ProfilesWatch, enforce_on
from arcade_profiles.signin import SignIn
from arcade_profiles.switch import CoinHold
from arcade_profiles.usage import Ledger

# Title and the rom whose hiscore save it writes (config/hiscores.json); None keeps no score.
GAMES = [('Galaga', 'galaga'), ('Pac-Man', 'pacman'), ('Donkey Kong', 'dkong'),
         ('Space Invaders', 'invaders'), ('Super Mario Bros.', None), ('Pokemon Emerald', None),
         ('Aladdin', None)]
# Stand-in games that keep saved games: title -> (system, emulator, rom file,
# what Button 1 wins, whether the game has its own in-game save). Aladdin, a
# Mega Drive game, has only RetroArch's save states.
SAVING_GAMES = {
    'Pokemon Emerald': ('gba', 'lr-mgba', 'Pokemon - Emerald Version (USA).gba', 'badges', True),
    'Aladdin': ('megadrive', 'lr-genesis-plus-gx', 'Aladdin (USA).zip', 'levels', False),
}
POINTS = {'1': 100, '2': 1000}
ES_MENU = ['Quit EmulationStation', 'Close menu']
# Where holding Coin switches player: EmulationStation's pages, and its
# screen saver launched by the Coin press that starts the hold.
ES_PAGES = ('menu', 'home', 'saver')
# Where a signed-in player left alone is signed out (idle sign-out, M-10):
# EmulationStation with no game running, as the cabinet's hud counts it.
IDLE_PAGES = ES_PAGES + ('esmenu',)
SYSTEMS = ['Arcade']
GAME_LOG = 8
# A button pressed in the game as it is stopped must not also dismiss the screen.
DISMISS_GRACE = 1.5


class SimClock:
    """The simulated cabinet's clocks. Time runs at real speed; advance() moves
    both clocks on (time passing), set_wall() only the wall clock (the clock
    being set or wrong). synced is whether network time has set the clock."""

    def __init__(self, wall=None, mono_source=time.monotonic):
        self._source = mono_source
        self._extra = 0.0
        self._wall_at_zero = (time.time() if wall is None else wall) - self.mono()
        self.synced = True

    def mono(self):
        return self._source() + self._extra

    def wall(self):
        return self._wall_at_zero + self.mono()

    def advance(self, seconds):
        self._extra += seconds

    def set_wall(self, wall):
        self._wall_at_zero = wall - self.mono()


class CabinetSim:
    def __init__(self, state_dir, clock=None):
        self.state_dir = state_dir
        self.clock = clock or SimClock()
        self.boot_id = uuid.uuid4().hex
        self._watch = ProfilesWatch(state_dir)
        self.hi_dir = os.path.join(state_dir, 'hi')
        self.games = scores.load_games()
        self.guide_pages = guide.load_pages()
        self.ledger = None
        self.boot()

    @property
    def profiles(self):
        return self._watch.current()

    def enforce_setting(self):
        """arcade-profiles.enforce as the settings say now."""
        return enforce_on(self.state_dir)

    def boot(self):
        clear_session(self.state_dir)
        self.cursor = 0
        self.menu_cursor = 0
        self.game = None
        self.game_log = []
        self.game_score = 0
        self.held = set()
        self.notice = None
        self.menu_hold = CoinHold()
        self.idle = Idle(self.clock.mono())
        self.es_view = 'menu'          # the EmulationStation page to come back to
        self.saver_since = None
        if self.enforce_setting():
            self._start_signin()
        else:
            self.enforced = False      # this EmulationStation is under profiles
            self.view = 'menu'

    def _quit_emulationstation(self):
        """What arcade-session.sh does when EmulationStation quits: the flag is read again."""
        if self.enforce_setting():
            self._start_signin()
        else:
            self.enforced = False      # turned off: to the console, as before profiles
            self.view = 'shell'

    def _profile(self):
        session = read_session(self.state_dir)
        return next((p for p in self.profiles if session and p.id == session['profile']), None)

    def _check(self, profile):
        return play.check(self.profiles, profile, self.clock.wall(), self.ledger, self.clock.synced)

    def _start_signin(self, switching=False, over_es=False):
        """Sign-in: before a new EmulationStation, or over the running one
        (over_es) when Coin is held to switch player or the menu was left idle."""
        if self.ledger is None:
            self.ledger = Ledger(self.state_dir, self.clock.wall())
            self.ledger.recover(self.boot_id)
        self.enforced = True
        if not (switching or over_es):
            self.es_view = 'menu'          # a new EmulationStation
        clear_session(self.state_dir)
        wall = self.clock.wall

        def describe(profile):
            return play.status_lines(self.profiles, self._check(profile), wall())
        self.signin = SignIn(self.profiles, self.clock.mono(), describe, switching)
        self.attract = scores.Attract(self.clock.mono())
        self.view = 'signin'

    def feed(self, name, pressed):
        if pressed:
            self.held.add(name)
        else:
            self.held.discard(name)
        self.tick()
        self.idle.touch(self.clock.mono())
        if self.view == 'game':
            self.game_idle.touch(self.clock.mono())
        if self.view == 'scores':
            if pressed and self.attract.input(self.clock.mono()):
                self.view = 'signin'         # woke from the high scores; the press does nothing else
            return
        if self.view in ('saver', 'dim'):
            if pressed:
                self.view = self.es_view     # EmulationStation's screen saver ends; nothing else
            else:
                self.menu_hold.feed(name, pressed, self.clock.mono())
            return
        if self.view == 'signin' and pressed:
            self.attract.input(self.clock.mono())
        if self.view in ('menu', 'home'):
            self.menu_hold.feed(name, pressed, self.clock.mono())
        handler = getattr(self, '_on_' + self.view)
        handler(name, pressed)

    def kept_playing(self):
        """For tests that let a long stretch of a game pass: its player went on
        pressing buttons through it, so it is not idle."""
        if self.view == 'game':
            self.game_idle.touch(self.clock.mono())

    def tick(self):
        mono = self.clock.mono()
        if self.view not in IDLE_PAGES or self.held:
            self.idle.touch(mono)          # a game, a cabinet screen, or a button held
        if self.view in ('signin', 'welcome', 'scores'):
            self.signin.update_profiles(self.profiles, mono)
            self.signin.tick(mono)
            if self.view == 'welcome' and self.signin.signed_in is None:
                clear_session(self.state_dir)      # removed by the owner, or Coin held to switch
                self.view = 'signin'
            if self.view != 'welcome':
                idle = scores.signin_idle(self.signin.screen()) and bool(self._score_rows())
                self.view = 'scores' if self.attract.tick(mono, idle) else 'signin'
        elif self.view == 'game' and self.enforced:
            play.refresh_limit(self.profiles, self.ledger, self.clock.wall(), mono)
            if self.game_idle.due(mono):
                self.ledger.stop_idle(self.game_idle.since)
                self._end_game()
            elif self.ledger.heartbeat(mono):
                self.ledger.mark_ended('time')
                self._end_game()
        elif self.view in ('refused', 'timeup') and mono >= self.notice['until']:
            self.view = 'menu'
        elif self.view in ES_PAGES and self.enforced and self.menu_hold.tick(mono):
            # Switch player over EmulationStation, which keeps running (the
            # cabinet's arcade_profiles.hud): sign-in, then back to this menu.
            self._start_signin(switching=True)
        elif (self.view in IDLE_PAGES and self.enforced and self.idle.due(mono)
              and read_session(self.state_dir) is not None):
            # Idle sign-out over EmulationStation, as the cabinet's hud does.
            self._start_signin(over_es=True)
        if self.view not in ES_PAGES:
            self.menu_hold.reset()

    # -- sign-in (the real logic) ---------------------------------------- #

    def _on_signin(self, name, pressed):
        self.signin.feed(name, pressed, self.clock.mono())
        if self.signin.signed_in is not None:
            write_session(self.state_dir, self.signin.signed_in, self.clock.wall())
            self.view = 'welcome'

    def _on_welcome(self, name, pressed):
        self.signin.feed(name, pressed, self.clock.mono())
        if self.signin.done:
            self.view = self.es_view

    # -- EmulationStation stand-in --------------------------------------- #

    def _on_menu(self, name, pressed):
        if not pressed:
            return
        if name in ('up', 'down'):
            step = -1 if name == 'up' else 1
            self.cursor = (self.cursor + step) % len(GAMES)
        elif name == '1':
            self._launch(*GAMES[self.cursor])
        elif name == '2':
            self.view = self.es_view = 'home'
        elif name == 'start':
            self.menu_cursor = 0
            self.view = 'esmenu'

    def _on_home(self, name, pressed):
        """EmulationStation's home page (its system view)."""
        if not pressed:
            return
        if name == '1':
            self.view = self.es_view = 'menu'
        elif name == 'coin':
            # "launch screensaver". Under profiles es-screensaver-start.sh
            # runs and the cabinet's hud draws the high scores and the guide.
            self.saver_since = self.clock.mono()
            self.view = 'saver' if self.enforced else 'dim'
        elif name == 'start':
            self.menu_cursor = 0
            self.view = 'esmenu'

    def _score_rows(self):
        return scores.rows(self.state_dir, self.profiles, self.games)

    def _score_boards(self):
        return scores.boards(self.state_dir, self.profiles, self.games)

    def _sync_scores(self, holder):
        scores.sync(self.state_dir, holder, self.clock.wall(), self.games, self.hi_dir)

    def _launch(self, title, rom):
        """What runcommand-onstart.sh does on the cabinet, then the game."""
        if self.enforced:
            self._sync_scores(None)
            profile = self._profile()
            if profile is None:
                self._notice(play.not_signed_in_screen(read_session(self.state_dir)))
                return
            wall = self.clock.wall()
            self.ledger.recover(self.boot_id)
            decision = self._check(profile)
            if not decision.allowed:
                self._notice(play.refusal_screen(self.profiles, decision, wall))
                return
            self.ledger.start(profile.id, wall, self.clock.mono(),
                              play.play_seconds(decision, wall), self.boot_id,
                              game='arcade/%s' % (rom or title.lower().rstrip('.').replace(' ', '-')),
                              title=title)
        self.game = title
        self.game_rom = rom
        self.game_log = []
        self.game_score = 0
        self.game_saves = None
        self.game_idle = Idle(self.clock.mono(), GAME_IDLE_SECONDS)
        if title in SAVING_GAMES:
            self._start_saving_game(title)
        self.view = 'game'

    # -- a game with saves (M-11) ------------------------------------------ #

    def _start_saving_game(self, title):
        """What runcommand-onlaunch.sh decides, then the game reading its in-game save."""
        system, emulator, rom, unit, in_game = SAVING_GAMES[title]
        rom_path = os.path.join(self.state_dir, 'roms', system, rom)
        profile = self._profile() if self.enforced else None
        savefile, savestate = saves.save_dirs(profile, system, emulator, rom_path, self.state_dir)
        stem = os.path.splitext(rom)[0]
        srm = os.path.join(savefile, stem + '.srm')
        badges = self._read_save(srm) if in_game else None
        self.game_saves = {'srm': srm if in_game else None,
                           'state': os.path.join(savestate, stem + '.state'),
                           'badges': badges or 0, 'unit': unit,
                           'message': ('Continued from the save: %d %s' % (badges, unit)
                                       if badges is not None
                                       else 'New game: no save' if in_game else 'New game')}

    @staticmethod
    def _read_save(path):
        try:
            with open(path) as f:
                return int(f.read().split()[0])
        except (OSError, ValueError, IndexError):
            return None

    @staticmethod
    def _write_save(path, badges):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('%d badges\n' % badges)

    def _saving_game_input(self, name):
        g = self.game_saves
        if 'coin' in self.held and name == '6':
            self._write_save(g['state'], g['badges'])
            g['message'] = 'State saved: %d %s' % (g['badges'], g['unit'])
        elif 'coin' in self.held and name == '3':
            badges = self._read_save(g['state'])
            if badges is None:
                g['message'] = 'No save state'
            else:
                g['badges'] = badges
                g['message'] = 'State loaded: %d %s' % (badges, g['unit'])
        elif 'coin' in self.held:
            return
        elif name == '1':
            g['badges'] += 1
            g['message'] = 'Won a badge' if g['unit'] == 'badges' else 'Cleared a level'
        elif name == '5' and g['srm']:
            self._write_save(g['srm'], g['badges'])
            g['message'] = 'Game saved: %d %s' % (g['badges'], g['unit'])

    def _save_files(self):
        """Simulator only: every save on the simulated cabinet's disk."""
        out = []
        for top in ('roms', 'saves'):
            for root, _, files in os.walk(os.path.join(self.state_dir, top)):
                for name in sorted(files):
                    if name.endswith(('.srm', '.state')):
                        path = os.path.join(root, name)
                        system = os.path.basename(root)
                        unit = next((g[3] for g in SAVING_GAMES.values() if g[0] == system),
                                    'badges')
                        out.append({'path': os.path.relpath(path, self.state_dir),
                                    'badges': self._read_save(path), 'unit': unit})
        return sorted(out, key=lambda f: f['path'])

    def _save_hiscore(self):
        """The game exiting: like the cabinet's MAME core, it saves a score that makes its table."""
        game = self.games.get(self.game_rom)
        if game is None or not self.game_score:
            return
        path = os.path.join(self.hi_dir, game.file)
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError:
            data = b''
        if scores.table(game, scores.encode(game, self.game_score, data)) != scores.table(game, data):
            os.makedirs(self.hi_dir, exist_ok=True)
            with open(path, 'wb') as f:
                f.write(scores.encode(game, self.game_score, data))

    def _end_game(self):
        """The game exits, then what runcommand-onend.sh does on the cabinet."""
        self._save_hiscore()
        self.game = None
        self.view = 'menu'
        if not self.enforced:
            return
        ended = self.ledger.finish(self.clock.mono())
        profile = ended and next((p for p in self.profiles if p.id == ended['profile']), None)
        self._sync_scores(profile.id if profile else None)
        if ended and ended['ended'] == 'idle':
            self._start_signin(over_es=True)
        elif ended and ended['ended'] == 'time' and profile is None:
            self._notice(play.removed_screen(read_session(self.state_dir)))
        elif profile is not None and ended['ended'] == 'time':
            self._notice(play.timeup_screen(self.profiles, profile, self.ledger,
                                            self.clock.wall(), self.clock.synced))

    def _notice(self, screen):
        now = self.clock.mono()
        self.notice = dict(screen, shown=now, until=now + play.DISMISS_SECONDS)
        self.view = screen['view']

    def _on_refused(self, name, pressed):
        if pressed and self.clock.mono() - self.notice['shown'] >= DISMISS_GRACE:
            self.view = 'menu'

    _on_timeup = _on_refused

    def _on_esmenu(self, name, pressed):
        if not pressed:
            return
        if name in ('up', 'down'):
            step = -1 if name == 'up' else 1
            self.menu_cursor = (self.menu_cursor + step) % len(ES_MENU)
        elif name == '2' or (name == '1' and ES_MENU[self.menu_cursor] == 'Close menu'):
            self.view = self.es_view
        elif name == '1':
            self._quit_emulationstation()

    def _on_game(self, name, pressed):
        if {'coin', 'start'} <= self.held:
            self._end_game()
            return
        if pressed:
            self.game_log = (self.game_log + [name])[-GAME_LOG:]
            if self.game_saves is not None:
                self._saving_game_input(name)
            game = self.games.get(self.game_rom)
            if game is not None:
                # A real game's score display has only so many digits; the
                # stand-in stops at the most its save can hold.
                self.game_score = min(self.game_score + POINTS.get(name, 0), scores.max_score(game))

    def _on_shell(self, name, pressed):
        pass

    # -------------------------------------------------------------------- #

    def state(self):
        self.tick()
        wall = self.clock.wall()
        now = dt.datetime.fromtimestamp(wall)
        state = {
            'view': self.view,
            'enforce': self.enforce_setting(),
            'enforced': self.enforced,
            'session': read_session(self.state_dir),
            'clock': {'wall': now.strftime('%Y-%m-%dT%H:%M'),
                      'text': '%s, %s' % (now.strftime('%a %d %b %Y'), play.clock_time(now)),
                      'synced': self.clock.synced},
            'usage': play.usage_summary(self.profiles, self.ledger, wall) if self.ledger else None,
            'scores': self._score_rows(),
            'saves': self._save_files(),
            'switching': (self.enforced and self.view in ('signin', 'welcome', 'scores')
                          and self.signin.switching),
        }
        if self.enforced and self.view in ('menu', 'esmenu', 'home'):
            profile = self._profile()
            state['who'] = play.who_bar(self.profiles, profile,
                                        profile and self._check(profile), wall)
        if self.view in ('signin', 'welcome'):
            state['screen'] = self.signin.screen()
        elif self.view == 'scores':
            state['screen'] = self.attract.screen(self.clock.mono(), self._score_boards())
        elif self.view in ('refused', 'timeup'):
            state['screen'] = {k: self.notice[k] for k in ('view', 'title', 'lines')}
        elif self.view == 'saver':
            state['screen'] = screensaver.screen(self.clock.mono() - self.saver_since,
                                                 self._score_boards(), self.guide_pages)
        elif self.view == 'menu':
            state['menu'] = {'games': [title for title, _ in GAMES], 'cursor': self.cursor}
        elif self.view in ('home', 'dim'):
            state['home'] = {'systems': SYSTEMS, 'cursor': 0}
        elif self.view == 'esmenu':
            state['esmenu'] = {'items': ES_MENU, 'cursor': self.menu_cursor}
        elif self.view == 'game':
            state['game'] = {'title': self.game, 'log': self.game_log,
                             'score': self.game_score if self.game_rom else None}
            if self.game_saves is not None:
                state['game']['saves'] = {k: self.game_saves[k] for k in ('badges', 'message')}
                state['game']['saves']['unit'] = self.game_saves['unit']
                state['game']['saves']['in_game'] = self.game_saves['srm'] is not None
        return state
