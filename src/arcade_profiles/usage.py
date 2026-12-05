"""The play ledger: how long each profile has played, kept in
STATE_DIR/usage.json so it survives reboots.

    {"since": 1764260000,
     "plays": [{"profile": "theo", "start": 1764270000, "seconds": 1800.0,
                "game": "mame-libretro/galaga", "title": "Galaga"}],
     "open":  {"profile": "theo", "start": ..., "start_mono": ..., "limit": 2400.0,
               "seconds": 120.0, "boot": "...", "ended": null, "guard": 1234,
               "game": ..., "title": ...}}

A play counts from game start to game end, measured on the monotonic clock
so a clock change mid-game neither adds nor removes time. `open` is the game
running now; its seconds are written as it goes, so a power cut loses at most
one heartbeat, and a stale open play from an earlier boot is closed with what
it had.

Each play names its game (M-9); plays recorded before that have none and
the owner's usage view (report) shows them as an unknown game.
"""

import contextlib
import fcntl
import json
import os
import time
import xml.etree.ElementTree as ET

FILE = 'usage.json'
LOCK = 'usage.lock'
UNKNOWN_GAME = 'Unknown game'
PLAY_FIELDS = ('profile', 'start', 'seconds', 'game', 'title')


def boot_id():
    try:
        with open('/proc/sys/kernel/random/boot_id') as f:
            return f.read().strip()
    except OSError:
        return None


@contextlib.contextmanager
def locked(directory):
    """The ledger, held exclusively, for processes that share it (the game
    start and end hooks and the guard that stops a game at its limit)."""
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, LOCK), 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield Ledger(directory)


class Ledger:
    def __init__(self, directory, wall_time=None):
        self.path = os.path.join(directory, FILE)
        os.makedirs(directory, exist_ok=True)
        try:
            with open(self.path) as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {'since': int(time.time() if wall_time is None else wall_time),
                         'plays': [], 'open': None}
            self.save()

    @property
    def since(self):
        return self.data['since']

    @property
    def open(self):
        return self.data['open']

    def save(self):
        tmp = self.path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)

    def plays(self):
        """Every play, the running one included with its time so far."""
        out = list(self.data['plays'])
        if self.data['open']:
            o = self.data['open']
            out.append({k: o.get(k) for k in PLAY_FIELDS})
        return out

    def adjustments(self):
        """A parent's changes from a phone, beside this ledger (arcade_profiles.adjust)."""
        from . import adjust
        return adjust.read(os.path.dirname(self.path))

    def latest_start(self):
        starts = [p['start'] for p in self.plays()]
        return max(starts) if starts else None

    def recover(self, boot):
        """Close a play left open by a power cut or crash in an earlier boot."""
        o = self.data['open']
        if o and o.get('boot') != boot:
            self._close()

    def start(self, profile_id, wall, mono, limit=None, boot=None, game=None, title=None, **extra):
        if self.data['open']:
            self._close()
        self.data['open'] = dict({'profile': profile_id, 'start': wall, 'start_mono': mono,
                                  'limit': limit, 'seconds': 0.0, 'boot': boot, 'ended': None,
                                  'game': game, 'title': title},
                                 **extra)
        self.save()

    def elapsed(self, mono):
        o = self.data['open']
        seconds = max(0.0, mono - o['start_mono'])
        return seconds if o['limit'] is None else min(seconds, o['limit'])

    def heartbeat(self, mono):
        """Record the running game's time so far; True once it reaches its limit."""
        o = self.data['open']
        if not o:
            return False
        o['seconds'] = self.elapsed(mono)
        self.save()
        return o['limit'] is not None and mono - o['start_mono'] >= o['limit']

    def stop_idle(self, last_input_mono):
        """The running game was left idle: it counts only up to the last button."""
        o = self.data['open']
        played = max(0.0, last_input_mono - o['start_mono'])
        o['limit'] = played if o['limit'] is None else min(played, o['limit'])
        o['seconds'] = o['limit']
        self.mark_ended('idle')

    def mark_ended(self, why):
        self.data['open']['ended'] = why
        self.save()

    def finish(self, mono):
        """End the running game; returns its open record (None if none)."""
        o = self.data['open']
        if not o:
            return None
        o['seconds'] = self.elapsed(mono)
        self._close()
        return o

    def _close(self):
        o = self.data['open']
        play = {'profile': o['profile'], 'start': o['start'], 'seconds': round(o['seconds'], 1)}
        if o.get('game'):
            play.update(game=o['game'], title=o.get('title'))
        self.data['plays'].append(play)
        self.data['open'] = None
        self.save()


