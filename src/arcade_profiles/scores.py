"""High scores and who holds them (arcade-profiles M-4).

The games keep their own high scores: the MAME core saves each game's table in
its hi or nvram folder when the game exits, the PC ports write their own score
files, and a PlayStation game saves its records on its memory card.
config/hiscores.json says where in those saves each top score is. The cabinet
notes who holds each top score in STATE_DIR/scores.json:

    {"games": {"pacman": {"score": 12340, "holder": "theo", "set_at": 1764270000}}}

Before a game (runcommand-onstart.sh) the top scores are read and any change
since the last read is noted with no holder: it was set while profiles were
off. After a game (runcommand-onend.sh) a changed top score is credited to the
profile that just played. The owner changes a holder from their computer
(arcade_profiles.settings); nothing at the cabinet can.

An idle sign-in screen shows every top score at once (Attract).
"""

import contextlib
import fcntl
import glob
import json
import os
import re
from collections import namedtuple

from .session import state_dir

REPO_DIR = os.environ.get(
    'PI_ARCADE_DIR', os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
FILE = 'scores.json'
LOCK = 'scores.lock'
# RetroArch on the cabinet sets no savefile_directory, so each MAME core saves
# beside the roms: lr-mame2003 is the cabinet's default core, and the
# runcommand menu can switch a game to lr-mame2003-plus.
DEFAULT_HI_DIRS = ('/home/pi/RetroPie/roms/mame-libretro/mame2003/hi',
                   '/home/pi/RetroPie/roms/mame-libretro/mame2003-plus/hi')
# Numbers in a save: packed decimal (two digits a byte) with the lowest or the
# highest byte first; a screen digit a byte, lowest first; a digit in the low
# half of each byte, highest first (Williams CMOS); a plain binary number.
NUMBERS = ('bcd-le', 'bcd-be', 'tiles-le', 'nibbles-be', 'uint-le')
ENCODINGS = NUMBERS + ('psx-card', 'lbreakout2', 'spacecadet')
TILE_BLANK = 0x24
CARD_BLOCK = 8192                     # a PlayStation memory card is 16 of these
CARD_FRAME = 128                      # block 0 is a directory of these

Game = namedtuple('Game', 'rom title file offset length encoding scale entries stride save continues')


class ScoreError(ValueError):
    pass


def hi_dirs():
    """Where the games' hiscore saves are: PI_ARCADE_HISCORE_DIR (folders
    separated by os.pathsep) or the cabinet's MAME cores' hi folders."""
    env = os.environ.get('PI_ARCADE_HISCORE_DIR')
    return env.split(os.pathsep) if env else list(DEFAULT_HI_DIRS)


def load_games(path=None):
    """{id: Game} from config/hiscores.json."""
    with open(path or os.path.join(REPO_DIR, 'config', 'hiscores.json')) as f:
        raw = json.load(f)['games']
    games = {}
    for rom, g in raw.items():
        if g['encoding'] not in ENCODINGS:
            raise ScoreError('%s: encoding must be one of %s' % (rom, ', '.join(ENCODINGS)))
        length = int(g.get('length', 0))
        games[rom] = Game(rom, g['title'], g['file'], int(g.get('offset', 0)), length, g['encoding'],
                          int(g.get('scale', 1)), int(g.get('entries', 1)),
                          int(g.get('stride', length)), g.get('save'), bool(g.get('continues')))
    return games


def _number(encoding, raw):
    if encoding == 'uint-le':
        return int.from_bytes(raw, 'little')
    if encoding in ('bcd-be', 'nibbles-be'):
        raw = raw[::-1]
    digits = []                       # lowest first
    for byte in raw:
        if encoding in ('bcd-le', 'bcd-be'):
            lo, hi = byte & 0x0F, byte >> 4
            if lo > 9 or hi > 9:
                return None
            digits += [lo, hi]
        else:
            if encoding == 'nibbles-be':
                byte &= 0x0F
            elif byte == TILE_BLANK:
                byte = 0
            if byte > 9:
                return None
            digits.append(byte)
    return sum(d * 10 ** i for i, d in enumerate(digits))


def _card_save(save, data):
    """The memory card block holding the save whose file name starts with save."""
    for slot in range(1, 16):
        frame = data[slot * CARD_FRAME:(slot + 1) * CARD_FRAME]
        if frame[:1] == b'\x51' and frame[10:].startswith(save.encode('ascii')):
            return data[slot * CARD_BLOCK:(slot + 1) * CARD_BLOCK]
    return b''


def decode(game, data):
    """The top score in a game's save, or None if it can't be read."""
    if game.encoding == 'lbreakout2':
        # A header line, then name, level reached and score for each place.
        lines = data.decode('latin-1').split('\n')
        found = [int(v) for v in lines[3::3] if v.isdigit()]
        return max(found) if lines[0] == '>>>LBreakout2' and found else None
    if game.encoding == 'spacecadet':
        # An empty place holds -999.
        found = [int(v) for v in re.findall(rb'(?m)^\d+\.Score=(\d+)\s*$', data)]
        return max(found) if found else None
    encoding = game.encoding
    if encoding == 'psx-card':
        data, encoding = _card_save(game.save, data), 'uint-le'
    found = []
    # A table the game keeps out of order is searched for its best entry.
    for i in range(game.entries):
        start = game.offset + i * game.stride
        raw = data[start:start + game.length]
        if len(raw) == game.length:
            value = _number(encoding, raw)
            if value is not None:
                found.append(value)
    return max(found) * game.scale if found else None


def max_score(game):
    """The highest score the game's save can hold."""
    return 10 ** (game.length * (2 if game.encoding == 'bcd-le' else 1)) - 1


def encode(game, score, data=b''):
    """data (a hiscore save, padded as needed) with its top score set to score:
    what the game writes. Used by the simulator's stand-in games."""
    digits = [int(c) for c in reversed(str(int(score)))]
    per_byte = 2 if game.encoding == 'bcd-le' else 1
    if len(digits) > game.length * per_byte:
        raise ScoreError('%s cannot hold a score of %d' % (game.title, score))
    digits += [0] * (game.length * per_byte - len(digits))
    if per_byte == 2:
        raw = bytes(digits[i] | digits[i + 1] << 4 for i in range(0, len(digits), 2))
    else:
        raw = bytes(digits)
    data = bytes(data).ljust(game.offset + game.length, b'\0')
    return data[:game.offset] + raw + data[game.offset + game.length:]


def save_paths(game, directory=None):
    """Every file there is that may hold the game's top score. A MAME save is
    named relative to a core's hi folder: in directory, or else in each of
    hi_dirs(). A save outside MAME has a full path; given a directory (tests,
    the simulator) it is looked for there by name. Each profile has its own
    memory card (arcade_profiles.saves), so a card game has one per profile."""
    if not os.path.isabs(game.file):
        paths = [os.path.join(d, game.file) for d in ([directory] if directory else hi_dirs())]
    else:
        env = os.environ.get('PI_ARCADE_HISCORE_DIR')
        dirs = [directory] if directory else env.split(os.pathsep) if env else []
        name = os.path.basename(game.file)
        paths = [os.path.join(d, name) for d in dirs] or [game.file]
        if game.encoding == 'psx-card':
            for root in dirs or [state_dir()]:
                paths += glob.glob(os.path.join(glob.escape(root), 'saves', '*', 'psx',
                                                glob.escape(name)))
    return [p for p in paths if os.path.isfile(p)]


def save_path(game, directory=None):
    """The game's save written last (the core it last ran on). None if there is none."""
    found = save_paths(game, directory)
    return max(found, key=os.path.getmtime) if found else None


def _read(game, path):
    try:
        with open(path, 'rb') as f:
            return decode(game, f.read())
    except OSError:
        return None


def read_top(game, directory=None):
    """The game's top score: for a memory card game the best on any profile's
    card, otherwise what the save written last says. None if there is none."""
    if game.encoding != 'psx-card':
        path = save_path(game, directory)
        return None if path is None else _read(game, path)
    found = [v for v in (_read(game, p) for p in save_paths(game, directory)) if v is not None]
    return max(found) if found else None


# -- the board: who holds each top score ------------------------------------ #

def _path(directory):
    return os.path.join(directory, FILE)


def read_board(directory):
    try:
        with open(_path(directory)) as f:
            board = json.load(f)
        return board if isinstance(board.get('games'), dict) else {'games': {}}
    except (OSError, ValueError, AttributeError):
        return {'games': {}}


def _write_board(directory, board):
    tmp = _path(directory) + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(board, f, indent=2)
        f.write('\n')
    os.replace(tmp, _path(directory))


@contextlib.contextmanager
def locked(directory):
    """The board, held exclusively against the game hooks and the admin; saved on the way out."""
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, LOCK), 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        board = read_board(directory)
        before = json.dumps(board, sort_keys=True)
        yield board
        if json.dumps(board, sort_keys=True) != before:
            _write_board(directory, board)


def sync(directory, holder, wall, games=None, hiscores=None):
    """Read every game's top score; note each one that changed as held by
    holder (a profile id, or None). Returns the roms that changed."""
    games = load_games() if games is None else games
    changed = []
    with locked(directory) as board:
        for rom, game in games.items():
            top = read_top(game, hiscores)
            if top is None:
                continue
            entry = board['games'].get(rom)
            if entry is not None and entry['score'] == top:
                continue
            board['games'][rom] = {'score': top, 'holder': holder, 'set_at': int(wall)}
            changed.append(rom)
    return changed


def assign(directory, changes, profiles):
    """The owner's changes {rom: profile id or None}, all or nothing."""
    if not isinstance(changes, dict) or not changes:
        raise ScoreError('a score change is {"<game>": "<profile id>" or null}')
    ids = {p.id for p in profiles}
    with locked(directory) as board:
        for rom, holder in changes.items():
            if rom not in board['games']:
                raise ScoreError('there is no high score for %s on the cabinet' % rom)
            if holder is not None and holder not in ids:
                raise ScoreError('%r is not a profile' % (holder,))
        for rom, holder in changes.items():
            board['games'][rom]['holder'] = holder


def rows(directory, profiles, games=None):
    """Every game with a top score above 0, by title, with its holder's name
    (None: no profile holds it)."""
    games = load_games() if games is None else games
    names = {p.id: p.name for p in profiles}
    out = []
    for rom, entry in read_board(directory)['games'].items():
        if rom not in games or not entry.get('score'):
            continue
        holder = entry.get('holder')
        row = {'game': rom, 'title': games[rom].title, 'score': entry['score'],
               'holder': holder if holder in names else None,
               'holder_name': names.get(holder)}
        if games[rom].continues:
            # These games count the continues used in the score's last digit.
            row['continues'] = entry['score'] % 10
        out.append(row)
    return sorted(out, key=lambda r: r['title'])