# -- which game ---------------------------------------------------------- #

def _gamelist_name(system, rom_path):
    """The game's name in EmulationStation's gamelist.xml, beside the roms or
    in ~/.emulationstation/gamelists/<system>, if it has one."""
    rom_dir = os.path.dirname(rom_path)
    lists = [os.path.join(rom_dir, 'gamelist.xml'),
             os.path.join(os.path.expanduser('~'), '.emulationstation', 'gamelists', system or '',
                          'gamelist.xml')]
    for path in lists:
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            continue
        for game in root.iter('game'):
            listed = (game.findtext('path') or '').strip()
            if listed and os.path.normpath(os.path.join(rom_dir, listed)) == os.path.normpath(rom_path):
                name = (game.findtext('name') or '').strip()
                if name:
                    return name
    return None


def game_of(system, rom_path):
    """(game id, title) for the rom runcommand is starting: the id is
    "<system>/<file name without extension>"; the title is the game's name in
    EmulationStation's gamelist, else its config/hiscores.json title, else the
    file name. (None, None) if runcommand gave no rom."""
    if not rom_path:
        return None, None
    stem = os.path.splitext(os.path.basename(rom_path.rstrip('/')))[0]
    title = _gamelist_name(system, rom_path)
    if title is None:
        from .scores import load_games
        try:
            known = load_games().get(stem)
        except (OSError, ValueError, KeyError):
            known = None
        title = known.title if known else stem
    return '%s/%s' % (system or 'unknown', stem), title


# -- the owner's usage view (admin, M-9) --------------------------------- #

def read(directory):
    """The ledger as saved, without creating or changing it."""
    try:
        with open(os.path.join(directory, FILE)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {'since': None, 'plays': [], 'open': None}


def report(data, profiles):
    """How many times each profile played each game and for how long, from
    the ledger's data: {"since", "total": {"plays", "seconds"},
    "profiles": [{"id", "name", "removed", "plays", "seconds",
                  "games": [{"game", "title", "plays", "seconds"}]}],
    "games": [{"game", "title", "plays", "seconds"}]}. Every profile is
    listed, in the cabinet's order, then any the owner has removed that still
    have plays. Games run longest first. The running game counts its time so far."""
    plays = list(data.get('plays') or [])
    if data.get('open'):
        plays.append({k: data['open'].get(k) for k in PLAY_FIELDS})

    def tally(rows):
        games = {}
        for p in rows:
            key = p.get('game')
            g = games.setdefault(key, {'game': key, 'title': p.get('title') if key else UNKNOWN_GAME,
                                       'plays': 0, 'seconds': 0.0})
            g['plays'] += 1
            g['seconds'] += p.get('seconds') or 0
        out = sorted(games.values(), key=lambda g: (-g['seconds'], g['title'] or ''))
        for g in out:
            g['seconds'] = int(round(g['seconds']))
        return out

    def entry(pid, name, removed):
        rows = [p for p in plays if p['profile'] == pid]
        return {'id': pid, 'name': name, 'removed': removed, 'plays': len(rows),
                'seconds': int(round(sum(p.get('seconds') or 0 for p in rows))), 'games': tally(rows)}

    known = [p.id for p in profiles]
    out = [entry(p.id, p.name, False) for p in profiles]
    for pid in sorted({p['profile'] for p in plays} - set(known)):
        out.append(entry(pid, pid, True))
    return {'since': data.get('since'),
            'total': {'plays': len(plays),
                      'seconds': int(round(sum(p.get('seconds') or 0 for p in plays)))},
            'profiles': out, 'games': tally(plays)}