def score_text(score):
    return '{:,}'.format(score)


# -- every score at once ---------------------------------------------------- #

# Lines of scores that fit the cabinet's screen; past that, a second column.
TABLE_ROWS = 24
COLUMN_GAP = '    '


def _cell(row):
    coins = row.get('continues')
    return '%-21.21s %10s  %-8.8s %-8s' % (
        row['title'], score_text(row['score']), row['holder_name'] or '-',
        '+%d coins' % coins if coins else '')


def table_pages(score_rows):
    """Every score as pages of lines, a game's title, score, holder and extra
    coins each: one column while they fit, then two side by side. The lines of
    a page are one width, so centring them keeps the columns lined up."""
    pages = []
    for start in range(0, len(score_rows), 2 * TABLE_ROWS):
        cells = [_cell(row) for row in score_rows[start:start + 2 * TABLE_ROWS]]
        if len(cells) > TABLE_ROWS:
            half = (len(cells) + 1) // 2
            right = cells[half:] + [' ' * len(cells[0])]
            cells = [a + COLUMN_GAP + b for a, b in zip(cells[:half], right)]
        pages.append(cells)
    return pages


def table_lines(score_rows, index, footer):
    """Page index of the table, ready for the screen, with how to leave."""
    pages = table_pages(score_rows)
    lines = list(pages[index])
    if len(pages) > 1:
        lines += ['', '%d of %d' % (index + 1, len(pages))]
    return lines + ['', footer]


class Attract:
    """An idle sign-in screen turns into the table of every high score. Any
    input brings sign-in back, and that input does nothing else."""

    IDLE_SECONDS = 30.0
    PAGE_SECONDS = 10.0

    def __init__(self, now):
        self._last_input = now
        self._since = None

    @property
    def active(self):
        return self._since is not None

    def input(self, now):
        """An input at the cabinet. True if it woke the screen (so it is not passed on)."""
        woke = self.active
        self._since = None
        self._last_input = now
        return woke

    def tick(self, now, can_show):
        """can_show: sign-in is idle (nothing entered, nobody signed in) and there are scores."""
        if not can_show:
            self._since = None
        elif self._since is None and now - self._last_input >= self.IDLE_SECONDS:
            self._since = now
        return self.active

    def screen(self, now, score_rows):
        index = int((now - self._since) // self.PAGE_SECONDS) % len(table_pages(score_rows))
        return {
            'view': 'scores',
            'title': 'High scores',
            'lines': table_lines(score_rows, index, 'Press any button to sign in'),
            'entered': 0,
            'message': None,
        }


def signin_idle(screen):
    return screen['view'] == 'signin' and not screen['entered'] and not screen['message']
